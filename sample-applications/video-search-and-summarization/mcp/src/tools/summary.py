# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Summarization tools, and the ``POST /summary`` and ``POST /summary/video``
requests they build."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastmcp import Context, FastMCP

from ..clients import VssClient, VssError
from ..projections import (
    caption_progress,
    is_final_summary_done,
    is_number,
    is_timeline_done,
    parse_iso_epoch,
    slim_summary,
    slim_video,
    summary_error,
)
from ..schemas import SummaryVerification, Timeline, VideoSummary
from ._deps import READ_ONLY, STARTS_WORK, Deps, require_video

logger = logging.getLogger(__name__)

#: Frames sampled per chunk when the deployment allows it; the UI default.
PREFERRED_SAMPLING_FRAMES = 6

#: Chunk length in seconds; the UI default.
DEFAULT_CHUNK_DURATION = 18


def _positive_int(name: str, value: Any, *, minimum: int) -> int:
    """Validate an integer option; Pipeline Manager checks none of them."""

    if not is_number(value) or value != int(value):
        raise VssError(f"{name} must be a whole number, got {value!r}.")
    if value < minimum:
        raise VssError(f"{name} must be at least {minimum}, got {value}.")
    return int(value)


def _choose_audio(
    meta: dict[str, Any],
    *,
    audio: bool,
    audio_model: str | None,
    full_transcript_summary: bool,
    final_summary: bool,
) -> dict[str, Any] | None:
    """Return the ``audio`` block, or ``None`` for no transcription.

    As in the UI, audio is on by default with the deployment's default model,
    and silently off when the deployment offers no audio model. Pipeline
    Manager transcribes only when a model is named.
    """

    if not audio:
        return None
    models = [
        option.get("model_id")
        for option in meta.get("audioModels") or []
        if option.get("model_id")
    ]
    if audio_model and audio_model not in models:
        raise VssError(
            f"Unknown audio_model {audio_model!r}; this deployment offers "
            f"{models or 'no audio model'}."
        )
    model = audio_model or meta.get("defaultAudioModel")
    if not model:
        return None
    return {
        "audioModel": model,
        # Full-transcript summarization feeds the final summary, so it is
        # only meaningful alongside one -- the UI disables it otherwise.
        "useFullTranscriptSummary": bool(full_transcript_summary and final_summary),
    }


async def build_summary_body(
    client: VssClient,
    video: dict[str, Any],
    *,
    focus: str | None = None,
    final_summary: bool = True,
    chunk_duration: int | None = None,
    sampling_frames: int | None = None,
    frame_overlap: int | None = None,
    evam_pipeline: str | None = None,
    audio: bool = True,
    audio_model: str | None = None,
    audio_full_transcript_summary: bool = False,
) -> dict[str, Any]:
    """Construct a body that passes ``POST /summary``'s validation, filling
    omitted options with the VSS UI's defaults.

    ``GET /app/config`` supplies what would otherwise be a bare 400:
    ``multiFrame`` above the deployment's maximum, or ``frameOverlap +
    samplingFrame != multiFrame``.

    Raises:
        VssError: If an option is invalid for this deployment.
    """

    config = await client.get_app_config()
    meta = config["meta"]
    # An env var upstream, so it may arrive as a string.
    max_batch = int(config["multiFrame"])

    chunk_duration = _positive_int(
        "chunk_duration",
        DEFAULT_CHUNK_DURATION if chunk_duration is None else chunk_duration,
        minimum=1,
    )
    overlap = _positive_int(
        "frame_overlap",
        config["frameOverlap"] if frame_overlap is None else frame_overlap,
        minimum=0,
    )
    if sampling_frames is None:
        frames = max(1, min(PREFERRED_SAMPLING_FRAMES, max_batch - overlap))
    else:
        frames = _positive_int("sampling_frames", sampling_frames, minimum=1)
    if frames + overlap > max_batch:
        raise VssError(
            f"sampling_frames + frame_overlap is {frames + overlap}, but this "
            f"deployment processes at most {max_batch} frames per batch."
        )

    # Pipeline Manager only checks that a pipeline is named, not which.
    available = [option["value"] for option in meta["evamPipelines"]]
    if evam_pipeline and evam_pipeline not in available:
        raise VssError(
            f"Unknown evam_pipeline {evam_pipeline!r}; this deployment offers "
            f"{available}."
        )

    body: dict[str, Any] = {
        "videoId": video["videoId"],
        "title": slim_video(video)["name"] or video["videoId"],
        "sampling": {
            "chunkDuration": chunk_duration,
            "samplingFrame": frames,
            "frameOverlap": overlap,
            # frameOverlap + samplingFrame == multiFrame by construction.
            "multiFrame": frames + overlap,
        },
        "evam": {"evamPipeline": evam_pipeline or config["evamPipeline"]},
        "produceFinalSummary": bool(final_summary),
    }

    audio_block = _choose_audio(
        meta,
        audio=audio,
        audio_model=audio_model,
        full_transcript_summary=audio_full_transcript_summary,
        final_summary=final_summary,
    )
    if audio_block:
        body["audio"] = audio_block

    if focus:
        body["prompts"] = focus_prompts(config, focus, final_summary=final_summary)

    return body


