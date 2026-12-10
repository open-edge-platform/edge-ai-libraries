# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from internal_types import InternalAudioJobErrorCode


_SERVICE_ERROR_MESSAGES = {
    InternalAudioJobErrorCode.SERVICE_BUSY: "The speech service is busy. Try again later.",
    InternalAudioJobErrorCode.TIMEOUT: "Speech conversion timed out. Try a shorter input.",
    InternalAudioJobErrorCode.INPUT_REJECTED: (
        "The speech service rejected the input or selected device."
    ),
    InternalAudioJobErrorCode.SERVICE_UNAVAILABLE: "The speech service is unavailable.",
}


class SpeechServiceError(RuntimeError):
    """A speech service failed with a sanitized, safe-to-log message."""

    def __init__(
        self,
        code: InternalAudioJobErrorCode,
        detail: str | None = None,
        *,
        upstream_status: int | None = None,
    ) -> None:
        super().__init__(detail or _SERVICE_ERROR_MESSAGES[code])
        self.code = code
        self.upstream_status = upstream_status


class AudioJobCapacityError(RuntimeError):
    """All Audio execution slots are occupied."""


class AudioJobsClosingError(RuntimeError):
    """Audio job admission has closed for backend shutdown."""


class SampleAudioDownloadError(RuntimeError):
    """An allowlisted sample could not be downloaded or validated."""


class SampleAudioDownloadTimeoutError(SampleAudioDownloadError):
    """An allowlisted sample download exceeded its deadline."""


class SampleAudioStorageError(RuntimeError):
    """A downloaded sample could not be installed locally."""


class AudioPipelineError(Exception):
    """An audio pipeline operation cannot be performed."""


class AudioPipelineNotFoundError(AudioPipelineError):
    pass


class AudioPipelineVariantNotFoundError(AudioPipelineError):
    pass


class AudioRecordingNotFoundError(AudioPipelineError):
    pass


class AudioTTSInputNotAcceptedError(AudioPipelineError):
    pass


class AudioSTTInputNotAcceptedError(AudioPipelineError):
    pass


class AudioRecordingInputNotAcceptedError(AudioPipelineError):
    pass


class AudioInputTooLargeError(AudioPipelineError):
    pass


class AudioJobNotFoundError(AudioPipelineError):
    pass


class AudioJobNotRunningError(AudioPipelineError):
    pass
