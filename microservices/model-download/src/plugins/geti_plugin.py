# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import os
import shutil
import tarfile
import zipfile
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import httpx

from src.core.interfaces import DownloadTask, ModelDownloadPlugin, PluginConfigKey
from src.utils.helper import in_numeric_range, parse_bool, parse_numeric_range
from src.utils.logging import logger

DEFAULT_MODEL_FORMAT = "OpenVINO"
DEFAULT_PRECISION = "FP16"
GETI_TRAINING_DEVICE_TYPES = ("cpu", "xpu", "cuda")
GETI_LISTING_FILTER_FIELDS = [
    "project_id", "project_name", "model_name", "precision",
    "model_format", "architecture", "variant_id", "training_status",
    "training_device", "weights_size", "primary_metric", "optimal_confidence_threshold",
]


class _GetiSession:
    """Per-request REST configuration and lazily-created HTTP client."""

    def __init__(self, server_url: Optional[str], verify_ssl: bool) -> None:
        self.server_url = server_url.rstrip("/") if server_url else None
        self.verify_ssl = verify_ssl
        self.http_client: Optional[httpx.AsyncClient] = None


class GetiPlugin(ModelDownloadPlugin):
    """Download and list models through the Geti 3.0 Model REST API."""

    _instance: Optional["GetiPlugin"] = None

    def __new__(cls) -> "GetiPlugin":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._req_timeout = 30.0

    def hub_config_keys(self, hub: str = "geti") -> List[PluginConfigKey]:
        return [
            PluginConfigKey("GETI_HOST", "Geti server URL.", sensitive=True, required=True, group="geti"),
        ]

    @staticmethod
    def _config_str(value: Any) -> Any:
        """Unwrap a shared Config field to its plain string value.
        Config fields like ``precision`` use a ``ModelPrecision`` enum, whose
        ``str()`` output differs from the plain strings returned by the Geti API.
        """
        return value.value if isinstance(value, Enum) else value

    def _build_session(self, resolved_config: Dict[str, Any]) -> _GetiSession:
        return _GetiSession(
            resolved_config.get("GETI_HOST"),
            parse_bool(os.getenv("GETI_SERVER_SSL_VERIFY", "False"), ignore_empty=True),
        )

    def _session_from_kwargs(self, kwargs: Dict[str, Any]) -> _GetiSession:
        resolved = kwargs.get("resolved_config")
        if resolved is None:
            resolved = self.resolve_config(kwargs.get("override_credentials"))
        return self._build_session(resolved)

    async def _get_http_client(self, session: _GetiSession) -> httpx.AsyncClient:
        if session.http_client is None:
            if not session.server_url:
                raise ValueError("GETI_HOST is required")
            session.http_client = httpx.AsyncClient(
                base_url=f"{session.server_url}/api",
                verify=session.verify_ssl, timeout=self._req_timeout,
                trust_env=False,
            )
        return session.http_client

    async def _request(self, session: _GetiSession, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = await (await self._get_http_client(session)).request(method, path, **kwargs)
        response.raise_for_status()
        return response

    async def _close_session(self, session: _GetiSession) -> None:
        if session.http_client is not None:
            await session.http_client.aclose()
            session.http_client = None

    @property
    def plugin_name(self) -> str:
        return "geti"

    @property
    def plugin_type(self) -> str:
        return "downloader"

    @property
    def supports_listing(self) -> bool:
        return True

    def validate_credentials(
        self, resolved_config: Dict[str, Any], timeout: int = 5
    ) -> Dict[str, Any]:
        """Validate that the unauthenticated Geti 3.0 API is reachable."""
        session = self._build_session(resolved_config)

        if not session.server_url:
            return {
                "name": "geti_config",
                "ok": False,
                "message": "GETI_HOST is required. Provide it via environment variables or override_credentials.",
            }

        try:
            with httpx.Client(base_url=session.server_url, verify=session.verify_ssl, timeout=timeout, trust_env=False) as client:
                response = client.get("/health")
                response.raise_for_status()
            return {
                "name": "geti_connectivity",
                "ok": True,
                "message": f"Connected to {session.server_url}.",
            }
        except httpx.HTTPStatusError as exc:
            return {
                "name": "geti_connectivity",
                "ok": False,
                "message": f"Geti API error: {exc.response.status_code}",
            }
        except Exception as exc:
            return {
                "name": "geti_connectivity",
                "ok": False,
                "message": f"Cannot connect to Geti at {session.server_url}: {exc}",
            }

    @property
    def listing_filter_fields(self) -> List[str]:
        return GETI_LISTING_FILTER_FIELDS

    async def get_projects(self, session: _GetiSession, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Fetch project summaries from the unauthenticated Geti 3.0 REST API.

        Args:
            session: Per-request Geti session.
            project_id: If given, fetch only that project instead of listing all.

        Returns:
            List of dicts with "id", "name" and the raw "project" payload.
        """
        if project_id:
            project = (await self._request(session, "GET", f"/projects/{project_id}")).json()
            return [{"id": project["id"], "name": project.get("name", ""), "project": project}]
        projects = (await self._request(session, "GET", "/projects")).json()
        return [{"id": project["id"], "name": project.get("name", ""), "project": project} for project in projects]

    async def _get_project_models(self, session: _GetiSession, project_id: str) -> List[Dict[str, Any]]:
        """Fetch all models registered under a project."""
        return (await self._request(session, "GET", f"/projects/{project_id}/models")).json()

    @staticmethod
    def _variants(model: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Extract the list of downloadable model variants from a model payload."""
        return model.get("variants") or model.get("model_variants") or []

    @staticmethod
    def _variant_format(variant: Dict[str, Any]) -> str:
        """Read a variant's format field.

        The Geti 3.0 REST API names this field "format" (e.g. "openvino",
        "onnx", "pytorch"); "model_format" is accepted as a fallback for
        forward/backward compatibility with other payload shapes.
        """
        return str(variant.get("format", variant.get("model_format", "")))

    @staticmethod
    def _precisions(variant: Dict[str, Any]) -> List[str]:
        """Normalize a variant's precision field to a list of strings."""
        precision = variant.get("precision")
        if precision is None:
            return []
        return list(precision) if isinstance(precision, list) else [precision]

    @staticmethod
    def _match_filter_value(attr_value: Any, filter_value: Any) -> bool:
        """Check if a variant attribute value matches the requested filter value."""
        if isinstance(filter_value, str):
            if isinstance(attr_value, str):
                return attr_value.lower() == filter_value.lower()
            if isinstance(attr_value, list):
                return any(
                    (item.lower() if isinstance(item, str) else item) == filter_value.lower()
                    for item in attr_value
                )
            return False
        if isinstance(attr_value, list):
            return filter_value in attr_value
        return attr_value == filter_value

    def _filter_variants(self, variants: List[Dict[str, Any]], model_format: Optional[str],
                         precision: Optional[str], extra_filters: Optional[Dict[str, Any]] = None
                         ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Filter model variants by format, precision, and any extra filter criteria.

        Returns:
            Tuple of (filtered_variants, ignored_fields) where ignored_fields lists
            extra filter keys that were not present on any variant.
        """
        target_format = model_format or DEFAULT_MODEL_FORMAT
        extra_filters = extra_filters or {}
        filtered = [
            variant for variant in variants
            if (not model_format or self._variant_format(variant).lower() == str(target_format).lower())
            and (not precision or any(
                str(item).lower() == str(precision).lower() for item in self._precisions(variant)
            ))
        ]
        ignored_fields: List[str] = []
        for key, value in extra_filters.items():
            if not any(key in variant for variant in filtered):
                ignored_fields.append(key)
                logger.warning(f"Filter field '{key}' is not present in variant data. This filter will be ignored.")
                continue
            filtered = [
                variant for variant in filtered
                if key in variant and self._match_filter_value(variant.get(key), value)
            ]
        return filtered, ignored_fields

    @staticmethod
    def _project_task_type(project: Dict[str, Any]) -> Optional[str]:
        """Read a project's task type, supporting both nested ("task": {"task_type": ...})
        and flat ("task_type": ...) payload shapes."""
        task = project.get("task")
        if isinstance(task, dict):
            return task.get("task_type")
        return task or project.get("task_type")

    @staticmethod
    def _task_labels(project: Dict[str, Any]) -> List[str]:
        """Read label names from the project's task definition."""
        task = project.get("task")
        labels = task.get("labels") if isinstance(task, dict) else None
        return [label["name"] for label in labels or [] if isinstance(label, dict) and label.get("name")]

    @staticmethod
    def _training_device(model: Dict[str, Any]) -> Optional[str]:
        """Read the device type (cpu, xpu, cuda) the model was trained on; older models have none."""
        training_info = model.get("training_info")
        device = training_info.get("device") if isinstance(training_info, dict) else None
        device_type = device.get("type") if isinstance(device, dict) else None
        return device_type if isinstance(device_type, str) and device_type else None

    def _variant_summary(self, variant: Dict[str, Any]) -> Dict[str, Any]:
        # Metric names differ per task, so keep them generic; only the "testing" subset is reported.
        testing = next((item for item in variant.get("evaluations") or []
                        if isinstance(item, dict) and item.get("subset") == "testing"), {})
        metrics = [metric for metric in testing.get("metrics") or [] if isinstance(metric, dict) and "name" in metric]
        primary = next((metric for metric in metrics if metric.get("primary")), None)
        return {
            "variant_id": variant.get("id", variant.get("variant_id")),
            "model_format": self._variant_format(variant),
            "precision": variant.get("precision"),
            "weights_size": variant.get("weights_size"),
            "optimal_confidence_threshold": variant.get("optimal_confidence_threshold"),
            "metrics": {metric["name"]: metric.get("value") for metric in metrics},
            "primary_metric": {"name": primary["name"], "value": primary.get("value")} if primary else None,
        }

    @staticmethod
    def _training_status(model: Dict[str, Any]) -> Optional[str]:
        training_info = model.get("training_info")
        if not isinstance(training_info, dict):
            return None
        status = training_info.get("status")
        return status if isinstance(status, str) and status else None

    @staticmethod
    def _training_status_error(status: Optional[str]) -> Optional[str]:
        if status == "successful":
            return None
        if status == "failed":
            return "Cannot download model: the requested model failed during training."
        if status == "in_progress":
            return "Cannot download model: model training is still in progress."
        if status is None:
            return "Cannot download model: Geti did not provide a valid training status."
        return f"Cannot download model: training status is '{status}', not 'successful'."

    async def _list_models_async(self, session: _GetiSession, filters: Optional[Dict[str, Any]] = None,
                                 limit: int = 50, offset: int = 0) -> Dict[str, Any]:
        filters = filters or {}
        self._validate_listing_filters(filters)
        requested_training_status = filters.get("training_status")
        if requested_training_status is not None:
            if not isinstance(requested_training_status, str) or not requested_training_status.strip():
                raise ValueError("training_status must be a non-empty string.")
            requested_training_status = requested_training_status.lower()
        requested_training_device = filters.get("training_device")
        if requested_training_device is not None:
            if (not isinstance(requested_training_device, str)
                    or requested_training_device.strip().lower() not in GETI_TRAINING_DEVICE_TYPES):
                raise ValueError(
                    f"training_device must be one of: {', '.join(GETI_TRAINING_DEVICE_TYPES)}. "
                    "Use 'xpu' for Intel GPUs or 'cuda' for NVIDIA GPUs (Geti has no 'gpu' or 'npu' device type)."
                )
            requested_training_device = requested_training_device.strip().lower()
        variant_ranges = [(bounds, getter) for bounds, getter in (
            (parse_numeric_range("weights_size", filters.get("weights_size"), minimum=1, integer=True),
             lambda item: item["weights_size"]),
            (parse_numeric_range(
                "optimal_confidence_threshold", filters.get("optimal_confidence_threshold"), minimum=0, maximum=1),
             lambda item: item["optimal_confidence_threshold"]),
            (parse_numeric_range("primary_metric", filters.get("primary_metric"), minimum=0, maximum=1),
             lambda item: (item["primary_metric"] or {}).get("value")),
        ) if bounds is not None]
        has_variant_filter = bool(variant_ranges) or bool(filters.get("variant_id")) or any(
            filters.get(key) is not None for key in ("model_format", "precision")
        )
        projects = await self.get_projects(session, filters.get("project_id"))
        project_name = str(filters["project_name"]).lower() if filters.get("project_name") is not None else None
        model_name = str(filters["model_name"]).lower() if filters.get("model_name") is not None else None
        model_format, precision = filters.get("model_format"), filters.get("precision")
        architecture = str(filters["architecture"]).lower() if filters.get("architecture") is not None else None
        variant_id = str(filters["variant_id"]) if filters.get("variant_id") is not None else None
        items = []
        for project in projects:
            if project_name and project_name not in str(project["name"]).lower():
                continue
            for model in await self._get_project_models(session, project["id"]):
                if model_name and model_name not in str(model.get("name", "")).lower():
                    continue
                if architecture and architecture not in str(model.get("architecture", "")).lower():
                    continue
                model_training_status = self._training_status(model)
                if requested_training_status is not None and (
                    model_training_status is None or model_training_status.lower() != requested_training_status
                ):
                    continue
                model_training_device = self._training_device(model)
                if requested_training_device is not None and (
                    model_training_device is None or model_training_device.lower() != requested_training_device
                ):
                    continue
                variants = self._variants(model)
                if variant_id:
                    variants = [
                        variant for variant in variants
                        if str(variant.get("id", variant.get("variant_id"))) == variant_id
                    ]
                if model_format is not None or precision is not None:
                    variants, _ = self._filter_variants(variants, model_format, precision)
                summaries = [self._variant_summary(variant) for variant in variants]
                for bounds, getter in variant_ranges:
                    summaries = [item for item in summaries if in_numeric_range(getter(item), bounds)]
                # If any variant filter was given, drop models with no surviving variant.
                if has_variant_filter and not summaries:
                    continue
                task = model.get("task", model.get("task_type", self._project_task_type(project["project"])))
                items.append({
                    "name": model.get("name") or model.get("id", ""), "owner": project["name"],
                    "model_type": str(task) if task is not None else None,
                    "last_modified": model.get("last_updated", model.get("updated_at", model.get("creation_time"))),
                    "metadata": {"project_id": project["id"], "project_name": project["name"],
                                 "model_id": model.get("id"),
                                 "training_status": model_training_status,
                                 "training_device": model_training_device,
                                 "task_labels": self._task_labels(project["project"]),
                                 "variants": summaries,
                                 "architecture": model.get("architecture")},
                })
        return {"items": items[offset:offset + limit], "total": len(items)}

    def list_models(self, filters: Optional[Dict[str, Any]] = None, limit: int = 50,
                    offset: int = 0, **kwargs: Any) -> Dict[str, Any]:
        session = self._session_from_kwargs(kwargs)

        async def _run() -> Dict[str, Any]:
            try:
                return await self._list_models_async(session, filters, limit, offset)
            finally:
                await self._close_session(session)

        return asyncio.run(_run())

    async def search_model(self, session: _GetiSession, model_name: str,
                           precision: Optional[str] = None, revision: Optional[int] = None,
                           model_format: Optional[str] = None, extra_filters: Optional[Dict[str, Any]] = None
                           ) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[List[str]]]:
        """Search all projects for a model by name.

        Returns:
            Tuple of (model_id, project_id, variant_id, error, ignored_fields).
        """
        matching_error = None
        for project in await self.get_projects(session):
            for model in await self._get_project_models(session, project["id"]):
                if str(model.get("name", "")).lower() != model_name.lower():
                    continue
                status_error = self._training_status_error(self._training_status(model))
                if status_error:
                    if matching_error is None:
                        matching_error = status_error
                    continue
                variants, ignored = self._filter_variants(self._variants(model), model_format, precision, extra_filters)
                if not variants:
                    matching_error = "No model variant matched the requested criteria."
                    continue
                variant_id = variants[0].get("id", variants[0].get("variant_id"))
                return model.get("id"), project["id"], variant_id, None, ignored
        return None, None, None, matching_error or f"Model not found: {model_name}", None

    async def select_model_variant(self, model: Dict[str, Any], variant_id: Optional[str],
                                   precision: Optional[str], base_model_id: str,
                                   model_format: Optional[str] = None,
                                   extra_filters: Optional[Dict[str, Any]] = None
                                   ) -> Tuple[Optional[Dict[str, Any]], Optional[List[str]]]:
        variants = self._variants(model)
        if variant_id:
            return next((item for item in variants if item.get("id", item.get("variant_id")) == variant_id), None), None
        if precision or model_format or extra_filters:
            variants, ignored = self._filter_variants(variants, model_format, precision, extra_filters)
            return (variants[0] if variants else None), ignored
        return (variants[0] if variants else None), None

    async def download_model_from_geti(self, session: _GetiSession, model_id: str, output_dir: str,
                                       model_name: str = "", **kwargs: Any) -> Tuple[Optional[str], Optional[str], Optional[List[str]]]:
        try:
            project_id = kwargs.get("project_id")
            if not project_id:
                return None, "Project ID is required for Geti 3.0 model download", None
            detail = (await self._request(session, "GET", f"/projects/{project_id}/models/{model_id}")).json()
            actual_name = str(detail.get("name", ""))
            if model_name and model_name.strip().lower() not in actual_name.lower():
                return None, (
                    f"Model name mismatch: requested name '{model_name}' does not match the "
                    f"model resolved by model_id/project_id (actual name: '{actual_name}'). "
                    f"Refusing to download to avoid silently fetching the wrong model."
                ), None
            status_error = self._training_status_error(self._training_status(detail))
            if status_error:
                return None, status_error, None
            variant, ignored = await self.select_model_variant(
                detail, kwargs.get("variant_id"), kwargs.get("precision"), model_id,
                kwargs.get("model_format"), kwargs.get("extra_filters"),
            )
            if variant is None:
                return None, "No model variant matched the requested criteria", ignored
            variant_id = variant.get("id", variant.get("variant_id"))
            response = await self._request(session, "GET", f"/projects/{project_id}/models/{model_id}/variants/{variant_id}/binary")
            model_dir = os.path.join(output_dir, "geti", model_name.lower(),
                                     str(kwargs.get("precision") or DEFAULT_PRECISION).lower())
            os.makedirs(model_dir, exist_ok=True)
            if kwargs.get("_model_download_dir") is not None:
                kwargs["_model_download_dir"].append(model_dir)
            archive_path = os.path.join(model_dir, "model.zip")
            with open(archive_path, "wb") as model_file:
                model_file.write(response.content)
            await self.extract_model_files(model_dir)
            return model_dir, None, ignored
        except httpx.HTTPStatusError as exc:
            return None, f"Geti API error: {exc.response.status_code}", None
        except Exception as exc:
            logger.error(f"Download failed: {type(exc).__name__}: {exc}")
            return None, f"Download failed: {exc}", None

    async def download(self, model_name: str, output_dir: str, **kwargs: Any) -> Dict[str, Any]:
        session = self._session_from_kwargs(kwargs)
        try:
            config = kwargs.get("config", {}) or {}
            supported = {"precision", "model_format", "variant_id", "model_id", "project_id"}
            extra_filters = {key: value for key, value in config.items() if key not in supported and value is not None}
            precision = str(self._config_str(config.get("precision")) or DEFAULT_PRECISION).lower()
            model_format = self._config_str(config.get("model_format")) or DEFAULT_MODEL_FORMAT
            model_id, project_id, variant_id, error, ignored = await self.search_model(
                session, model_name, precision, model_format=model_format, extra_filters=extra_filters
            ) if not config.get("model_id") or not config.get("project_id") else (
                config["model_id"], config["project_id"], config.get("variant_id"), None, None
            )
            if not model_id or not project_id:
                return {"success": False, "error": error or f"Model not found: {model_name}"}
            path, error, download_ignored = await self.download_model_from_geti(
                session, model_id, output_dir, model_name, project_id=project_id, precision=precision,
                model_format=model_format, variant_id=config.get("variant_id") or variant_id,
                extra_filters=extra_filters, _model_download_dir=kwargs.get("_model_download_dir"),
            )
            if not path:
                return {"success": False, "error": error or "Download failed"}
            ignored_fields = sorted(set((ignored or []) + (download_ignored or [])))
            result = {"model_name": model_name, "source": "geti", "download_path": os.path.join(output_dir, "geti"), "success": True}
            if ignored_fields:
                result["warnings"] = {"ignored_fields": ignored_fields}
            return result
        except Exception as exc:
            logger.error(f"Download error: {type(exc).__name__}: {exc}")
            return {"success": False, "error": str(exc)}
        finally:
            await self._close_session(session)

    @staticmethod
    def _safe_extract_archive(archive_path: str, extract_dir: str) -> None:
        root = os.path.realpath(extract_dir)
        safe = lambda name: os.path.realpath(os.path.join(root, name)).startswith(root + os.sep)
        if zipfile.is_zipfile(archive_path):
            with zipfile.ZipFile(archive_path) as archive:
                for member in archive.namelist():
                    if safe(member):
                        archive.extract(member, extract_dir)
        elif tarfile.is_tarfile(archive_path):
            with tarfile.open(archive_path, "r:gz") as archive:
                archive.extractall(extract_dir, members=[item for item in archive.getmembers() if safe(item.name)],
                                   filter="data")

    async def extract_model_files(self, model_dir: str) -> None:
        """Extract the downloaded archive and flatten a nested 'models' directory, if present."""
        archive_path = os.path.join(model_dir, "model.zip")
        models_dir = os.path.join(model_dir, "models")
        if not os.path.exists(models_dir) and os.path.exists(archive_path):
            self._safe_extract_archive(archive_path, model_dir)
            os.remove(archive_path)
        if not os.path.exists(models_dir):
            return
        try:
            for item in os.listdir(models_dir):
                source, destination = os.path.join(models_dir, item), os.path.join(model_dir, item)
                if os.path.isdir(source):
                    shutil.copytree(source, destination, dirs_exist_ok=True)
                else:
                    shutil.copy2(source, destination)
            shutil.rmtree(models_dir)
        except Exception as exc:
            logger.warning(f"File extraction issue: {exc}")

    def get_download_tasks(self, model_name: str, **kwargs: Any) -> List[DownloadTask]:
        """Get download tasks (not supported)."""
        raise NotImplementedError("Geti plugin does not support task-based downloading")

    def download_task(self, task: DownloadTask, output_dir: str, **kwargs: Any) -> str:
        """Download a task (not supported)."""
        raise NotImplementedError("Geti plugin does not support task-based downloading")

    async def post_process(self, model_name: str, output_dir: str, downloaded_paths: List[str], **kwargs: Any) -> Dict[str, Any]:
        return {"model_name": model_name, "source": "geti", "download_path": output_dir, "success": True}