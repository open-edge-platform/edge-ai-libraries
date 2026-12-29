# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ``managers.model_manager.ModelManager``.

The manager is a thread-safe singleton with three main concerns:

* Reading the model catalog + install status from the `models`/
  `model_variants` DB tables (seeded from ``vippet/models/*.yaml``)
  and aggregating them into a single API-facing list.
* Driving background download jobs through the model-download
    microservice and tracking their state.
* Forwarding multipart model uploads to model-download and registering
  the resulting model directly in the DB.

These tests avoid touching the real filesystem / network: every external
dependency (``SupportedModelsManager``, ``PipelineManager``,
``threading.Thread``, ``httpx``, ``os.path.*``) is
patched. The singleton state is reset between tests so that ``_jobs``
always start empty.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import database
import managers.model_manager as mm_module
from internal_types import (
    InternalModelCategory,
    InternalModelDownloadJobState,
    InternalModelDownloadJobStatus,
    InternalModelInstallStatus,
    InternalModelSource,
    InternalModelUploadSpec,
    InternalPipeline,
    InternalPipelineSource,
    InternalPipelineType,
    InternalVariant,
)
from managers.model_manager import ModelManager
from graph import Graph
from managers.pipeline_manager import PipelineManager
from models import SupportedModelsManager
from pipeline_codec import pipeline_to_row
from orm_models import Model, ModelVariant
from tests.unit.db_test_utils import use_temp_database


# ----------------------------------------------------------------------
# Test helpers
# ----------------------------------------------------------------------


def _reset_manager() -> None:
    """Drop the ``ModelManager`` singleton so each test starts from a clean slate."""
    ModelManager._instance = None


def _reset_supported_models_manager() -> None:
    """Drop the ``SupportedModelsManager`` singleton (in-memory DB cache)."""
    SupportedModelsManager._instance = None


def _new_manager() -> ModelManager:
    """A fresh manager that does not load the model cache."""
    _reset_manager()
    with patch("managers.model_manager.SupportedModelsManager"):
        return ModelManager()


def _make_running_job(
    *, job_id: str = "job-1", model_name: str = "yolo11n"
) -> InternalModelDownloadJobStatus:
    """Build a RUNNING ``InternalModelDownloadJobStatus`` for direct insertion."""
    return InternalModelDownloadJobStatus(
        id=job_id,
        model_name=model_name,
        source=InternalModelSource.ULTRALYTICS,
        state=InternalModelDownloadJobState.RUNNING,
        start_time=int(time.time() * 1000),
        details=["starting"],
    )


class _AsyncDBTestCase(unittest.IsolatedAsyncioTestCase):
    """Base class wiring a fresh temp-file SQLite database + MODELS_PATH per test."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-mm-db-")
        self._db_path = os.path.join(self._tmpdir, "test.db")
        self._models_path = os.path.join(self._tmpdir, "models")
        os.makedirs(self._models_path, exist_ok=True)

        self._orig_database_url = database.DATABASE_URL
        database.DATABASE_URL = f"sqlite+aiosqlite:///{self._db_path}"
        self._orig_models_path_models = mm_module.MODELS_PATH
        mm_module.MODELS_PATH = self._models_path

        os.environ["DB_SEED_ON_STARTUP"] = "false"
        await database.init_db()

        _reset_manager()
        _reset_supported_models_manager()

    async def asyncTearDown(self) -> None:
        await database.close_db()
        database.DATABASE_URL = self._orig_database_url
        mm_module.MODELS_PATH = self._orig_models_path_models
        shutil.rmtree(self._tmpdir, ignore_errors=True)
        _reset_manager()
        _reset_supported_models_manager()

    async def _add_model(
        self,
        *,
        name: str = "yolo11n",
        display_name: str | None = None,
        category: str = "object_detection",
        source: str = "ultralytics",
        hub: str = "ultralytics",
        unsupported_devices: str | None = None,
        is_custom: bool = False,
        install_status: str = "not_installed",
        download_request: dict[str, Any] | None = None,
        variants: list[dict[str, Any]] | None = None,
    ) -> int:
        """Insert a ``Model`` + its ``ModelVariant`` rows, return the model id."""
        now = datetime.now(timezone.utc)
        async with database.async_session_maker() as session:
            model = Model(
                name=name,
                display_name=display_name or name,
                description=None,
                category=category,
                source=source,
                hub=hub,
                unsupported_devices=unsupported_devices,
                is_custom=is_custom,
                install_status=install_status,
                installed_at=now if install_status == "installed" else None,
                download_request=download_request,
                created_at=now,
            )
            session.add(model)
            await session.flush()
            for variant in variants or [
                {"precision": "FP16", "model_path": f"{name}/FP16/model.xml"}
            ]:
                session.add(
                    ModelVariant(
                        model_id=model.id,
                        name=variant.get("name", name),
                        display_name=variant.get(
                            "display_name",
                            f"{display_name or name} ({variant['precision']})",
                        ),
                        precision=variant["precision"],
                        model_path=variant["model_path"],
                        model_proc=variant.get("model_proc"),
                        installed=variant.get("installed", False),
                        installed_at=now if variant.get("installed", False) else None,
                    )
                )
            await session.commit()
            return model.id


# ----------------------------------------------------------------------
# Static helpers and tiny pure-function utilities
# ----------------------------------------------------------------------


class TestStaticHelpers(unittest.TestCase):
    """Unit tests for the small pure helpers on ``ModelManager``."""

    def test_to_internal_source_maps_known_values(self) -> None:
        self.assertEqual(
            ModelManager._to_internal_source("ultralytics"),
            InternalModelSource.ULTRALYTICS,
        )
        self.assertEqual(
            ModelManager._to_internal_source("omz"), InternalModelSource.OMZ
        )

    def test_to_internal_source_falls_back_to_custom_for_unknown(self) -> None:
        """Unknown hub values default to CUSTOM — never raise."""
        self.assertEqual(
            ModelManager._to_internal_source("something-new"),
            InternalModelSource.CUSTOM,
        )

    def test_to_internal_category_returns_none_for_empty(self) -> None:
        self.assertIsNone(ModelManager._to_internal_category(None))
        self.assertIsNone(ModelManager._to_internal_category(""))

    def test_to_internal_category_returns_none_for_unknown(self) -> None:
        self.assertIsNone(ModelManager._to_internal_category("weird"))

    def test_to_internal_category_maps_known(self) -> None:
        self.assertEqual(
            ModelManager._to_internal_category("object_detection"),
            InternalModelCategory.OBJECT_DETECTION,
        )

    def test_strip_precision_suffix_removes_trailing_paren(self) -> None:
        self.assertEqual(
            ModelManager._strip_precision_suffix("YOLO 11n (INT8)"),
            "YOLO 11n",
        )

    def test_strip_precision_suffix_keeps_input_without_suffix(self) -> None:
        self.assertEqual(
            ModelManager._strip_precision_suffix("YOLO 11n"),
            "YOLO 11n",
        )

    @staticmethod
    def _variant(
        *, precision: str, model_path: str, display_name: str, installed: bool = False
    ) -> MagicMock:
        """Build a ``ModelVariant``-shaped mock (only the read attributes)."""
        v = MagicMock()
        v.precision = precision
        v.model_path = model_path
        v.display_name = display_name
        v.installed = installed
        return v

    def test_collect_precisions_dedupes_and_preserves_order(self) -> None:
        a = self._variant(precision="FP16", model_path="a.xml", display_name="A (FP16)")
        b = self._variant(precision="INT8", model_path="b.xml", display_name="B (INT8)")
        # Second FP16 entry must be ignored (already seen).
        c = self._variant(precision="FP16", model_path="c.xml", display_name="C (FP16)")
        d = self._variant(precision="", model_path="d.xml", display_name="D")

        precisions = ModelManager._collect_precisions([a, b, c, d])

        self.assertEqual([p.precision for p in precisions], ["FP16", "INT8"])
        self.assertTrue(precisions[0].model_path.endswith("a.xml"))

    def test_collect_variants_dedupes_by_display_name(self) -> None:
        """Variants are deduped by display_name so duplicate precisions collapse."""
        a = self._variant(
            precision="INT8",
            model_path="m.xml",
            display_name="m (INT8)",
            installed=True,
        )
        b = self._variant(
            precision="INT8",
            model_path="m.xml",
            display_name="m (INT8)",
            installed=True,
        )
        c = self._variant(
            precision="FP16",
            model_path="m.xml",
            display_name="m (FP16)",
            installed=False,
        )
        a.name = b.name = "m_INT8"
        c.name = "m_FP16"

        variants = ModelManager._collect_variants([a, b, c])

        self.assertEqual([v.display_name for v in variants], ["m (INT8)", "m (FP16)"])
        self.assertTrue(variants[0].installed)
        self.assertFalse(variants[1].installed)


# ----------------------------------------------------------------------
# Install-status computation
# ----------------------------------------------------------------------


class TestComputeInstallStatus(unittest.TestCase):
    """Cover every branch of ``_compute_install_status``."""

    @staticmethod
    def _db_model(install_status: str = "not_installed") -> MagicMock:
        m = MagicMock()
        m.install_status = install_status
        return m

    def test_running_job_yields_installing(self) -> None:
        job = _make_running_job(model_name="yolo11n")
        status = ModelManager._compute_install_status(
            name="yolo11n",
            db_model=self._db_model("not_installed"),
            active_jobs={"yolo11n": job},
        )
        self.assertEqual(status, InternalModelInstallStatus.INSTALLING)

    def test_failed_job_yields_failed(self) -> None:
        job = _make_running_job(model_name="yolo11n")
        job.state = InternalModelDownloadJobState.FAILED
        status = ModelManager._compute_install_status(
            name="yolo11n",
            db_model=self._db_model("not_installed"),
            active_jobs={"yolo11n": job},
        )
        self.assertEqual(status, InternalModelInstallStatus.FAILED)

    def test_completed_job_defers_to_db_resting_state(self) -> None:
        """A COMPLETED job is not itself an overlay state — the DB's own
        install_status (already updated by _persist_download_result before
        the job is marked COMPLETED) is authoritative."""
        job = _make_running_job(model_name="yolo11n")
        job.state = InternalModelDownloadJobState.COMPLETED
        status = ModelManager._compute_install_status(
            name="yolo11n",
            db_model=self._db_model("installed"),
            active_jobs={"yolo11n": job},
        )
        self.assertEqual(status, InternalModelInstallStatus.INSTALLED)

    def test_no_active_job_uses_db_install_status(self) -> None:
        status = ModelManager._compute_install_status(
            name="yolo11n", db_model=self._db_model("installed"), active_jobs={}
        )
        self.assertEqual(status, InternalModelInstallStatus.INSTALLED)

    def test_no_active_job_and_not_installed_in_db(self) -> None:
        status = ModelManager._compute_install_status(
            name="yolo11n", db_model=self._db_model("not_installed"), active_jobs={}
        )
        self.assertEqual(status, InternalModelInstallStatus.NOT_INSTALLED)


# ----------------------------------------------------------------------
# list_models — aggregation of YAML + registry
# ----------------------------------------------------------------------


class TestListModels(_AsyncDBTestCase):
    """Cover ``list_models`` aggregation against a real DB."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self._pipeline_patcher = patch("managers.model_manager.PipelineManager")
        self._pipeline_cls = self._pipeline_patcher.start()
        self._pipeline_cls.return_value.get_model_display_names_used_by_pipelines_async = AsyncMock(
            return_value={}
        )
        self.mgr = _new_manager()

    async def asyncTearDown(self) -> None:
        self._pipeline_patcher.stop()
        await super().asyncTearDown()

    async def test_list_models_not_installed(self) -> None:
        await self._add_model(
            name="yolo11n",
            display_name="YOLO 11n",
            variants=[
                {
                    "precision": "FP16",
                    "model_path": "yolo11n/FP16/model.xml",
                    "display_name": "YOLO 11n (FP16)",
                }
            ],
        )

        models = await self.mgr.list_models()

        self.assertEqual(len(models), 1)
        m = models[0]
        self.assertEqual(m.name, "yolo11n")
        self.assertEqual(m.source, InternalModelSource.ULTRALYTICS)
        self.assertEqual(m.install_status, InternalModelInstallStatus.NOT_INSTALLED)
        self.assertEqual([v.precision for v in m.variants], ["FP16"])

    async def test_list_models_reflects_installed_status_from_db(self) -> None:
        await self._add_model(name="yolo11n", install_status="installed")
        models = await self.mgr.list_models()
        self.assertEqual(models[0].install_status, InternalModelInstallStatus.INSTALLED)

    async def test_list_models_collapses_multiple_precisions(self) -> None:
        await self._add_model(
            name="yolo11n",
            display_name="YOLO 11n",
            variants=[
                {
                    "precision": "FP16",
                    "model_path": "yolo11n/FP16/model.xml",
                    "display_name": "YOLO 11n (FP16)",
                },
                {
                    "precision": "INT8",
                    "model_path": "yolo11n/INT8/model.xml",
                    "display_name": "YOLO 11n (INT8)",
                },
            ],
        )
        models = await self.mgr.list_models()
        self.assertEqual(len(models), 1)
        self.assertEqual([p.precision for p in models[0].precisions], ["FP16", "INT8"])

    async def test_list_models_includes_speecht5_fp16_request(self) -> None:
        request = {
            "name": "microsoft/speecht5_tts",
            "config": {"precision": "fp16"},
        }
        await self._add_model(
            name="voice-speecht5",
            display_name="SpeechT5",
            category="text_to_speech",
            source="huggingface",
            hub="huggingface",
            download_request=request,
            variants=[
                {
                    "precision": "FP16",
                    "model_path": "voice/speecht5-fp16/model.xml",
                    "display_name": "SpeechT5 (FP16)",
                },
            ],
        )

        models = await self.mgr.list_models()

        self.assertEqual(len(models), 1)
        self.assertEqual(models[0].category, InternalModelCategory.TEXT_TO_SPEECH)
        self.assertEqual(models[0].download_request, request)
        self.assertEqual([p.precision for p in models[0].precisions], ["FP16"])

    async def test_list_models_includes_custom_models(self) -> None:
        """Custom uploaded models (is_custom=True) are listed just like catalog ones."""
        await self._add_model(
            name="my-custom",
            display_name="My Custom",
            source="custom",
            hub="custom",
            is_custom=True,
            install_status="installed",
            variants=[
                {
                    "precision": "",
                    "model_path": "custom_uploaded_models/my-custom/model.xml",
                    "display_name": "My Custom",
                    "installed": True,
                }
            ],
        )
        models = await self.mgr.list_models()
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0].name, "my-custom")
        self.assertEqual(models[0].source, InternalModelSource.CUSTOM)
        self.assertEqual(models[0].install_status, InternalModelInstallStatus.INSTALLED)

    async def test_list_models_used_by_pipelines_is_populated(self) -> None:
        await self._add_model(
            name="yolo11n",
            display_name="YOLO 11n",
            variants=[
                {
                    "precision": "FP16",
                    "model_path": "yolo11n/FP16/model.xml",
                    "display_name": "YOLO 11n (FP16)",
                }
            ],
        )
        self._pipeline_cls.return_value.get_model_display_names_used_by_pipelines_async.return_value = {
            "YOLO 11n (FP16)": ["smart-nvr", "goods-detection"]
        }

        models = await self.mgr.list_models()
        self.assertEqual(
            sorted(models[0].used_by_pipelines), ["goods-detection", "smart-nvr"]
        )
        self.assertTrue(models[0].default)

    async def test_list_models_default_false_without_pipeline_usage(self) -> None:
        await self._add_model(name="yolo11n")
        models = await self.mgr.list_models()
        self.assertEqual(models[0].used_by_pipelines, [])
        self.assertFalse(models[0].default)

    async def test_list_models_running_job_overlays_installing(self) -> None:
        await self._add_model(name="yolo11n", install_status="not_installed")
        self.mgr._latest_job_by_model["yolo11n"] = _make_running_job(
            model_name="yolo11n"
        )
        models = await self.mgr.list_models()
        self.assertEqual(
            models[0].install_status, InternalModelInstallStatus.INSTALLING
        )


# ----------------------------------------------------------------------
# start_download — entry-point that picks the right worker
# ----------------------------------------------------------------------


class TestListModelsWithDbPipelines(_AsyncDBTestCase):
    """``list_models`` with a real ``PipelineManager`` inside the event loop."""

    async def test_list_models_with_db_backed_pipelines(self) -> None:
        await self._add_model(name="yolo11n", display_name="YOLO 11n")
        await _insert_pipeline_using_model("YOLO 11n (FP16)")

        PipelineManager._instance = None
        self.addCleanup(setattr, PipelineManager, "_instance", None)

        # As in the app, the manager is built outside the event loop.
        manager = await asyncio.to_thread(ModelManager)
        models = await manager.list_models()

        self.assertEqual(models[0].used_by_pipelines, ["user-detect"])


async def _insert_pipeline_using_model(model_display_name: str) -> None:
    graph = Graph.from_dict(
        {
            "nodes": [
                {"id": "0", "type": "fakesrc", "data": {}},
                {
                    "id": "1",
                    "type": "gvadetect",
                    "data": {"model": model_display_name},
                },
            ],
            "edges": [{"id": "0", "source": "0", "target": "1"}],
        }
    )
    now = datetime.now(timezone.utc)
    pipeline = InternalPipeline(
        id="user-detect",
        name="Detect",
        description="desc",
        source=InternalPipelineSource.USER_CREATED,
        type=InternalPipelineType.VISION,
        tags=[],
        variants=[
            InternalVariant(
                id="cpu",
                name="CPU",
                read_only=False,
                pipeline_graph=graph,
                pipeline_graph_simple=graph,
                created_at=now,
                modified_at=now,
            )
        ],
        thumbnail=None,
        created_at=now,
        modified_at=now,
    )
    assert database.async_session_maker is not None
    async with database.async_session_maker() as session:
        session.add(pipeline_to_row(pipeline))
        await session.commit()


class TestStartDownload(_AsyncDBTestCase):
    """``start_download`` validation and worker dispatch against a real DB."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.mgr = _new_manager()

    async def test_returns_404_for_unknown_model(self) -> None:
        job_id, status, msg = await self.mgr.start_download("nope")
        self.assertIsNone(job_id)
        self.assertEqual(status, 404)
        self.assertIn("not supported", msg)

    async def test_returns_409_when_already_installed(self) -> None:
        await self._add_model(
            name="yolo11n",
            install_status="installed",
            download_request={"model_id": "yolo11n"},
        )
        job_id, status, msg = await self.mgr.start_download("yolo11n")
        self.assertIsNone(job_id)
        self.assertEqual(status, 409)
        self.assertIn("already installed", msg)

    async def test_returns_409_when_a_job_is_already_running(self) -> None:
        await self._add_model(name="yolo11n", download_request={"model_id": "yolo11n"})
        self.mgr._jobs["existing"] = _make_running_job(
            job_id="existing", model_name="yolo11n"
        )

        job_id, status, msg = await self.mgr.start_download("yolo11n")
        self.assertIsNone(job_id)
        self.assertEqual(status, 409)
        self.assertIn("already running", msg)

    async def test_returns_400_when_remote_model_has_no_download_request(self) -> None:
        await self._add_model(name="yolo11n", hub="ultralytics", download_request=None)
        job_id, status, msg = await self.mgr.start_download("yolo11n")
        self.assertIsNone(job_id)
        self.assertEqual(status, 400)
        self.assertIn("download_request", msg)

    @patch("managers.model_manager.threading.Thread")
    async def test_returns_202_and_spawns_remote_worker(self, mock_thread_cls) -> None:
        """Accepted remote download: a worker thread is started and the job is recorded."""
        await self._add_model(
            name="yolo11n", hub="ultralytics", download_request={"model_id": "yolo11n"}
        )

        job_id, status, msg = await self.mgr.start_download("yolo11n")

        self.assertEqual(status, 202)
        self.assertIsNotNone(job_id)
        self.assertIn(job_id, self.mgr._jobs)
        mock_thread_cls.assert_called_once()
        mock_thread_cls.return_value.start.assert_called_once()
        target = mock_thread_cls.call_args.kwargs["target"]
        self.assertEqual(target, self.mgr._execute_remote_download)

    @patch("managers.model_manager.threading.Thread")
    async def test_omz_dispatches_to_remote_worker(self, mock_thread_cls) -> None:
        """OMZ-sourced models go through the same remote worker as any other hub."""
        download_request = {
            "hub": "omz",
            "name": "age-gender-recognition-retail-0013",
        }
        await self._add_model(
            name="age-gender-recognition-retail-0013",
            hub="omz",
            download_request=download_request,
        )

        job_id, status, _msg = await self.mgr.start_download(
            "age-gender-recognition-retail-0013"
        )

        self.assertEqual(status, 202)
        thread_args = mock_thread_cls.call_args.kwargs
        self.assertEqual(thread_args["target"], self.mgr._execute_remote_download)
        self.assertEqual(
            thread_args["args"],
            (job_id, "age-gender-recognition-retail-0013", download_request),
        )


class TestUltralyticsCategory(unittest.TestCase):
    def test_suffix_mapping(self) -> None:
        cases = {
            "yolo11n": InternalModelCategory.OBJECT_DETECTION,
            "yolo11n-obb": InternalModelCategory.OBJECT_DETECTION,
            "yolo11n-seg": InternalModelCategory.IMAGE_SEGMENTATION,
            "yolo11n-cls": InternalModelCategory.IMAGE_CLASSIFICATION,
            "yolo11n-pose": InternalModelCategory.POSE_ESTIMATION,
        }
        for name, expected in cases.items():
            self.assertEqual(mm_module.ultralytics_category(name), expected, name)


class TestGuessPrecisionFromName(unittest.TestCase):
    def test_known_suffixes(self) -> None:
        cases = {
            "OpenVINO/gemma-4-E4B-it-int8-ov": "INT8",
            "OpenVINO/gemma-4-E4B-it-int4-ov": "INT4",
            "OpenVINO/model-fp16-ov": "FP16",
            "OpenVINO/model-FP32-ov": "FP32",
            "OpenVINO/model-ov": "",
        }
        for name, expected in cases.items():
            self.assertEqual(mm_module._guess_precision_from_name(name), expected, name)


class TestStripOrgPrefix(unittest.TestCase):
    def test_strips_owner_segment(self) -> None:
        self.assertEqual(
            mm_module._strip_org_prefix("OpenVINO/gemma-4-E4B-it-int8-ov"),
            "gemma-4-E4B-it-int8-ov",
        )

    def test_leaves_plain_name_unchanged(self) -> None:
        self.assertEqual(mm_module._strip_org_prefix("yolo11n-seg"), "yolo11n-seg")


class TestScanHuggingfaceVariant(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-mm-hf-")
        self._orig_models_path = mm_module.MODELS_PATH
        mm_module.MODELS_PATH = self._tmpdir

    def tearDown(self) -> None:
        mm_module.MODELS_PATH = self._orig_models_path
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _model_dir(self, name: str) -> str:
        path = os.path.join(self._tmpdir, "huggingface", name.replace("/", "_"))
        os.makedirs(path, exist_ok=True)
        return path

    def test_returns_none_when_not_downloaded(self) -> None:
        result = mm_module.scan_huggingface_variant(
            "OpenVINO/missing", InternalModelCategory.VISION_LANGUAGE_MODELS
        )
        self.assertIsNone(result)

    def test_vlm_requires_sentinel_file(self) -> None:
        name = "OpenVINO/gemma-4-E4B-it-int8-ov"
        model_dir = self._model_dir(name)
        # Directory exists but the sentinel file is missing (partial download).
        open(os.path.join(model_dir, "config.json"), "w").close()
        self.assertIsNone(
            mm_module.scan_huggingface_variant(
                name, InternalModelCategory.VISION_LANGUAGE_MODELS
            )
        )

        open(os.path.join(model_dir, "openvino_language_model.xml"), "w").close()
        scan_result = mm_module.scan_huggingface_variant(
            name, InternalModelCategory.VISION_LANGUAGE_MODELS
        )
        assert scan_result is not None
        precision, model_path = scan_result
        self.assertEqual(precision, "INT8")
        self.assertEqual(model_path, f"huggingface/{name.replace('/', '_')}")

    def test_vlm_sentinel_file_in_nested_subdir(self) -> None:
        name = "OpenVINO/nested-model"
        model_dir = self._model_dir(name)
        nested = os.path.join(model_dir, "openvino_model")
        os.makedirs(nested, exist_ok=True)
        open(os.path.join(nested, "openvino_language_model.xml"), "w").close()

        scan_result = mm_module.scan_huggingface_variant(
            name, InternalModelCategory.VISION_LANGUAGE_MODELS
        )
        assert scan_result is not None
        precision, model_path = scan_result
        self.assertEqual(precision, "")
        self.assertEqual(
            model_path, f"huggingface/{name.replace('/', '_')}/openvino_model"
        )

    def test_llm_accepts_any_non_empty_download(self) -> None:
        name = "OpenVINO/some-llm-int4-ov"
        model_dir = self._model_dir(name)
        open(os.path.join(model_dir, "openvino_model.bin"), "w").close()

        scan_result = mm_module.scan_huggingface_variant(
            name, InternalModelCategory.LARGE_LANGUAGE_MODELS
        )
        assert scan_result is not None
        precision, model_path = scan_result
        self.assertEqual(precision, "INT4")
        self.assertEqual(model_path, f"huggingface/{name.replace('/', '_')}")

    def test_image_category_finds_first_non_tokenizer_xml(self) -> None:
        name = "OpenVINO/detector-fp16-ov"
        model_dir = self._model_dir(name)
        open(os.path.join(model_dir, "tokenizer.xml"), "w").close()
        open(os.path.join(model_dir, "openvino_model.xml"), "w").close()

        scan_result = mm_module.scan_huggingface_variant(
            name, InternalModelCategory.OBJECT_DETECTION
        )
        assert scan_result is not None
        precision, model_path = scan_result
        self.assertEqual(precision, "FP16")
        self.assertEqual(
            model_path,
            f"huggingface/{name.replace('/', '_')}/openvino_model.xml",
        )

    def test_image_category_returns_none_without_xml(self) -> None:
        name = "OpenVINO/no-xml"
        self._model_dir(name)
        self.assertIsNone(
            mm_module.scan_huggingface_variant(
                name, InternalModelCategory.OBJECT_DETECTION
            )
        )


class _ModelsPathTestCase(unittest.TestCase):
    """Redirect ``MODELS_PATH`` to a temp dir for filesystem scan helpers."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-mm-scan-")
        self._orig_models_path = mm_module.MODELS_PATH
        mm_module.MODELS_PATH = self._tmpdir

    def tearDown(self) -> None:
        mm_module.MODELS_PATH = self._orig_models_path
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _touch(self, *parts: str) -> str:
        path = os.path.join(self._tmpdir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path


class TestScanUltralyticsVariants(_ModelsPathTestCase):
    def test_returns_empty_when_model_dir_missing(self) -> None:
        self.assertEqual(mm_module.scan_ultralytics_variants("yolo11n"), [])

    def test_returns_sorted_precisions_with_relative_paths(self) -> None:
        self._touch("ultralytics", "public", "yolo11n", "INT8", "yolo11n.xml")
        self._touch("ultralytics", "public", "yolo11n", "FP16", "yolo11n.xml")

        self.assertEqual(
            mm_module.scan_ultralytics_variants("yolo11n"),
            [
                ("FP16", "ultralytics/public/yolo11n/FP16/yolo11n.xml"),
                ("INT8", "ultralytics/public/yolo11n/INT8/yolo11n.xml"),
            ],
        )

    def test_ignores_non_precision_dirs_and_dirs_without_xml(self) -> None:
        self._touch("ultralytics", "public", "yolo11n", "FP32", "yolo11n.xml")
        self._touch("ultralytics", "public", "yolo11n", "notes", "yolo11n.xml")
        self._touch("ultralytics", "public", "yolo11n", "INT8", "yolo11n.bin")
        self._touch("ultralytics", "public", "yolo11n", "stray.txt")

        self.assertEqual(
            mm_module.scan_ultralytics_variants("yolo11n"),
            [("FP32", "ultralytics/public/yolo11n/FP32/yolo11n.xml")],
        )

    def test_falls_back_to_first_xml_when_named_xml_missing(self) -> None:
        self._touch("ultralytics", "public", "yolo11n", "FP16", "b.xml")
        self._touch("ultralytics", "public", "yolo11n", "FP16", "a.xml")

        self.assertEqual(
            mm_module.scan_ultralytics_variants("yolo11n"),
            [("FP16", "ultralytics/public/yolo11n/FP16/a.xml")],
        )


class TestScanGetiVariants(_ModelsPathTestCase):
    def test_returns_empty_when_model_dir_missing(self) -> None:
        self.assertEqual(mm_module.scan_geti_variants("Vehicle Detector"), [])

    def test_lowercases_name_and_uppercases_precision(self) -> None:
        self._touch("geti", "vehicle detector", "fp16", "model.xml")

        self.assertEqual(
            mm_module.scan_geti_variants("Vehicle Detector"),
            [("FP16", "geti/vehicle detector/fp16/model.xml")],
        )

    def test_ignores_non_precision_dirs_and_dirs_without_xml(self) -> None:
        self._touch("geti", "det", "int8", "nested", "model.xml")
        self._touch("geti", "det", "fp32", "model.bin")
        self._touch("geti", "det", "notes", "model.xml")

        self.assertEqual(
            mm_module.scan_geti_variants("det"),
            [("INT8", "geti/det/int8/nested/model.xml")],
        )


class TestGenaiAndXmlLookup(_ModelsPathTestCase):
    def test_find_genai_model_dir_in_root(self) -> None:
        self._touch("m", mm_module.GENAI_SENTINEL_FILE)
        root = os.path.join(self._tmpdir, "m")
        self.assertEqual(mm_module._find_genai_model_dir(root), root)

    def test_find_genai_model_dir_in_child(self) -> None:
        self._touch("m", "child", mm_module.GENAI_SENTINEL_FILE)
        root = os.path.join(self._tmpdir, "m")
        self.assertEqual(
            mm_module._find_genai_model_dir(root), os.path.join(root, "child")
        )

    def test_find_genai_model_dir_returns_none_when_absent(self) -> None:
        self.assertIsNone(
            mm_module._find_genai_model_dir(os.path.join(self._tmpdir, "missing"))
        )
        self._touch("m", "config.json")
        self.assertIsNone(
            mm_module._find_genai_model_dir(os.path.join(self._tmpdir, "m"))
        )

    def test_find_first_xml_skips_tokenizer_and_recurses(self) -> None:
        self._touch("m", "openvino_tokenizer.xml")
        nested = self._touch("m", "sub", "model.xml")
        self.assertEqual(
            mm_module._find_first_xml(os.path.join(self._tmpdir, "m")), nested
        )

    def test_find_first_xml_returns_none_without_xml(self) -> None:
        self._touch("m", "model.bin")
        self.assertIsNone(mm_module._find_first_xml(os.path.join(self._tmpdir, "m")))


class TestPrecisionIsComplete(_ModelsPathTestCase):
    def test_vlm_requires_sentinel_file(self) -> None:
        model_dir = os.path.join(self._tmpdir, "vlm")
        os.makedirs(model_dir)
        self.assertFalse(
            mm_module._precision_is_complete("vision_language_models", model_dir)
        )
        self._touch("vlm", mm_module.GENAI_SENTINEL_FILE)
        self.assertTrue(
            mm_module._precision_is_complete("vision_language_models", model_dir)
        )

    def test_other_categories_only_need_path_to_exist(self) -> None:
        xml = self._touch("det", "model.xml")
        self.assertTrue(mm_module._precision_is_complete("object_detection", xml))
        self.assertTrue(mm_module._precision_is_complete(None, xml))
        self.assertFalse(
            mm_module._precision_is_complete(
                "object_detection", os.path.join(self._tmpdir, "nope.xml")
            )
        )


class TestStartDownloadFromHub(_AsyncDBTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.mgr = _new_manager()

    async def test_rejects_unsupported_hub(self) -> None:
        job_id, status, _ = await self.mgr.start_download("x", "omz")
        self.assertIsNone(job_id)
        self.assertEqual(status, 400)

    async def test_geti_requires_category(self) -> None:
        job_id, status, msg = await self.mgr.start_download("Vehicle Detector", "geti")
        self.assertIsNone(job_id)
        self.assertEqual(status, 400)
        self.assertIn("category", msg)

    @patch("managers.model_manager.threading.Thread")
    async def test_geti_spawns_worker_with_category(self, mock_thread_cls) -> None:
        job_id, status, _ = await self.mgr.start_download(
            "Vehicle Detector", "geti", InternalModelCategory.OBJECT_DETECTION
        )
        self.assertEqual(status, 202)
        assert job_id is not None
        self.assertEqual(self.mgr._jobs[job_id].source.value, "geti")
        args = mock_thread_cls.call_args.kwargs["args"]
        self.assertEqual(
            args[:3],
            (
                job_id,
                "Vehicle Detector",
                {
                    "hub": "geti",
                    "name": "Vehicle Detector",
                    "config": {"model_format": "openvino"},
                },
            ),
        )
        self.assertTrue(callable(args[3]))

    @patch("managers.model_manager.threading.Thread")
    async def test_geti_stores_compact_request_without_precision(
        self, mock_thread_cls
    ) -> None:
        await self.mgr.start_download(
            "Vehicle Detector", "geti", InternalModelCategory.OBJECT_DETECTION
        )
        download_request = mock_thread_cls.call_args.kwargs["args"][2]
        self.assertEqual(download_request["config"], {"model_format": "openvino"})

    async def test_huggingface_requires_category(self) -> None:
        job_id, status, msg = await self.mgr.start_download(
            "OpenVINO/gemma-4-E4B-it-int8-ov", "huggingface"
        )
        self.assertIsNone(job_id)
        self.assertEqual(status, 400)
        self.assertIn("category", msg)

    @patch("managers.model_manager.threading.Thread")
    async def test_huggingface_spawns_worker_with_category(
        self, mock_thread_cls
    ) -> None:
        job_id, status, _ = await self.mgr.start_download(
            "OpenVINO/gemma-4-E4B-it-int8-ov",
            "huggingface",
            InternalModelCategory.VISION_LANGUAGE_MODELS,
        )
        self.assertEqual(status, 202)
        self.assertIn(job_id, self.mgr._jobs)
        args = mock_thread_cls.call_args.kwargs["args"]
        self.assertEqual(
            args[:3],
            (
                job_id,
                "OpenVINO/gemma-4-E4B-it-int8-ov",
                {"hub": "huggingface", "name": "OpenVINO/gemma-4-E4B-it-int8-ov"},
            ),
        )
        self.assertTrue(callable(args[3]))

    async def test_existing_catalog_model_uses_catalog_flow(self) -> None:
        await self._add_model(name="yolo11n", install_status="installed")
        job_id, status, msg = await self.mgr.start_download("yolo11n", "ultralytics")
        self.assertIsNone(job_id)
        self.assertEqual(status, 409)
        self.assertIn("already installed", msg)

    @patch("managers.model_manager.threading.Thread")
    async def test_new_model_spawns_worker_with_hub_finalizer(
        self, mock_thread_cls
    ) -> None:
        job_id, status, _ = await self.mgr.start_download("yolo11n-seg", "ultralytics")
        self.assertEqual(status, 202)
        self.assertIn(job_id, self.mgr._jobs)
        args = mock_thread_cls.call_args.kwargs["args"]
        self.assertEqual(
            args[:3],
            (job_id, "yolo11n-seg", {"hub": "ultralytics", "name": "yolo11n-seg"}),
        )
        self.assertTrue(callable(args[3]))

    @patch("managers.model_manager.threading.Thread")
    async def test_download_request_has_no_quantize_config(
        self, mock_thread_cls
    ) -> None:
        await self.mgr.start_download("yolov8m", "ultralytics")
        download_request = mock_thread_cls.call_args.kwargs["args"][2]
        self.assertEqual(download_request, {"hub": "ultralytics", "name": "yolov8m"})

    async def test_returns_409_when_job_running(self) -> None:
        self.mgr._jobs["existing"] = _make_running_job(
            job_id="existing", model_name="yolo11n-seg"
        )
        job_id, status, _ = await self.mgr.start_download("yolo11n-seg", "ultralytics")
        self.assertIsNone(job_id)
        self.assertEqual(status, 409)


# ----------------------------------------------------------------------
# Remote download worker — happy path / failures / timeout
# ----------------------------------------------------------------------


class _FakeResponse:
    """Minimal stand-in for ``httpx.Response`` used by the remote worker tests."""

    def __init__(self, *, status_code: int = 200, json_body: Any = None) -> None:
        self.status_code = status_code
        self._json = json_body if json_body is not None else {}

    def json(self) -> Any:
        return self._json

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import httpx

            raise httpx.HTTPStatusError(
                "http error", request=MagicMock(), response=MagicMock()
            )


class _FakeHttpxClient:
    """Context-manager stub returning canned responses for POST/GET."""

    def __init__(
        self,
        *,
        post_response: _FakeResponse | None = None,
        get_responses: list[_FakeResponse] | None = None,
        raise_on: str | None = None,
        post_responses: list[_FakeResponse] | None = None,
    ) -> None:
        self._post_response = post_response or _FakeResponse()
        self._post_queue = list(post_responses or [])
        self._get_queue = list(get_responses or [])
        self._raise_on = raise_on
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.gets: list[str] = []

    def __enter__(self) -> "_FakeHttpxClient":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        return None

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        import httpx

        if self._raise_on == "post":
            raise httpx.HTTPError("simulated network error")
        self.posts.append((url, kwargs))
        if self._post_queue:
            return self._post_queue.pop(0)
        return self._post_response

    def get(self, url: str, **_kwargs: Any) -> _FakeResponse:
        import httpx

        if self._raise_on == "get":
            raise httpx.HTTPError("simulated network error during poll")
        self.gets.append(url)
        if not self._get_queue:
            # Tests that don't seed enough responses are typically
            # exercising the timeout path: keep replying ``processing``
            # so the polling loop only exits via the deadline.
            return _FakeResponse(json_body={"status": "processing"})
        return self._get_queue.pop(0)


class TestExecuteRemoteDownload(unittest.TestCase):
    """Cover the remote download worker — happy path, failures, timeout."""

    def setUp(self) -> None:
        _reset_manager()
        use_temp_database(self)
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-mm-remote-")
        self._supported_patcher = patch("managers.model_manager.SupportedModelsManager")
        self._supported_cls = self._supported_patcher.start()
        self._supported_cls.return_value.get_all_supported_models.return_value = []
        # Speed up the polling loop and timeout for tests.
        self._orig_poll = mm_module.DOWNLOAD_POLL_INTERVAL_S
        self._orig_timeout = mm_module.DOWNLOAD_TIMEOUT_S
        mm_module.DOWNLOAD_POLL_INTERVAL_S = 0
        mm_module.DOWNLOAD_TIMEOUT_S = 5
        self.mgr = ModelManager()

    def tearDown(self) -> None:
        self._supported_patcher.stop()
        mm_module.DOWNLOAD_POLL_INTERVAL_S = self._orig_poll
        mm_module.DOWNLOAD_TIMEOUT_S = self._orig_timeout
        shutil.rmtree(self._tmpdir, ignore_errors=True)
        _reset_manager()

    def _seed_job(self, job_id: str = "job-1") -> None:
        self.job = _make_running_job(job_id=job_id, model_name="yolo11n")
        self.mgr._jobs[job_id] = self.job

    def test_completes_when_external_job_succeeds(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(
            post_response=_FakeResponse(json_body={"job_ids": ["ext-1"]}),
            get_responses=[_FakeResponse(json_body={"status": "completed"})],
        )
        with (
            patch("managers.model_manager.httpx.Client", return_value=client),
            patch.object(self.mgr, "_finalize_success") as fin,
        ):
            self.mgr._execute_remote_download(
                "job-1", "yolo11n", {"model_id": "yolo11n"}
            )
        self.assertEqual(
            client.posts[0][1]["json"], {"models": [{"model_id": "yolo11n"}]}
        )
        self.assertEqual(self.job.external_job_id, "ext-1")
        fin.assert_called_once_with("job-1", "yolo11n")

    def test_submits_speecht5_checkpoint_request_to_catalog_path(self) -> None:
        self._seed_job()
        request = {
            "name": "microsoft/speecht5_tts",
            "hub": "huggingface",
            "type": "text2speech",
        }
        client = _FakeHttpxClient(
            post_response=_FakeResponse(json_body={"job_ids": ["ext-1"]}),
            get_responses=[_FakeResponse(json_body={"status": "completed"})],
        )
        with (
            patch("managers.model_manager.httpx.Client", return_value=client),
            patch.object(self.mgr, "_finalize_success") as fin,
        ):
            self.mgr._execute_remote_download("job-1", "voice-speecht5", request)

        self.assertEqual(client.posts[0][1]["json"], {"models": [request]})
        self.assertEqual(client.posts[0][1]["params"], {"download_path": "."})
        self.assertEqual(
            client.gets,
            [f"{mm_module.MODEL_DOWNLOAD_URL}/api/v1/jobs/ext-1"],
        )
        fin.assert_called_once_with("job-1", "voice-speecht5")

    def test_fails_when_post_returns_no_job_ids(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(
            post_response=_FakeResponse(json_body={"job_ids": []})
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "yolo11n", {"model_id": "yolo11n"}
            )
        job = self.job
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertIn("job id", job.details[0])

    def test_fails_when_post_returns_multiple_job_ids(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(
            post_response=_FakeResponse(json_body={"job_ids": ["ext-1", "ext-2"]})
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "yolo11n", {"model_id": "yolo11n"}
            )
        job = self.job
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertIn("job id", job.details[0])

    def test_treats_404_from_external_job_as_failure(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(
            post_response=_FakeResponse(json_body={"job_ids": ["ext-1"]}),
            get_responses=[_FakeResponse(status_code=404)],
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "yolo11n", {"model_id": "yolo11n"}
            )
        job = self.job
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertIn("not found", job.details[0])

    def test_post_http_error_marks_job_failed(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(raise_on="post")
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "yolo11n", {"model_id": "yolo11n"}
            )
        job = self.job
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertIn("HTTP error", job.details[0])

    def test_polling_timeout_marks_job_failed(self) -> None:
        """When external jobs never reach a terminal state the worker times out."""
        self._seed_job()
        # Force the polling loop to run at least once, then expire the deadline.
        mm_module.DOWNLOAD_TIMEOUT_S = 0.05
        client = _FakeHttpxClient(
            post_response=_FakeResponse(json_body={"job_ids": ["ext-1"]}),
            # Always returns ``processing`` so the loop never finishes.
            get_responses=[
                _FakeResponse(json_body={"status": "processing"}) for _ in range(50)
            ],
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "yolo11n", {"model_id": "yolo11n"}
            )
        job = self.job
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertIn("timed out", job.details[0])

    @staticmethod
    def _geti_listing(*variants: tuple[str, str]) -> _FakeResponse:
        return _FakeResponse(
            json_body={
                "items": [
                    {
                        "name": "YOLOX-Tiny (09e2b40d)",
                        "metadata": {
                            "variants": [
                                {"model_format": fmt, "precision": precision}
                                for fmt, precision in variants
                            ]
                        },
                    }
                ]
            }
        )

    _GETI_REQUEST = {
        "hub": "geti",
        "name": "YOLOX-Tiny (09e2b40d)",
        "config": {"model_format": "openvino"},
    }

    def test_geti_request_is_fanned_out_per_openvino_precision(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(
            post_responses=[
                self._geti_listing(
                    ("openvino", "fp16"),
                    ("onnx", "fp16"),
                    ("openvino", "int8"),
                    ("pytorch", "fp32"),
                ),
                _FakeResponse(json_body={"job_ids": ["ext-1", "ext-2"]}),
            ],
            get_responses=[
                _FakeResponse(json_body={"status": "completed"}),
                _FakeResponse(json_body={"status": "processing"}),
                _FakeResponse(json_body={"status": "completed"}),
            ],
        )
        on_success = MagicMock()
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "YOLOX-Tiny (09e2b40d)", self._GETI_REQUEST, on_success
            )

        _, download_call = client.posts[1]
        self.assertEqual(
            download_call["json"]["models"],
            [
                {
                    **self._GETI_REQUEST,
                    "config": {"model_format": "openvino", "precision": p},
                }
                for p in ("fp16", "int8")
            ],
        )
        self.assertEqual(self.job.external_job_id, "ext-1,ext-2")
        on_success.assert_called_once_with("job-1", "YOLOX-Tiny (09e2b40d)")

    def test_geti_request_with_precision_is_not_expanded(self) -> None:
        self._seed_job()
        request = {
            **self._GETI_REQUEST,
            "config": {"model_format": "openvino", "precision": "int8"},
        }
        client = _FakeHttpxClient(
            post_response=_FakeResponse(json_body={"job_ids": ["ext-1"]}),
            get_responses=[_FakeResponse(json_body={"status": "completed"})],
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "YOLOX-Tiny (09e2b40d)", request, MagicMock()
            )
        self.assertEqual(len(client.posts), 1)
        self.assertEqual(client.posts[0][1]["json"], {"models": [request]})

    def test_geti_without_openvino_precisions_fails_job(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(post_responses=[self._geti_listing(("onnx", "fp16"))])
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "YOLOX-Tiny (09e2b40d)", self._GETI_REQUEST, MagicMock()
            )
        job = self.job
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertIn("No OpenVINO precisions", job.details[0])

    def test_geti_ignores_precisions_that_are_not_directory_safe(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(
            post_responses=[
                self._geti_listing(("openvino", "../x"), ("openvino", "fp32")),
                _FakeResponse(json_body={"job_ids": ["ext-1"]}),
            ],
            get_responses=[_FakeResponse(json_body={"status": "completed"})],
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "YOLOX-Tiny (09e2b40d)", self._GETI_REQUEST, MagicMock()
            )
        models = client.posts[1][1]["json"]["models"]
        self.assertEqual([m["config"]["precision"] for m in models], ["fp32"])

    def test_geti_failure_names_the_failed_precision(self) -> None:
        self._seed_job()
        client = _FakeHttpxClient(
            post_responses=[
                self._geti_listing(("openvino", "fp16"), ("openvino", "int8")),
                _FakeResponse(json_body={"job_ids": ["ext-1", "ext-2"]}),
            ],
            get_responses=[
                _FakeResponse(json_body={"status": "processing"}),
                _FakeResponse(json_body={"status": "failed", "error": "boom"}),
            ],
        )
        on_success = MagicMock()
        with patch("managers.model_manager.httpx.Client", return_value=client):
            self.mgr._execute_remote_download(
                "job-1", "YOLOX-Tiny (09e2b40d)", self._GETI_REQUEST, on_success
            )
        job = self.job
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertEqual(job.details, ["int8: boom"])
        on_success.assert_not_called()


# ----------------------------------------------------------------------
# upload_model — proxy to model-download
# ----------------------------------------------------------------------


class TestUploadModel(_AsyncDBTestCase):
    """Cover the ``upload_model`` proxy path against a real DB."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.mgr = _new_manager()
        self._payload = os.path.join(self._tmpdir, "model.zip")
        with open(self._payload, "wb") as f:
            f.write(b"PK\x03\x04 fake zip")
        self.spec = InternalModelUploadSpec(
            model_name="my-detector",
            category=InternalModelCategory.OBJECT_DETECTION,
            file_path=self._payload,
            original_filename="my-detector.zip",
            description="Detects vehicles",
        )

    async def test_upload_success_registers_model_in_db(self) -> None:
        client = _FakeHttpxClient(
            post_response=_FakeResponse(
                status_code=201,
                json_body={"output_dir": "/models/output/custom/my-detector"},
            )
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            model, status, msg = await self.mgr.upload_model(self.spec)

        self.assertEqual(status, 201)
        assert model is not None
        self.assertEqual(model.name, "my-detector")
        self.assertEqual(model.source, InternalModelSource.CUSTOM)
        self.assertEqual(model.install_status, InternalModelInstallStatus.INSTALLED)
        self.assertEqual(model.description, "Detects vehicles")
        self.assertIn("uploaded successfully", msg)

        from sqlalchemy import select

        async with database.async_session_maker() as session:
            db_model = await session.scalar(
                select(Model).where(Model.name == "my-detector")
            )
            assert db_model is not None
            self.assertTrue(db_model.is_custom)
            self.assertEqual(db_model.install_status, "installed")

    async def test_upload_success_without_output_dir_uses_fallback_path(self) -> None:
        """When model-download omits ``output_dir`` the manager falls back to MODELS_PATH."""
        client = _FakeHttpxClient(
            post_response=_FakeResponse(status_code=201, json_body={})
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            model, status, _msg = await self.mgr.upload_model(self.spec)
        self.assertEqual(status, 201)
        assert model is not None
        self.assertTrue(model.precisions[0].model_path.endswith("my-detector"))

    async def test_upload_returns_502_on_http_error(self) -> None:
        client = _FakeHttpxClient(raise_on="post")
        with patch("managers.model_manager.httpx.Client", return_value=client):
            model, status, msg = await self.mgr.upload_model(self.spec)
        self.assertIsNone(model)
        self.assertEqual(status, 502)
        self.assertIn("Upload failed", msg)

    async def test_upload_propagates_upstream_status_and_detail(self) -> None:
        """A 4xx response from model-download is mirrored to the caller."""
        client = _FakeHttpxClient(
            post_response=_FakeResponse(
                status_code=409,
                json_body={"detail": "Model already exists"},
            )
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            model, status, msg = await self.mgr.upload_model(self.spec)
        self.assertIsNone(model)
        self.assertEqual(status, 409)
        self.assertEqual(msg, "Model already exists")

    async def test_upload_extracts_detail_from_fastapi_validation_array(self) -> None:
        """FastAPI-style ``detail: [{msg, ...}]`` payloads are summarised."""
        client = _FakeHttpxClient(
            post_response=_FakeResponse(
                status_code=400,
                json_body={
                    "detail": [
                        {"msg": "field required"},
                        {"msg": "value error"},
                    ]
                },
            )
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            _model, status, msg = await self.mgr.upload_model(self.spec)
        self.assertEqual(status, 400)
        self.assertIn("field required", msg)
        self.assertIn("value error", msg)

    async def test_upload_duplicate_name_returns_409(self) -> None:
        """A model already present in the DB rejects a same-named upload."""
        await self._add_model(name="my-detector")
        client = _FakeHttpxClient(
            post_response=_FakeResponse(status_code=201, json_body={"output_dir": "/x"})
        )
        with patch("managers.model_manager.httpx.Client", return_value=client):
            model, status, msg = await self.mgr.upload_model(self.spec)
        self.assertIsNone(model)
        self.assertEqual(status, 409)
        self.assertIn("already exists", msg)


# ----------------------------------------------------------------------
# Temp-file helpers
# ----------------------------------------------------------------------


class TestTempfileHelpers(unittest.TestCase):
    """Cover ``write_upload_to_tempfile`` and ``cleanup_tempfile``."""

    def test_write_upload_to_tempfile_streams_and_returns_path(self) -> None:
        import io

        payload = b"hello world" * 100
        upload = io.BytesIO(payload)
        path = ModelManager.write_upload_to_tempfile(upload, "x.zip")
        try:
            self.assertTrue(os.path.isfile(path))
            self.assertTrue(path.endswith(".zip"))
            with open(path, "rb") as f:
                self.assertEqual(f.read(), payload)
        finally:
            os.unlink(path)

    def test_write_upload_to_tempfile_cleans_up_on_error(self) -> None:
        """If copying fails the temp file is removed before re-raising."""

        class BoomBinary:
            def read(self, *_args: Any, **_kwargs: Any) -> bytes:
                raise RuntimeError("boom")

        path_holder: list[str] = []
        real_mkstemp = tempfile.mkstemp

        def _spy_mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
            fd, p = real_mkstemp(*args, **kwargs)
            path_holder.append(p)
            return fd, p

        with patch("managers.model_manager.tempfile.mkstemp", side_effect=_spy_mkstemp):
            with self.assertRaises(RuntimeError):
                ModelManager.write_upload_to_tempfile(BoomBinary(), "x.zip")  # type: ignore[arg-type]

        self.assertTrue(path_holder, "spy must have captured the temp path")
        self.assertFalse(
            os.path.exists(path_holder[0]),
            "temp file must be deleted on copy failure",
        )

    def test_cleanup_tempfile_handles_none_and_missing(self) -> None:
        # Both paths are silent no-ops.
        ModelManager.cleanup_tempfile(None)
        ModelManager.cleanup_tempfile("/does/not/exist")

    def test_cleanup_tempfile_removes_existing_file(self) -> None:
        fd, path = tempfile.mkstemp(prefix="vippet-cleanup-")
        os.close(fd)
        self.assertTrue(os.path.isfile(path))
        ModelManager.cleanup_tempfile(path)
        self.assertFalse(os.path.exists(path))


# ----------------------------------------------------------------------
# Lifecycle helpers — _fail_job / _finalize_success
# ----------------------------------------------------------------------


class TestJobLifecycle(unittest.TestCase):
    """Direct unit tests for ``_fail_job`` and ``_finalize_success``.

    Both are synchronous entry points invoked from download-worker
    threads: ``_finalize_success`` bridges into the DB via
    ``asyncio.run`` internally, so this test class stays a plain
    (non-async) ``TestCase`` and drives the DB setup/teardown with its
    own ``asyncio.run`` calls, exactly like the worker threads do.
    """

    def setUp(self) -> None:
        _reset_manager()
        _reset_supported_models_manager()
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-mm-lifecycle-")
        self._db_path = os.path.join(self._tmpdir, "test.db")
        self._models_path = os.path.join(self._tmpdir, "models")
        os.makedirs(self._models_path, exist_ok=True)

        self._orig_database_url = database.DATABASE_URL
        database.DATABASE_URL = f"sqlite+aiosqlite:///{self._db_path}"
        self._orig_models_path = mm_module.MODELS_PATH
        mm_module.MODELS_PATH = self._models_path
        os.environ["DB_SEED_ON_STARTUP"] = "false"
        asyncio.run(database.init_db())

        self.mgr = _new_manager()

    def tearDown(self) -> None:
        asyncio.run(database.close_db())
        database.DATABASE_URL = self._orig_database_url
        mm_module.MODELS_PATH = self._orig_models_path
        shutil.rmtree(self._tmpdir, ignore_errors=True)
        _reset_manager()
        _reset_supported_models_manager()

    def _add_model(self, **kwargs: Any) -> int:
        return asyncio.run(_AsyncDBTestCase._add_model(self, **kwargs))  # type: ignore[arg-type]

    def test_fail_job_records_state_and_end_time(self) -> None:
        job = _make_running_job(job_id="job-1", model_name="x")
        self.mgr._jobs["job-1"] = job
        self.mgr._fail_job("job-1", "stuff went wrong")
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertIsNotNone(job.end_time)
        self.assertEqual(job.details, ["stuff went wrong"])

    def test_fail_job_with_custom_details_preserves_them(self) -> None:
        job = _make_running_job(job_id="job-1")
        self.mgr._jobs["job-1"] = job
        self.mgr._fail_job("job-1", "short", details=["a", "b", "c"])
        self.assertEqual(job.details, ["a", "b", "c"])

    def test_fail_job_unknown_id_is_silent(self) -> None:
        """Calling _fail_job for an unknown id is a no-op (not an error)."""
        self.mgr._fail_job("ghost", "x")  # must not raise

    def test_finalize_success_marks_completed_and_persists_db(self) -> None:
        self._add_model(
            name="yolo11n",
            display_name="YOLO 11n",
            variants=[
                {
                    "precision": "FP16",
                    "model_path": "yolo11n/FP16/model.xml",
                    "display_name": "YOLO 11n (FP16)",
                }
            ],
        )
        # Create the on-disk artefact so the post-download disk check succeeds.
        full_path = os.path.join(self._models_path, "yolo11n", "FP16", "model.xml")
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        open(full_path, "w").close()

        job = _make_running_job(job_id="job-1", model_name="yolo11n")
        self.mgr._jobs["job-1"] = job

        self.mgr._finalize_success("job-1", "yolo11n")

        self.assertEqual(job.state, InternalModelDownloadJobState.COMPLETED)
        self.assertEqual(job.model_path, full_path)

        from sqlalchemy import select

        async def _check() -> str:
            async with database.async_session_maker() as session:
                db_model = await session.scalar(
                    select(Model).where(Model.name == "yolo11n")
                )
                assert db_model is not None
                return db_model.install_status

        self.assertEqual(asyncio.run(_check()), "installed")

    def test_finalize_success_fails_when_files_missing(self) -> None:
        """If model-download reports success but files are not on disk the job
        must be reclassified as FAILED and the DB install_status must stay
        untouched. This guards against silent failures such as a missing
        HF_TOKEN that causes only metadata to be downloaded while the
        service still reports "completed"."""
        self._add_model(
            name="gemma3",
            display_name="Gemma 3",
            category="vision_language_models",
            hub="huggingface",
            source="huggingface",
            variants=[
                {
                    "precision": "INT4",
                    "model_path": "gemma3",
                    "display_name": "Gemma 3",
                }
            ],
        )
        job = _make_running_job(job_id="job-2", model_name="gemma3")
        self.mgr._jobs["job-2"] = job

        self.mgr._finalize_success("job-2", "gemma3")

        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)

        from sqlalchemy import select

        async def _check() -> str:
            async with database.async_session_maker() as session:
                db_model = await session.scalar(
                    select(Model).where(Model.name == "gemma3")
                )
                assert db_model is not None
                return db_model.install_status

        self.assertEqual(asyncio.run(_check()), "not_installed")

    def _create_ultralytics_files(self, name: str, precisions: list[str]) -> None:
        for precision in precisions:
            prec_dir = os.path.join(
                self._models_path, "ultralytics", "public", name, precision
            )
            os.makedirs(prec_dir, exist_ok=True)
            open(os.path.join(prec_dir, f"{name}.xml"), "w").close()
        os.makedirs(
            os.path.join(self._models_path, "ultralytics", "public", name, "datasets"),
            exist_ok=True,
        )

    def test_finalize_hub_install_persists_model_and_variants(self) -> None:
        self._create_ultralytics_files("yolo11n-pose", ["FP16", "FP32"])
        job = _make_running_job(job_id="job-3", model_name="yolo11n-pose")
        self.mgr._jobs["job-3"] = job

        self.mgr._finalize_ultralytics_install(
            "job-3",
            "yolo11n-pose",
            InternalModelCategory.POSE_ESTIMATION,
            {"hub": "ultralytics", "name": "yolo11n-pose"},
        )

        self.assertEqual(job.state, InternalModelDownloadJobState.COMPLETED)

        from sqlalchemy import select

        async def _check() -> tuple[Model, list[ModelVariant]]:
            async with database.async_session_maker() as session:
                db_model = await session.scalar(
                    select(Model).where(Model.name == "yolo11n-pose")
                )
                assert db_model is not None
                variants = (
                    await session.scalars(
                        select(ModelVariant).where(ModelVariant.model_id == db_model.id)
                    )
                ).all()
                return db_model, list(variants)

        db_model, variants = asyncio.run(_check())
        self.assertEqual(db_model.category, "pose_estimation")
        self.assertEqual(db_model.hub, "ultralytics")
        self.assertIsNone(db_model.gated)
        self.assertEqual(db_model.install_status, "installed")
        self.assertEqual(
            sorted((v.precision, v.model_path, v.installed) for v in variants),
            [
                ("FP16", "ultralytics/public/yolo11n-pose/FP16/yolo11n-pose.xml", True),
                ("FP32", "ultralytics/public/yolo11n-pose/FP32/yolo11n-pose.xml", True),
            ],
        )

    def test_finalize_hub_install_fails_without_files(self) -> None:
        job = _make_running_job(job_id="job-4", model_name="yolo11n-cls")
        self.mgr._jobs["job-4"] = job
        self.mgr._finalize_ultralytics_install(
            "job-4",
            "yolo11n-cls",
            InternalModelCategory.IMAGE_CLASSIFICATION,
            {"hub": "ultralytics", "name": "yolo11n-cls"},
        )
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)

    def test_finalize_huggingface_install_persists_genai_model(self) -> None:
        name = "OpenVINO/gemma-4-E4B-it-int8-ov"
        model_dir = os.path.join(
            self._models_path, "huggingface", name.replace("/", "_")
        )
        os.makedirs(model_dir, exist_ok=True)
        open(os.path.join(model_dir, "openvino_language_model.xml"), "w").close()

        job = _make_running_job(job_id="job-5", model_name=name)
        self.mgr._jobs["job-5"] = job

        self.mgr._finalize_huggingface_install(
            "job-5",
            name,
            InternalModelCategory.VISION_LANGUAGE_MODELS,
            {"hub": "huggingface", "name": name},
            "auto",
        )

        self.assertEqual(job.state, InternalModelDownloadJobState.COMPLETED)

        from sqlalchemy import select

        async def _check() -> tuple[Model, list[ModelVariant]]:
            async with database.async_session_maker() as session:
                db_model = await session.scalar(select(Model).where(Model.name == name))
                assert db_model is not None
                variants = (
                    await session.scalars(
                        select(ModelVariant).where(ModelVariant.model_id == db_model.id)
                    )
                ).all()
                return db_model, list(variants)

        db_model, variants = asyncio.run(_check())
        self.assertEqual(db_model.category, "vision_language_models")
        self.assertEqual(db_model.hub, "huggingface")
        self.assertEqual(db_model.gated, "auto")
        self.assertEqual(db_model.install_status, "installed")
        self.assertEqual(db_model.display_name, "gemma-4-E4B-it-int8-ov")
        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0].precision, "INT8")
        self.assertEqual(
            variants[0].model_path, f"huggingface/{name.replace('/', '_')}"
        )
        self.assertEqual(variants[0].display_name, "gemma-4-E4B-it-int8-ov (INT8)")
        self.assertTrue(variants[0].installed)

    def test_finalize_huggingface_install_fails_without_artefacts(self) -> None:
        job = _make_running_job(job_id="job-6", model_name="OpenVINO/missing")
        self.mgr._jobs["job-6"] = job
        self.mgr._finalize_huggingface_install(
            "job-6",
            "OpenVINO/missing",
            InternalModelCategory.VISION_LANGUAGE_MODELS,
            {"hub": "huggingface", "name": "OpenVINO/missing"},
        )
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)


# ----------------------------------------------------------------------
# Singleton + simple accessors
# ----------------------------------------------------------------------


class TestSingletonAndJobAccessors(unittest.TestCase):
    """Cover the trivial accessors and singleton identity."""

    def setUp(self) -> None:
        _reset_manager()
        use_temp_database(self)
        self._supported_patcher = patch("managers.model_manager.SupportedModelsManager")
        self._supported_patcher.start()

    def tearDown(self) -> None:
        self._supported_patcher.stop()
        _reset_manager()

    def test_singleton_returns_same_instance(self) -> None:
        a = ModelManager()
        b = ModelManager()
        self.assertIs(a, b)

    def test_get_all_jobs_returns_snapshot(self) -> None:
        mgr = ModelManager()
        job = _make_running_job(job_id="job-1")
        mgr._jobs["job-1"] = job
        jobs = mgr.get_all_jobs()
        self.assertEqual([j.id for j in jobs], ["job-1"])

    def test_get_job_returns_none_for_unknown(self) -> None:
        mgr = ModelManager()
        self.assertIsNone(mgr.get_job("nope"))

    def test_get_job_summary_returns_none_for_unknown(self) -> None:
        mgr = ModelManager()
        self.assertIsNone(mgr.get_job_summary("nope"))

    def test_get_job_summary_returns_summary(self) -> None:
        mgr = ModelManager()
        job = _make_running_job(job_id="job-1", model_name="yolo11n")
        mgr._jobs["job-1"] = job
        summary = mgr.get_job_summary("job-1")
        assert summary is not None
        self.assertEqual(summary.id, "job-1")
        self.assertEqual(summary.model_name, "yolo11n")
        self.assertEqual(summary.source, InternalModelSource.ULTRALYTICS)


if __name__ == "__main__":
    unittest.main()


# ----------------------------------------------------------------------
# Job persistence
# ----------------------------------------------------------------------


def _restarted_manager() -> ModelManager:
    """The manager of a new process: same database, empty memory."""
    return _new_manager()


class TestDownloadJobPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(_reset_manager)
        use_temp_database(self)
        self.mgr = _new_manager()

    def _start(self, name: str = "yolo11n") -> str:
        """Start a hub download without running its worker."""
        with patch("managers.model_manager.threading.Thread"):
            job_id, status, _ = asyncio.run(
                self.mgr.start_download(name, "ultralytics")
            )
        self.assertEqual(status, 202)
        assert job_id is not None
        return job_id

    def _fail(self, job_id: str, message: str = "boom") -> None:
        with self.assertLogs("model_manager", level="ERROR"):
            self.mgr._fail_job(job_id, message)

    def _db_status(self) -> InternalModelInstallStatus:
        db_model = MagicMock()
        db_model.install_status = "not_installed"
        return ModelManager._compute_install_status(
            name="yolo11n",
            db_model=db_model,
            active_jobs=self.mgr._active_jobs_by_model(),
        )

    def test_started_download_job_is_stored(self) -> None:
        job_id = self._start()

        job = _restarted_manager().get_job(job_id)

        assert job is not None
        self.assertEqual(job.state, InternalModelDownloadJobState.RUNNING)
        self.assertEqual(job.model_name, "yolo11n")

    def test_finished_download_job_read_from_db_after_restart(self) -> None:
        job_id = self._start()
        self.mgr._jobs[job_id].external_job_id = "ext-1"
        self._fail(job_id)
        self.assertNotIn(job_id, self.mgr._jobs)

        mgr = _restarted_manager()
        job = mgr.get_job(job_id)

        assert job is not None
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertEqual(job.source, InternalModelSource.ULTRALYTICS)
        self.assertEqual(job.details, ["boom"])
        self.assertEqual(job.external_job_id, "ext-1")
        self.assertIsNotNone(job.end_time)
        self.assertEqual(mgr.get_all_jobs(), [job])
        summary = mgr.get_job_summary(job_id)
        assert summary is not None
        self.assertEqual(summary.model_name, "yolo11n")

    def test_failed_job_still_overlays_install_status_until_restart(self) -> None:
        self._fail(self._start())

        self.assertEqual(self._db_status(), InternalModelInstallStatus.FAILED)

    def test_older_failed_job_does_not_overlay_a_completed_retry(self) -> None:
        self._fail(self._start())
        self.mgr._complete_job(self._start(), "installed", "/models/yolo11n.xml")

        self.assertEqual(self._db_status(), InternalModelInstallStatus.NOT_INSTALLED)

    def test_install_status_ignores_db_only_failed_job(self) -> None:
        self._fail(self._start())

        self.mgr = _restarted_manager()

        self.assertEqual(len(self.mgr.get_all_jobs()), 1)
        self.assertEqual(self._db_status(), InternalModelInstallStatus.NOT_INSTALLED)

    def test_page_running_first(self) -> None:
        with patch("managers.model_manager.time.time", return_value=1.0):
            running = self._start("a")
        with patch("managers.model_manager.time.time", return_value=2.0):
            older = self._start("b")
        with patch("managers.model_manager.time.time", return_value=3.0):
            newer = self._start("c")
        self._fail(older)
        self._fail(newer)

        jobs, total = self.mgr.get_jobs_page()
        self.assertEqual([j.id for j in jobs], [running, newer, older])
        self.assertEqual(total, 3)

        jobs, total = self.mgr.get_jobs_page(limit=1, offset=1)
        self.assertEqual([j.id for j in jobs], [newer])
        self.assertEqual(total, 3)

        jobs, total = self.mgr.get_jobs_page(state=InternalModelDownloadJobState.FAILED)
        self.assertEqual([j.id for j in jobs], [newer, older])
        self.assertEqual(total, 2)

    def test_progress_of_running_job_is_stored(self) -> None:
        job_id = self._start()
        self.mgr._jobs[job_id].progress_message = "downloading"

        with patch("job_store.JOB_FLUSH_INTERVAL_S", 0):
            self.mgr._save_progress(job_id)

        job = _restarted_manager().get_job(job_id)
        assert job is not None
        self.assertEqual(job.progress_message, "downloading")

    def test_failed_progress_write_does_not_interrupt_the_download(self) -> None:
        job_id = self._start()

        with patch.object(
            self.mgr._job_store, "save_throttled", side_effect=OSError("disk")
        ):
            with self.assertLogs("model_manager", level="WARNING"):
                self.mgr._save_progress(job_id)

        self.assertEqual(
            self.mgr._jobs[job_id].state, InternalModelDownloadJobState.RUNNING
        )

    def test_finished_job_that_cannot_be_stored_stays_readable(self) -> None:
        job_id = self._start()

        with patch.object(self.mgr._job_store, "save", side_effect=OSError("disk")):
            with self.assertLogs("model_manager", level="ERROR"):
                self.mgr._fail_job(job_id, "boom")

        job = self.mgr.get_job(job_id)
        assert job is not None
        self.assertEqual(job.state, InternalModelDownloadJobState.FAILED)
        self.assertEqual([j.id for j in self.mgr.get_all_jobs()], [job_id])

    def test_job_that_cannot_be_stored_is_not_started(self) -> None:
        with (
            patch.object(
                self.mgr._job_store, "save_async", side_effect=OSError("disk")
            ),
            patch("managers.model_manager.threading.Thread") as thread,
        ):
            with self.assertRaises(OSError):
                asyncio.run(self.mgr.start_download("yolo11n", "ultralytics"))

        thread.assert_not_called()
        self.assertEqual(self.mgr.get_all_jobs(), [])
        self.assertEqual(self.mgr._active_jobs_by_model(), {})

    def test_job_whose_worker_cannot_start_is_stored_as_failed(self) -> None:
        with patch("managers.model_manager.threading.Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("no threads")
            with self.assertLogs("model_manager", level="ERROR"):
                with self.assertRaises(RuntimeError):
                    asyncio.run(self.mgr.start_download("yolo11n", "ultralytics"))

        jobs = _restarted_manager().get_all_jobs()
        self.assertEqual(
            [(j.state, j.details) for j in jobs],
            [(InternalModelDownloadJobState.FAILED, ["no threads"])],
        )
