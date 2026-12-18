# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
class SpeechInputError(ValueError):
    """A speech request the configured model cannot serve as asked.

    Raised by the TTS adapters for caller input (text, voice, language,
    instructions). The endpoints count it as a caller rejection; any other
    ``ValueError`` from synthesis is a backend failure and counts as an error.
    """