async def build_video_summary_body(
    client: VssClient,
    video: dict[str, Any],
    *,
    focus: str | None = None,
    chunk_duration: int | None = None,
    sampling_frames: int | None = None,
    frame_overlap: int | None = None,
    frame_width: int | None = None,
    evam_pipeline: str | None = None,
    audio: bool = True,
    audio_model: str | None = None,
    audio_full_transcript_summary: bool = False,
) -> dict[str, Any]:
    """Construct a ``POST /summary/video`` body. Omitted sampling options are
    left to Pipeline Manager, which validates the ranges and caps
    ``samplingFrame`` at the VLM server's frame limit.

    Audio follows :func:`build_summary_body`: on with the default model when
    the deployment offers one, otherwise off, rather than the endpoint's 503.

    Raises:
        VssError: If an option is invalid for this deployment.
    """

    if frame_overlap:
        raise VssError(
            "frame_overlap is not supported with video_input; each chunk is "
            "sent as its own video."
        )

    config = await client.get_app_config()
    meta = config["meta"]

    available = [option["value"] for option in meta["evamPipelines"]]
    if evam_pipeline and evam_pipeline not in available:
        raise VssError(
            f"Unknown evam_pipeline {evam_pipeline!r}; this deployment offers "
            f"{available}."
        )

    body: dict[str, Any] = {
        "videoId": video["videoId"],
        "title": slim_video(video)["name"] or video["videoId"],
    }
    for key, name, value, minimum in (
        ("chunkDuration", "chunk_duration", chunk_duration, 1),
        ("samplingFrame", "sampling_frames", sampling_frames, 1),
        ("frameWidth", "frame_width", frame_width, 1),
    ):
        if value is not None:
            body[key] = _positive_int(name, value, minimum=minimum)
    if evam_pipeline:
        body["evamPipeline"] = evam_pipeline

    audio_block = _choose_audio(
        meta,
        audio=audio,
        audio_model=audio_model,
        full_transcript_summary=audio_full_transcript_summary,
        final_summary=True,
    )
    body["includeAudio"] = audio_block is not None
    if audio_block:
        body["audioModel"] = audio_block["audioModel"]
        body["useFullTranscriptSummary"] = audio_block["useFullTranscriptSummary"]

    if focus:
        body.update(focus_prompts(config, focus, final_summary=True))

    return body


#: Prompts that roll the chunk captions up into the final summary.
SUMMARY_PROMPTS = ("summaryMapPrompt", "summaryReducePrompt", "summarySinglePrompt")


def focus_prompts(
    config: dict[str, Any], focus: str, *, final_summary: bool
) -> dict[str, str]:
    """Extend the deployment's prompts with ``focus``, so the frame captions
    and the final summary built from them both keep it in view.

    The deployment's own prompts are kept, not replaced; a prompt the
    deployment does not define is left to VSS.
    """

    subject = focus.strip()
    instructions = {
        "framePrompt": (
            f"Pay particular attention to: {subject}. "
            "Describe it explicitly whenever it appears."
        )
    }
    if final_summary:
        for name in SUMMARY_PROMPTS:
            instructions[name] = (
                f"Pay particular attention to: {subject}. Say when it appears "
                "and what it does, or say that it does not appear."
            )
    prompts = {}
    for name, instruction in instructions.items():
        base = (config.get(name) or "").strip()
        if name == "framePrompt" or base:
            prompts[name] = f"{base}\n\n{instruction}".strip()
    return prompts


