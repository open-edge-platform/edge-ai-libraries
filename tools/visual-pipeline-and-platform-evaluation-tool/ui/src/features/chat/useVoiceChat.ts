// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useRef, useState } from "react";
import { API_BASE_URL } from "@/api/apiSlice";
import {
  type ChatServableState,
  type ChatServableStatusResponse,
  type VoiceChatModelResponse,
  useGetVoiceChatModelsStatusVoiceChatServablesGetQuery,
  useListVoiceChatModelsVoiceChatModelsGetQuery,
  useLoadVoiceChatModelsVoiceChatServablesPostMutation,
} from "@/api/api.generated";
import { handleApiError } from "@/lib/apiUtils";

export type VoiceDevice = "CPU" | "GPU" | "NPU";

function pickModel(
  models: VoiceChatModelResponse[],
  preferred: string | null | undefined,
): VoiceChatModelResponse | undefined {
  const shortName = preferred?.split("/").pop()?.toLowerCase();
  return (
    models.find((model) => model.name === preferred) ??
    (shortName
      ? models.find((model) => model.name.toLowerCase().includes(shortName))
      : undefined) ??
    models[0]
  );
}

function servableState(
  status: ChatServableStatusResponse | null | undefined,
  modelId: string,
  device: VoiceDevice,
): ChatServableState {
  if (!status || status.model_id !== modelId || status.device !== device)
    return "LOADING";
  return status.state;
}

async function readError(response: Response, fallback: string) {
  try {
    const payload: unknown = await response.json();
    if (
      payload &&
      typeof payload === "object" &&
      "detail" in payload &&
      typeof payload.detail === "string"
    )
      return payload.detail;
  } catch {
    // Non-JSON responses can originate from the reverse proxy.
  }
  return `${fallback} (HTTP ${response.status}).`;
}

/** Speech-to-text and text-to-speech models of the Audio Chatbot and their OVMS servables. */
export function useVoiceChat({
  enabled,
  defaultStt,
  defaultTts,
  defaultVoice,
  defaultDevice,
}: {
  enabled: boolean;
  defaultStt?: string | null;
  defaultTts?: string | null;
  defaultVoice?: string | null;
  defaultDevice: VoiceDevice;
}) {
  const {
    data: models,
    isLoading: modelsLoading,
    refetch: refetchModels,
  } = useListVoiceChatModelsVoiceChatModelsGetQuery(undefined, {
    skip: !enabled,
    refetchOnMountOrArgChange: true,
  });
  const sttModels = models?.speech_to_text ?? [];
  const ttsModels = models?.text_to_speech ?? [];
  const [sttId, setSttId] = useState<string | null>(null);
  const [ttsId, setTtsId] = useState<string | null>(null);
  const [voice, setVoice] = useState<string | null>(null);
  const [device, setDevice] = useState<VoiceDevice>(defaultDevice);
  const [speakReplies, setSpeakReplies] = useState(true);
  const voices = useMemo(
    () =>
      models?.text_to_speech.find((model) => model.id === ttsId)?.voices ?? [],
    [models, ttsId],
  );

  useEffect(() => {
    if (!models) return;
    if (!sttId || !models.speech_to_text.some((model) => model.id === sttId))
      setSttId(pickModel(models.speech_to_text, defaultStt)?.id ?? null);
    if (!ttsId || !models.text_to_speech.some((model) => model.id === ttsId))
      setTtsId(pickModel(models.text_to_speech, defaultTts)?.id ?? null);
  }, [models, sttId, ttsId, defaultStt, defaultTts]);

  useEffect(() => {
    if (voice && voices.includes(voice)) return;
    setVoice(
      voices.length === 0
        ? null
        : defaultVoice && voices.includes(defaultVoice)
          ? defaultVoice
          : voices[0],
    );
  }, [voices, voice, defaultVoice]);

  const [loadModels] = useLoadVoiceChatModelsVoiceChatServablesPostMutation();
  const [loadRequested, setLoadRequested] = useState(false);
  const [pollingInterval, setPollingInterval] = useState(2000);

  useEffect(() => {
    if (!enabled || !sttId || !ttsId) return;
    let active = true;
    setLoadRequested(false);
    loadModels({
      voiceChatServablesRequest: {
        stt_model_id: sttId,
        tts_model_id: ttsId,
        device,
      },
    })
      .unwrap()
      .then(() => active && setLoadRequested(true))
      .catch((failure: unknown) => {
        if (active) handleApiError(failure, "Failed to load voice models");
      });
    return () => {
      active = false;
    };
  }, [enabled, sttId, ttsId, device, loadModels]);

  const { data: status } =
    useGetVoiceChatModelsStatusVoiceChatServablesGetQuery(
      { sttModelId: sttId ?? "", ttsModelId: ttsId ?? "", device },
      {
        skip: !enabled || !sttId || !ttsId || !loadRequested,
        pollingInterval,
      },
    );
  const sttState: ChatServableState = !sttId
    ? "NOT_LOADED"
    : loadRequested
      ? servableState(status?.speech_to_text, sttId, device)
      : "LOADING";
  const ttsState: ChatServableState = !ttsId
    ? "NOT_LOADED"
    : loadRequested
      ? servableState(status?.text_to_speech, ttsId, device)
      : "LOADING";
  const ready = sttState === "AVAILABLE" && ttsState === "AVAILABLE";
  const error =
    status?.speech_to_text.error ?? status?.text_to_speech.error ?? null;

  useEffect(() => {
    setPollingInterval(ready ? 0 : 2000);
  }, [ready]);

  // Latest selection for callbacks that outlive a render, such as queued speech.
  const selection = useRef({ sttId, ttsId, voice, device });
  useEffect(() => {
    selection.current = { sttId, ttsId, voice, device };
  }, [sttId, ttsId, voice, device]);

  async function transcribe(file: File, signal: AbortSignal): Promise<string> {
    const { sttId: modelId, device: sttDevice } = selection.current;
    if (!modelId) throw new Error("No speech-to-text model selected.");
    const body = new FormData();
    body.append("file", file);
    body.append("model_id", modelId);
    body.append("device", sttDevice);
    body.append("language", "en");
    const response = await fetch(`${API_BASE_URL}/voice-chat/transcriptions`, {
      method: "POST",
      body,
      cache: "no-store",
      signal,
    });
    if (!response.ok)
      throw new Error(await readError(response, "Transcription failed"));
    const payload = (await response.json()) as { text: string };
    return payload.text;
  }

  async function synthesize(text: string, signal: AbortSignal): Promise<Blob> {
    const {
      ttsId: modelId,
      voice: ttsVoice,
      device: ttsDevice,
    } = selection.current;
    if (!modelId) throw new Error("No text-to-speech model selected.");
    const response = await fetch(`${API_BASE_URL}/voice-chat/speech`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model_id: modelId,
        device: ttsDevice,
        input: text,
        voice: ttsVoice,
      }),
      cache: "no-store",
      signal,
    });
    if (!response.ok)
      throw new Error(await readError(response, "Speech synthesis failed"));
    return response.blob();
  }

  return {
    modelsLoading,
    refetchModels,
    sttModels,
    ttsModels,
    sttId,
    setSttId,
    ttsId,
    setTtsId,
    voices,
    voice,
    setVoice,
    device,
    setDevice,
    speakReplies,
    setSpeakReplies,
    sttState,
    ttsState,
    ready,
    error,
    transcribe,
    synthesize,
  };
}

export type VoiceChat = ReturnType<typeof useVoiceChat>;
