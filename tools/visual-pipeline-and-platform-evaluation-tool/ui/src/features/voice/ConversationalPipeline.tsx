// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { useParams } from "react-router";
import { useListAudioPipelinesVoicePipelinesGetQuery } from "@/api/api.generated";
import { ChatbotPipeline } from "@/features/chat/ChatbotPipeline";
import { VoiceConversion } from "./VoiceConversion";

/** Route component for Conversational AI pipelines: Chatbot or speech conversion. */
export function ConversationalPipeline() {
  const { pipelineId, variantId } = useParams();
  const { data: pipelines = [] } =
    useListAudioPipelinesVoicePipelinesGetQuery();
  const pipeline = pipelines.find((item) => item.id === pipelineId);
  const variant = pipeline?.variants.find((item) => item.id === variantId);
  if (
    (pipeline?.operation === "chatbot" ||
      pipeline?.operation === "rag" ||
      pipeline?.operation === "audio_chatbot") &&
    variant
  )
    return <ChatbotPipeline pipeline={pipeline} variant={variant} />;
  return <VoiceConversion />;
}