async def run_summary(
    deps: Deps,
    video: dict[str, Any],
    *,
    focus: str | None = None,
    final_summary: bool = True,
    wait_seconds: float | None = None,
    ctx: Context | None = None,
    video_input: bool = False,
    **options: Any,
) -> tuple[str, dict[str, Any] | None, bool]:
    """Start a summary (``options`` go to :func:`build_summary_body`, or
    :func:`build_video_summary_body` with ``video_input``) and wait within
    the budget. Returns ``(state_id, last_state, completed)``.

    Without a final summary ``videoSummaryStatus`` never reaches
    ``complete``, so the timeline is the terminal signal. Progress goes to
    ``ctx`` as MCP notifications, which also keep long calls from timing out.
    """

    if video_input:
        if not final_summary:
            raise VssError(
                "video_input always produces a final summary; leave "
                "final_summary on."
            )
        body = await build_video_summary_body(
            deps.client, video, focus=focus, **options
        )
        state_id = await deps.client.create_video_summary(body)
    else:
        if options.get("frame_width") is not None:
            raise VssError("frame_width applies only with video_input.")
        options.pop("frame_width", None)
        body = await build_summary_body(
            deps.client, video, focus=focus, final_summary=final_summary, **options
        )
        state_id = await deps.client.create_summary(body)

    async def report(state: dict[str, Any]) -> None:
        progress = caption_progress(state)
        await ctx.report_progress(
            progress["complete"],
            progress["total"] or None,
            f"Captioned {progress['complete']} of {progress['total']} chunks",
        )

    is_done = is_final_summary_done if final_summary else is_timeline_done
    state, completed = await deps.client.poll_state(
        state_id,
        lambda state: is_done(state) or summary_error(state) is not None,
        wait_seconds=(
            deps.settings.default_wait_seconds
            if wait_seconds is None
            else wait_seconds
        ),
        poll_interval_seconds=deps.settings.poll_interval_seconds,
        on_state=report if ctx else None,
    )
    failed = state is not None and summary_error(state) is not None
    return state_id, state, completed and not failed


def produced_final_summary(state: dict[str, Any]) -> bool:
    """Whether a run was asked for a final summary; VSS defaults to yes."""

    return (state.get("systemConfig") or {}).get("produceFinalSummary") is not False


async def summarize_video(
    deps: Deps,
    video_id: str,
    *,
    focus: str | None = None,
    final_summary: bool = True,
    wait_seconds: float | None = None,
    ctx: Context | None = None,
    video_input: bool = False,
    **options: Any,
) -> VideoSummary:
    """Caption a video chunk by chunk and, by default, roll the captions up
    into a final summary, as VSS does. Returns only the final summary then,
    or the full timeline with ``final_summary=False``. ``completed`` is false
    when the wait budget expires first or the run fails; a failed run also
    carries ``failed`` and ``error``.

    ``options`` are the sampling, EVAM and audio options of
    :func:`build_summary_body`. With ``video_input`` the run goes through
    ``POST /summary/video`` instead (see :func:`build_video_summary_body`).

    Raises:
        VssError: If the video does not exist or the pipeline cannot start.
    """

    video = await require_video(deps, video_id)
    state_id, state, completed = await run_summary(
        deps,
        video,
        focus=focus,
        final_summary=final_summary,
        wait_seconds=wait_seconds,
        ctx=ctx,
        video_input=video_input,
        **options,
    )

    result = slim_summary(
        state or {"videoId": video_id, "stateId": state_id},
        final_summary=final_summary,
        include_timeline=not final_summary,
    )
    return {**result, "state_id": state_id, "completed": completed}


async def get_video_timeline(
    deps: Deps, video_id: str | None = None, state_id: str | None = None
) -> Timeline:
    """Return the caption timeline of a run, by ``state_id`` or else the
    most recently created run for ``video_id`` (preferring a completed one).

    Raises:
        VssError: If neither argument is given, or no run exists.
    """

    state = await _resolve_run(deps, video_id=video_id, state_id=state_id)
    return slim_summary(state, final_summary=produced_final_summary(state))


