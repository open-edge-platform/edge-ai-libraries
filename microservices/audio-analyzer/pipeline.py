import logging
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Iterator

from components.asr_component import ASRComponent
from components.ffmpeg.audio_preprocessing import chunk_by_silence
from dto.audiosource import AudioSource
from utils.asr_pool_config import POOL_FINAL, POOL_PREVIEW, resolve_pool_config
from utils.config_loader import config
from utils.openvino_runtime_validation import resolve_asr_device
from utils.app_paths import get_session_dir
from utils.storage_manager import StorageManager
from utils.session_manager import generate_session_id

logger = logging.getLogger(__name__)

SENTIMENT_ENABLED = getattr(config, "sentiment", None) and getattr(config.sentiment, "enabled", False)
DELETE_CHUNK_AFTER_USE = getattr(config.pipeline, "delete_chunks_after_use", True)
SESSION_STATE_FILENAME = "session_state.json"

class Pipeline:
    #: Valid values for the ``pool`` argument. ``"final"`` is the persisted,
    #: caller-facing path; ``"preview"`` is the non-destructive realtime
    #: snapshot path. The two keep separate ASR model instances.
    POOL_FINAL = POOL_FINAL
    POOL_PREVIEW = POOL_PREVIEW
    #: Class default, so an instance made without __init__ still persists.
    persist = True

    def __init__(self, session_id=None, temperature=None, append_to_session: bool = False, speaker_scope_id=None,
                 diarization: bool | None = None, device: str | None = None, pool: str = POOL_FINAL,
                 persist: bool = True, speaker_options=None, request_stats=None, metrics_operation=None):
        """Build a transcription pipeline.

        Args:
            session_id: Existing session to attach to; generated when omitted.
            temperature: ASR sampling temperature; falls back to config.
            append_to_session: Accumulate this call's output into the session's
                persisted ``session_state.json``. Controls persistence ONLY.
            speaker_scope_id: Stable scope key for speaker enrollment.
            diarization: Per-request narrowing override for diarization.
            device: Per-request ASR device override (final pool only).
            pool: Which ASR model pool to run on, ``"final"`` or ``"preview"``.
                Chosen explicitly by the caller — never inferred from
                ``append_to_session``, since a brand-new session's first
                persisted call also has ``append_to_session=False`` and must
                still run on the final model.
            persist: Write the result to the session's state files. False makes
                a final-pool call a pure decode, like a preview-pool call; the
                caller then persists it with :meth:`append_precomputed`.
            speaker_options: Opt-in ``SpeakerOptions`` (whole-file diarization,
                speaker profiles); None keeps per-chunk diarization.
            request_stats: Per-request timing accumulator
                (``utils.metrics.RequestStats``) for a counted request; passed
                on to the ASR component. ``None`` disables upload metrics.
            metrics_operation: Fixed operation and mode for native and stage
                metrics. ``None`` leaves warm-ups and internal calls untracked.
        """
        logger.info("pipeline initialized")
        self.session_id = session_id or generate_session_id()
        self.append_to_session = append_to_session
        self.pool = pool
        self.persist = persist
        self.metrics_operation = metrics_operation
        self.temperature = config.models.asr.temperature if temperature is None else temperature
        # The preview pool may use a different model/device than the final
        # pool; every key falls back to the main asr config when unset, so
        # existing single-model deployments are unaffected. The per-request
        # `device` override applies to the final pool only -- the preview pool
        # is an internal latency optimisation, not a caller-selectable path.
        pool_cfg = resolve_pool_config(pool, device_override=device)
        self.asr_model_name = pool_cfg.name
        self.asr_component = ASRComponent(
            self.session_id,
            provider=pool_cfg.provider,
            model_name=pool_cfg.name,
            device=resolve_asr_device(pool_cfg.provider, pool_cfg.name, pool_cfg.device),
            temperature=self.temperature,
            speaker_scope_id=speaker_scope_id,
            diarization=diarization,
            pool=pool,
            speaker_options=speaker_options,
            request_stats=request_stats,
            metrics_operation=metrics_operation,
            weight_format=pool_cfg.weight_format,
        )
        self.sentiment_component = None
        if SENTIMENT_ENABLED:
            from components.sentiment_component import SentimentComponent
            self.sentiment_component = SentimentComponent()
        self._session_state = self._load_session_state()

    # ── helpers ───────────────────────────────────────────────────────────────

    def _run_sentiment(self, chunk_path: str) -> dict:
        """Run sentiment on a chunk path; returns empty dict if disabled."""
        if self.sentiment_component and chunk_path:
            if self.metrics_operation is not None:
                return self.sentiment_component.analyze(chunk_path, metrics_operation=self.metrics_operation)
            return self.sentiment_component.analyze(chunk_path)
        return {}

    def _cleanup_chunk(self, chunk: dict | None) -> None:
        """Delete a temporary chunk file produced by the chunker.

        Skipped for ``passthrough`` chunks: those are not ffmpeg-derived
        temporaries but the caller's own saved upload, which the storage
        layer owns and other endpoints may still read.
        """
        if not chunk or chunk.get("passthrough"):
            return
        chunk_path = chunk.get("chunk_path")
        if DELETE_CHUNK_AFTER_USE and chunk_path and os.path.exists(chunk_path):
            os.remove(chunk_path)

    def _get_session_state_path(self) -> str:
        return os.path.join(get_session_dir(self.session_id), SESSION_STATE_FILENAME)

    def _write_session_state(self, state: dict) -> None:
        state_path = self._get_session_state_path()
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, ensure_ascii=False)

    def _load_session_state(self) -> dict:
        if not self.append_to_session:
            return {
                "language": None,
                "duration": 0.0,
                "text": "",
                "segments": [],
                "chunk_sentiments": [],
            }

        state_path = self._get_session_state_path()
        if not os.path.isfile(state_path):
            return {
                "language": None,
                "duration": 0.0,
                "text": "",
                "segments": [],
                "chunk_sentiments": [],
            }

        with open(state_path, encoding="utf-8") as handle:
            data = json.load(handle)

        if isinstance(data, list):
            data = data[-1] if data else {}

        return {
            "language": data.get("language"),
            "duration": float(data.get("duration", 0.0)),
            "text": data.get("text", ""),
            "segments": data.get("segments", []),
            "chunk_sentiments": data.get("chunk_sentiments", []),
        }

    def _offset_segment(self, segment: dict, offset: float) -> dict:
        adjusted = dict(segment)
        adjusted["start"] = float(adjusted.get("start", 0.0)) + offset
        adjusted["end"] = float(adjusted.get("end", 0.0)) + offset
        return adjusted

    def _apply_offset_to_chunk(self, chunk_transcription: dict, offset: float) -> dict:
        adjusted = dict(chunk_transcription)
        adjusted["start_time"] = float(chunk_transcription.get("start_time", 0.0)) + offset
        adjusted["end_time"] = float(chunk_transcription.get("end_time", 0.0)) + offset
        adjusted["segments"] = [self._offset_segment(segment, offset) for segment in chunk_transcription.get("segments", [])]
        return adjusted

    def _persist_session_outputs(
        self,
        language: str | None,
        duration: float,
        text: str,
        segments: list[dict],
        chunk_sentiments: list[dict],
    ) -> None:
        project_path = get_session_dir(self.session_id)
        transcript_path = os.path.join(project_path, "transcription.txt")
        timestamped_path = os.path.join(project_path, "timestamped_transcription.txt")

        StorageManager.save(transcript_path, f"{text.strip()}\n" if text else "", append=False)

        timestamped_lines = [
            f"[{round(float(segment.get('start', 0.0)), 2)} - {round(float(segment.get('end', 0.0)), 2)}]: {segment.get('text', '').strip()}"
            for segment in segments
            if segment.get("text", "").strip()
        ]
        StorageManager.save(timestamped_path, "\n".join(timestamped_lines) + ("\n" if timestamped_lines else ""), append=False)
        self._write_session_state({
            "language": language,
            "duration": round(duration, 3),
            "text": text,
            "segments": segments,
            "chunk_sentiments": chunk_sentiments,
        })

    def _iter_chunk_transcriptions(self, input, language: str | None = None):
        """Yield (chunk_transcription, sentiment_result) for each chunk.
        ASR and sentiment run in parallel via a thread pool."""
        audio_path = getattr(input, "audio_filename", None)
        prepare = getattr(self.asr_component, "prepare_file_diarization", None)
        if audio_path and prepare and getattr(input, "source_type", None) != AudioSource.MICROPHONE:
            prepare(audio_path)
        chunk_generator = chunk_by_silence(input, self.session_id)

        if not SENTIMENT_ENABLED:
            for chunk in self.asr_component.process(chunk_generator, language=language):
                self._cleanup_chunk(chunk)
                yield chunk, {}
            return

        # Buffer chunks so we can fan-out ASR + sentiment concurrently
        with ThreadPoolExecutor(max_workers=2) as pool:
            for chunk_transcription in self.asr_component.process(chunk_generator, language=language):
                chunk_path = chunk_transcription.get("chunk_path")
                fut = pool.submit(self._run_sentiment, chunk_path)
                sentiment = fut.result()
                self._cleanup_chunk(chunk_transcription)
                yield chunk_transcription, sentiment

    def _build_verbose_segment(self, segment_id: int, segment: dict, include_speaker: bool = False) -> dict:
        verbose_segment = {
            "id": segment_id,
            "seek": 0,
            "start": float(segment.get("start", 0.0)),
            "end": float(segment.get("end", 0.0)),
            "text": segment.get("text", "").strip(),
            "tokens": [],
            "temperature": self.temperature,
            "avg_logprob": segment.get("avg_logprob"),
            "compression_ratio": segment.get("compression_ratio"),
            "no_speech_prob": segment.get("no_speech_prob"),
        }
        if include_speaker and "speaker" in segment:
            verbose_segment["speaker"] = segment["speaker"]
            # Cross-conversation primary-speaker verdict. Resolved here against
            # the enrolled reference voice, so downstream consumers do not have
            # to re-derive it from per-request speaker labels.
            if "is_primary" in segment:
                verbose_segment["is_primary"] = bool(segment["is_primary"])
            # Known-speaker label from the request's speaker_profiles / unknown_speaker_label.
            if "speaker_label" in segment:
                verbose_segment["speaker_label"] = segment["speaker_label"]
            if "speaker_similarity" in segment:
                verbose_segment["speaker_similarity"] = segment["speaker_similarity"]
        return verbose_segment

    def _speaker_summary(self) -> list[dict] | None:
        summary = getattr(getattr(self, "asr_component", None), "speaker_summary", None)
        result = summary() if callable(summary) else None
        return result if isinstance(result, list) else None

    def _resolve_output_language(
        self,
        current_language: str | None,
        chunk_transcription: dict,
    ) -> str | None:
        return current_language or chunk_transcription.get("language")

    def stream_transcribe(self, input, language: str | None = None):
        detected_language = language or self._session_state.get("language")
        base_duration = float(self._session_state.get("duration", 0.0))
        all_segments = [dict(segment) for segment in self._session_state.get("segments", [])]
        text_parts = [self._session_state["text"]] if self._session_state.get("text") else []
        duration = base_duration
        chunk_sentiments = list(self._session_state.get("chunk_sentiments", []))
        chunk_index_offset = len(chunk_sentiments)

        for chunk_index, (chunk_transcription, sentiment) in enumerate(
            self._iter_chunk_transcriptions(input, language=language)
        ):
            chunk_transcription = self._apply_offset_to_chunk(chunk_transcription, base_duration)
            detected_language = self._resolve_output_language(detected_language, chunk_transcription)
            chunk_text = chunk_transcription.get("text", "").strip()
            if chunk_text:
                text_parts.append(chunk_text)
            if sentiment:
                chunk_sentiments.append(sentiment)

            verbose_segments = []
            for segment in chunk_transcription.get("segments", []):
                all_segments.append(segment)
                duration = max(duration, float(segment.get("end", 0.0)))
                verbose_segments.append(
                    self._build_verbose_segment(len(all_segments) - 1, segment, include_speaker=True)
                )

            duration = max(duration, float(chunk_transcription.get("end_time", 0.0)))

            chunk_event = {
                "event": "transcription.chunk",
                "chunk_index": chunk_index_offset + chunk_index,
                "language": detected_language,
                "start_time": float(chunk_transcription.get("start_time", 0.0)),
                "end_time": float(chunk_transcription.get("end_time", 0.0)),
                "text": chunk_text,
                "segments": verbose_segments,
                "is_final": False,
            }
            if sentiment:
                chunk_event["sentiment"] = sentiment
            yield chunk_event

        final_text = "\n".join(part for part in text_parts if part).strip()

        final_event = {
            "event": "transcription.completed",
            "language": detected_language,
            "duration": round(duration, 3),
            "text": final_text,
            "segments": [
                self._build_verbose_segment(index, segment, include_speaker=True)
                for index, segment in enumerate(all_segments)
            ],
            "is_final": True,
        }
        speakers = self._speaker_summary()
        if speakers is not None:
            final_event["speakers"] = speakers
        if chunk_sentiments:
            from components.sentiment_component import SentimentComponent
            final_event["sentiment_summary"] = SentimentComponent.aggregate(
                chunk_sentiments,
                recency_weight=getattr(config.sentiment, "recency_weight", 0.7),
                peak_label=getattr(config.sentiment, "peak_label", "angry"),
            )
        # Preview-pool calls are non-destructive scratch decodes and must never
        # mutate the persisted session_state.json — otherwise the next REAL
        # commit's _load_session_state() picks up the scratch call's
        # non-cumulative duration/segments, corrupting its offset math. Final-pool
        # calls always persist, including the first call of a brand-new session
        # (append_to_session=False), which still owns the session's state file.
        if self.pool != self.POOL_PREVIEW and self.persist:
            self._persist_session_outputs(detected_language, duration, final_text, all_segments, chunk_sentiments)
        yield final_event

    @classmethod
    def persisted_text(cls, session_id: str) -> str:
        """The session transcript persisted so far ("" for a new session)."""
        self = cls.__new__(cls)
        self.session_id = session_id
        self.append_to_session = True
        return (self._load_session_state().get("text") or "").strip()

    @classmethod
    def append_precomputed(cls, session_id: str, utterance: dict, audio_duration: float) -> dict:
        """Persist an utterance that was already transcribed, as transcribe() would.

        Used by the realtime low-latency mode: when a full-buffer preview
        already decoded exactly the audio being committed, the commit reuses
        that result instead of decoding the same audio again.

        Args:
            session_id: Session whose state the utterance is appended to.
            utterance: A transcribe() result for this utterance alone (no
                session state), segment times relative to the utterance start.
            audio_duration: Length of the committed audio in seconds. The
                session duration advances by this, so later utterances get the
                same time offset they would get after a normal decode.

        Returns:
            The cumulative session result, same shape as transcribe().
        """
        # No ASR model is needed here, so skip __init__ (which builds an
        # ASRComponent and probes OpenVINO devices) and set only what the
        # session-state helpers read.
        self = cls.__new__(cls)
        self.session_id = session_id
        self.append_to_session = True
        self.pool = POOL_FINAL
        self.persist = True
        self.temperature = config.models.asr.temperature
        self._session_state = self._load_session_state()

        base_duration = float(self._session_state.get("duration", 0.0))
        segments = [dict(segment) for segment in self._session_state.get("segments", [])]
        text_parts = [self._session_state["text"]] if self._session_state.get("text") else []
        language = self._session_state.get("language") or utterance.get("language")
        chunk_sentiments = list(self._session_state.get("chunk_sentiments", []))

        text = (utterance.get("text") or "").strip()
        if text:
            text_parts.append(text)
        for segment in utterance.get("segments") or []:
            raw = {k: v for k, v in segment.items() if k not in ("id", "seek", "tokens", "temperature")}
            segments.append(self._offset_segment(raw, base_duration))
        duration = base_duration + max(0.0, float(audio_duration))
        for segment in segments:
            duration = max(duration, float(segment.get("end", 0.0)))

        full_text = "\n".join(part for part in text_parts if part).strip()
        result = {
            "task": "transcribe",
            "language": language,
            "duration": round(duration, 3),
            "text": full_text,
            "segments": [self._build_verbose_segment(i, seg, include_speaker=True) for i, seg in enumerate(segments)],
        }
        self._persist_session_outputs(language, duration, full_text, segments, chunk_sentiments)
        return result

    def transcribe(self, input, language: str | None = None) -> dict:
        detected_language = language or self._session_state.get("language")
        base_duration = float(self._session_state.get("duration", 0.0))
        segments = [dict(segment) for segment in self._session_state.get("segments", [])]
        text_parts = [self._session_state["text"]] if self._session_state.get("text") else []
        duration = base_duration
        chunk_sentiments = list(self._session_state.get("chunk_sentiments", []))

        for chunk_transcription, sentiment in self._iter_chunk_transcriptions(input, language=language):
            chunk_transcription = self._apply_offset_to_chunk(chunk_transcription, base_duration)
            detected_language = self._resolve_output_language(detected_language, chunk_transcription)
            chunk_text = chunk_transcription.get("text", "").strip()
            if chunk_text:
                text_parts.append(chunk_text)
            if sentiment:
                chunk_sentiments.append(sentiment)

            for segment in chunk_transcription.get("segments", []):
                segments.append(segment)
                duration = max(duration, float(segment.get("end", 0.0)))

            duration = max(duration, float(chunk_transcription.get("end_time", 0.0)))

        full_text = "\n".join(part for part in text_parts if part).strip()

        verbose_segments = []
        for index, segment in enumerate(segments):
            verbose_segments.append(self._build_verbose_segment(index, segment, include_speaker=True))

        result = {
            "task": "transcribe",
            "language": detected_language,
            "duration": round(duration, 3),
            "text": full_text,
            "segments": verbose_segments,
        }
        speakers = self._speaker_summary()
        if speakers is not None:
            result["speakers"] = speakers

        if chunk_sentiments:
            from components.sentiment_component import SentimentComponent
            result["sentiment_summary"] = SentimentComponent.aggregate(
                chunk_sentiments,
                recency_weight=getattr(config.sentiment, "recency_weight", 0.7),
                peak_label=getattr(config.sentiment, "peak_label", "angry"),
            )

        # Same guard as stream_transcribe() -- see comment there. A preview-pool
        # call must be a pure read: it must not persist its own
        # duration/segments over the real session's state.
        if self.pool != self.POOL_PREVIEW and self.persist:
            self._persist_session_outputs(detected_language, duration, full_text, segments, chunk_sentiments)

        return result