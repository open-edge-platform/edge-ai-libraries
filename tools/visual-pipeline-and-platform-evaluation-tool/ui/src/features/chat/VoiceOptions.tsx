// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import type { VoiceChatModelResponse } from "@/api/api.generated";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { StateBadge } from "./RagDocuments";
import type { VoiceChat, VoiceDevice } from "./useVoiceChat";

const DEVICES: VoiceDevice[] = ["CPU", "GPU", "NPU"];

function modelLabel(model: VoiceChatModelResponse): string {
  return `${model.name}${model.precision ? ` (${model.precision})` : ""}`;
}

/** Speech-to-text and text-to-speech settings shown inside the Model Configuration panel. */
export function VoiceOptions({
  voice,
  disabled,
}: {
  voice: VoiceChat;
  disabled: boolean;
}) {
  return (
    <div className="space-y-4 border-t pt-4">
      <h3 className="text-sm font-semibold">Voice</h3>
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label htmlFor="voice-stt">Speech-to-text model</Label>
          <StateBadge state={voice.sttState} />
        </div>
        <Select
          value={voice.sttId ?? undefined}
          disabled={disabled || voice.sttModels.length === 0}
          onValueChange={voice.setSttId}
        >
          <SelectTrigger id="voice-stt" className="h-10 w-full bg-background">
            <SelectValue placeholder="No speech-to-text models found" />
          </SelectTrigger>
          <SelectContent>
            {voice.sttModels.map((model) => (
              <SelectItem key={model.id} value={model.id}>
                {modelLabel(model)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label htmlFor="voice-tts">Text-to-speech model</Label>
          <StateBadge state={voice.ttsState} />
        </div>
        <Select
          value={voice.ttsId ?? undefined}
          disabled={disabled || voice.ttsModels.length === 0}
          onValueChange={voice.setTtsId}
        >
          <SelectTrigger id="voice-tts" className="h-10 w-full bg-background">
            <SelectValue placeholder="No text-to-speech models found" />
          </SelectTrigger>
          <SelectContent>
            {voice.ttsModels.map((model) => (
              <SelectItem key={model.id} value={model.id}>
                {modelLabel(model)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {voice.voices.length > 0 && (
        <div className="space-y-2">
          <Label htmlFor="voice-voice">Voice</Label>
          <Select
            value={voice.voice ?? undefined}
            disabled={disabled}
            onValueChange={voice.setVoice}
          >
            <SelectTrigger
              id="voice-voice"
              className="h-10 w-full bg-background"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {voice.voices.map((item) => (
                <SelectItem key={item} value={item}>
                  {item}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}
      <div className="space-y-2">
        <Label htmlFor="voice-device">Voice device</Label>
        <Select
          value={voice.device}
          disabled={disabled}
          onValueChange={(value) => voice.setDevice(value as VoiceDevice)}
        >
          <SelectTrigger
            id="voice-device"
            className="h-10 w-full bg-background"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {DEVICES.map((item) => (
              <SelectItem key={item} value={item}>
                {item}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {voice.error && (
          <p role="alert" className="text-destructive break-words text-sm">
            {voice.error}
          </p>
        )}
      </div>
      <div className="flex items-center justify-between gap-4">
        <div>
          <Label htmlFor="voice-speak">Speak replies</Label>
          <p className="text-xs text-muted-foreground">
            Read each reply aloud, sentence by sentence, as it is generated.
          </p>
        </div>
        <Switch
          id="voice-speak"
          checked={voice.speakReplies}
          onCheckedChange={voice.setSpeakReplies}
        />
      </div>
    </div>
  );
}