async def _resolve_run(
    deps: Deps, *, video_id: str | None, state_id: str | None
) -> dict[str, Any]:
    """Return the UI state of run ``state_id``, or else of the most recently
    created run for ``video_id``, preferring a completed one."""

    if state_id:
        state = await deps.client.get_ui_state(state_id)
        if not state:
            raise VssError(f"No pipeline run with id {state_id}.")
        return state

    if not video_id:
        raise VssError("Provide either video_id or state_id.")

    states = [
        state
        for state in await deps.client.list_ui_states()
        if state.get("videoId") == video_id
    ]
    if not states:
        raise VssError(
            f"Video {video_id} has not been summarized yet. Call "
            "vss_summarize_video first."
        )
    done = [state for state in states if is_timeline_done(state)]
    return await _newest_run(deps, done or states)


async def verify_summary_segments(
    deps: Deps,
    *,
    video_id: str | None = None,
    state_id: str | None = None,
    start_s: float | None = None,
    end_s: float | None = None,
    mode: str = "video",
    prompt: str | None = None,
    include_transcript: bool = True,
) -> SummaryVerification:
    """Re-caption the segments of a run between ``start_s`` and ``end_s``
    from the frames the run stored, and pair each new caption with the
    stored one."""

    if state_id:
        run_id = state_id
    else:
        run_id = (await _resolve_run(deps, video_id=video_id, state_id=None))[
            "stateId"
        ]

    body: dict[str, Any] = {"mode": mode, "includeTranscript": include_transcript}
    if start_s is not None:
        body["startSeconds"] = start_s
    if end_s is not None:
        body["endSeconds"] = end_s
    if prompt and prompt.strip():
        body["framePrompt"] = prompt.strip()

    result = await deps.client.verify_summary(run_id, body)
    return {
        "state_id": result.get("summaryPipelineId", run_id),
        "video_id": result.get("videoId"),
        "mode": result.get("mode", mode),
        "original_mode": result.get("originalMode"),
        "model": result.get("model"),
        "segments": [
            {
                "start_s": segment.get("startSeconds"),
                "end_s": segment.get("endSeconds"),
                "frame_count": segment.get("frameCount"),
                "original_caption": (segment.get("originalSummary") or "").strip(),
                "verification_caption": (
                    segment.get("verificationSummary") or ""
                ).strip(),
                "inference_s": segment.get("inferenceSeconds"),
            }
            for segment in result.get("segments") or []
        ],
    }


async def _newest_run(deps: Deps, states: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the most recently created of ``states``.

    ``GET /summary/ui`` is in no defined order (an unsorted database read),
    so creation times come from each run's raw state. A run whose time
    cannot be read sorts oldest; ties keep the backend's order.
    """

    if len(states) == 1:
        return states[0]

    async def created(state: dict[str, Any]) -> float:
        try:
            stamp = await deps.client.get_state_created_at(state["stateId"])
        except VssError as exc:
            logger.warning(
                "Creation time of run %s unreadable; ranking it oldest: %s",
                state["stateId"], exc,
            )
            stamp = None
        epoch = parse_iso_epoch(stamp)
        return epoch if epoch is not None else float("-inf")

    epochs = await asyncio.gather(*(created(state) for state in states))
    newest = max(range(len(states)), key=lambda index: (epochs[index], index))
    return states[newest]


def register(mcp: FastMCP, deps: Deps) -> None:
    """Register the summarization tools on ``mcp`` where summary is on.

    The read-only timeline tool follows the feature too: without captioning
    runs it can only answer "not summarized yet", which a model acts on by
    starting a summarization this deployment cannot run.
    """

    if not deps.features.summary:
        return

    @mcp.tool(annotations=STARTS_WORK)
    async def vss_summarize_video(
        ctx: Context,
        video_id: str,
        focus: str | None = None,
        final_summary: bool = True,
        chunk_duration: int | None = None,
        sampling_frames: int | None = None,
        frame_overlap: int | None = None,
        evam_pipeline: str | None = None,
        audio: bool = True,
        audio_model: str | None = None,
        audio_full_transcript_summary: bool = False,
        video_input: bool = False,
        frame_width: int | None = None,
        wait_seconds: float | None = None,
    ) -> VideoSummary:
        """Summarize a video and return its final summary, in full.

        Defaults match the VSS UI and API. Set final_summary=false to get
        the chunk-level timeline (what happens when) instead, which is
        faster. failed=true means the run stopped with an error (see error);
        otherwise completed=false means the wait budget ran out: call
        vss_get_video_summary_timeline with state_id later for the result. Leave
        the sampling, pipeline and audio options unset unless the user asks
        for them; an invalid value is rejected with the allowed ones.

        Args:
            video_id: Video to summarize.
            focus: Steer the captions and the final summary, e.g.
                "forklifts and pedestrians". Extends the deployment's
                prompts rather than replacing them.
            final_summary: Roll the captions up into one prose summary and
                return only that (default true, as in VSS). False returns
                the timeline instead.
            chunk_duration: Seconds of video per chunk (default 18; 30 with
                video_input).
            sampling_frames: Frames sampled per chunk (default 6, capped by
                the deployment's batch size; 16 with video_input, capped by
                the VLM server's video frame limit).
            frame_overlap: Frames shared with the previous chunk (default:
                the deployment's setting, normally 0). sampling_frames +
                frame_overlap must not exceed the deployment's batch size.
            evam_pipeline: Video ingestion pipeline, e.g. "object_detection"
                or "video_ingestion" (default: the deployment's).
            audio: Transcribe the audio track when the deployment offers an
                audio model (default true).
            audio_model: Audio model id (default: the deployment's).
            audio_full_transcript_summary: Summarize the full transcript,
                for speech-heavy videos. Only applies with final_summary.
            video_input: Summarize in one pass using the VLM's video
                modality: each chunk's frames go to the VLM as one short
                video instead of separate images, which is much faster on
                OpenVINO Model Server 2026.5 or later. Needs final_summary
                and no frame_overlap. If the VLM server cannot take video
                input, the run fails with its error.
            frame_width: Frame width in pixels with video_input (160-800,
                default 480). Smaller is faster; larger keeps more detail.
            wait_seconds: How long to wait before returning a progress handle.
        """

        return await summarize_video(
            deps,
            video_id,
            focus=focus,
            final_summary=final_summary,
            wait_seconds=wait_seconds,
            ctx=ctx,
            chunk_duration=chunk_duration,
            sampling_frames=sampling_frames,
            frame_overlap=frame_overlap,
            evam_pipeline=evam_pipeline,
            audio=audio,
            audio_model=audio_model,
            audio_full_transcript_summary=audio_full_transcript_summary,
            video_input=video_input,
            frame_width=frame_width,
        )

    @mcp.tool(annotations=READ_ONLY)
    async def vss_get_video_summary_timeline(
        video_id: str | None = None, state_id: str | None = None
    ) -> Timeline:
        """Return the full caption timeline of an already-summarized video,
        with its final summary when the run produced one.

        failed=true means the run stopped with an error (see error);
        otherwise completed=false means the run is still going.

        Args:
            video_id: Video whose most recently created run should be used,
                preferring a completed one.
            state_id: A specific run, taking precedence over video_id.
        """

        return await get_video_timeline(deps, video_id=video_id, state_id=state_id)

    @mcp.tool(annotations=READ_ONLY)
    async def vss_verify_summary_segments(
        video_id: str | None = None,
        state_id: str | None = None,
        start_s: float | None = None,
        end_s: float | None = None,
        mode: Literal["video", "image"] = "video",
        prompt: str | None = None,
        include_transcript: bool = True,
    ) -> SummaryVerification:
        """Cross-check captions of an already-summarized video: re-caption
        the chosen segments from the exact frames the run stored and return
        each new caption next to the stored one. Nothing is changed.

        Use it to double-check a claim from vss_get_video_summary_timeline:
        pass that entry's start_s and end_s. Agreement supports the stored
        caption; a disagreement means the segment is worth reviewing. It
        waits for the VLM, one request per segment, at most 10 segments.

        Args:
            video_id: Video whose most recently created run should be used,
                preferring a completed one.
            state_id: A specific run, taking precedence over video_id.
            start_s: Start of the time range, in seconds; defaults to 0.
            end_s: End of the time range, in seconds; defaults to the end.
            mode: "video" sends each segment's frames as one clip (the VLM's
                video modality); "image" sends them as separate images.
                Use the mode the run did not use for an independent check.
            prompt: Question for the VLM instead of the run's own prompt,
                e.g. to ask about one detail of the caption.
            include_transcript: Add the segment's audio transcript, as the
                run did.
        """

        return await verify_summary_segments(
            deps,
            video_id=video_id,
            state_id=state_id,
            start_s=start_s,
            end_s=end_s,
            mode=mode,
            prompt=prompt,
            include_transcript=include_transcript,
        )
