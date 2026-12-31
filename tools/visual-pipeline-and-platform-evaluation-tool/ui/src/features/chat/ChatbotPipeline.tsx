// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import {
  Bot,
  ChevronDown,
  ChevronUp,
  Download,
  Eraser,
  LoaderCircle,
  Mic,
  RefreshCw,
  Repeat,
  SendHorizontal,
  Square,
  User,
  VolumeX,
} from "lucide-react";
import {
  type AudioPipelineResponse,
  type AudioPipelineVariantResponse,
  type ChatMessage,
  type ChatModelResponse,
  type ChatServableState,
  useGetModelStatusChatServableGetQuery,
  useListModelsChatModelsGetQuery,
  useLoadModelChatServablePostMutation,
} from "@/api/api.generated";
import { BackButton } from "@/components/shared/BackButton";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { MetricsDashboard } from "@/features/metrics/MetricsDashboard";
import { PipelineModelsRequiredDialog } from "@/features/models/PipelineModelsRequiredDialog";
import { useRequiredModelsStatus } from "@/features/models/useRequiredModelsStatus";
import { PipelineVariantSelect } from "@/features/pipelines/PipelineVariantSelect";
import { captureWav } from "@/features/voice/recording";
import { handleApiError } from "@/lib/apiUtils";
import { toast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { ChatMetrics, type ChatResponseMetrics } from "./ChatMetrics";
import {
  streamChatCompletion,
  type RagSource,
  type RagTimings,
} from "./chatStream";
import { Markdown } from "./Markdown";
import {
  RagDocumentsPanel,
  RagRetrievalOptions,
  RagSources,
} from "./RagDocuments";
import { useRagRetrieval } from "./useRagRetrieval";
import { SpeechQueue, takeSentences } from "./speech";
import { useVoiceChat } from "./useVoiceChat";
import { VoiceOptions } from "./VoiceOptions";

const MAX_TOKENS_LIMIT = 8192;
const STRESS_KEPT_ENTRIES = 20;
const STRESS_MAX_ERRORS = 5;

const PREPARED_PROMPTS: Array<{ title: string; prompt: string }> = [
  {
    title: "Explain edge AI",
    prompt:
      "Explain in three short paragraphs what edge AI is and why running inference on local hardware matters for latency, privacy and cost.",
  },
  {
    title: "Retail assistant",
    prompt:
      "You are a store assistant. A customer asks: 'I need a gift for a 10-year-old who likes science, budget around $30.' Suggest three ideas with one sentence each.",
  },
  {
    title: "Chuck Norris joke",
    prompt:
      "Tell me a short, family-friendly Chuck Norris joke about computers or artificial intelligence.",
  },
  {
    title: "Write Python code",
    prompt:
      "Write a short Python function that reads a CSV file of sensor readings (timestamp, temperature) and returns the readings whose temperature deviates more than 3 standard deviations from the mean. Include a docstring.",
  },
  {
    title: "Reasoning puzzle",
    prompt:
      "A factory line produces 120 parts per hour. 5% are defective and an inspector catches 80% of the defective parts. How many defective parts per 8-hour shift reach customers? Show your reasoning step by step.",
  },
  {
    title: "Translate",
    prompt:
      "Translate into German, French and Polish: 'The device is running the model on the GPU and responds with low latency.'",
  },
];
const THINK_PATTERN = /<think>([\s\S]*?)(?:<\/think>|$)/g;

const RAG_PROMPTS: Array<{ title: string; prompt: string }> = [
  {
    title: "Smoky Firewall Burger",
    prompt: "Give me description, price and calories of Smoky Firewall Burger",
  },
  {
    title: "Opening hours",
    prompt: "What are opening hours of the restaurants?",
  },
  {
    title: "Kids' Meals",
    prompt: "Give me the list all Kilobyte Kids' Meals",
  },
];

const VOICE_PROMPTS: Array<{ title: string; prompt: string }> = [
  {
    title: "Introduce yourself",
    prompt: "Introduce yourself in two sentences.",
  },
  {
    title: "Edge AI",
    prompt: "In two sentences, what is edge AI?",
  },
  {
    title: "Fun fact",
    prompt: "Tell me a fun fact about space.",
  },
  {
    title: "Rainy weekend",
    prompt: "Suggest a fun activity for a rainy weekend.",
  },
];

type ConversationEntry = {
  id: number;
  role: "user" | "assistant";
  content: string;
  error?: string;
  sources?: RagSource[];
};

const STATE_BADGE: Record<
  ChatServableState,
  {
    label: string;
    variant: "success" | "outline" | "destructive" | "secondary";
  }
> = {
  AVAILABLE: { label: "Ready", variant: "success" },
  LOADING: { label: "Loading", variant: "secondary" },
  NOT_LOADED: { label: "Not loaded", variant: "outline" },
  FAILED: { label: "Failed", variant: "destructive" },
  UNAVAILABLE: { label: "OVMS unavailable", variant: "destructive" },
};

const SOURCE_LABEL: Record<ChatModelResponse["source"], string> = {
  "model-download": "OVMS export",
  huggingface: "Hugging Face",
  other: "Local",
};

function stripThinking(content: string): string {
  return content.replace(THINK_PATTERN, "").trim();
}

function pickDefaultModel(
  models: ChatModelResponse[],
  preferred: string | null | undefined,
): ChatModelResponse | undefined {
  if (!preferred) return models[0];
  const shortName = preferred.split("/").pop()?.toLowerCase() ?? "";
  return (
    models.find((model) => model.name === preferred) ??
    models.find((model) => model.name.toLowerCase().includes(shortName)) ??
    models[0]
  );
}

function AssistantContent({ content }: { content: string }) {
  const parts: Array<{ thinking: boolean; text: string }> = [];
  let last = 0;
  for (const match of content.matchAll(THINK_PATTERN)) {
    if (match.index > last)
      parts.push({ thinking: false, text: content.slice(last, match.index) });
    parts.push({ thinking: true, text: match[1] });
    last = match.index + match[0].length;
  }
  if (last < content.length)
    parts.push({ thinking: false, text: content.slice(last) });
  return (
    <>
      {parts.map((part, index) =>
        part.thinking ? (
          part.text.trim() && (
            <details
              key={index}
              className="mb-2 border-l-2 border-border pl-3 text-xs text-muted-foreground"
            >
              <summary className="cursor-pointer select-none">Thinking</summary>
              <p className="mt-1 whitespace-pre-wrap">{part.text.trim()}</p>
            </details>
          )
        ) : (
          <Markdown key={index} text={part.text} />
        ),
      )}
    </>
  );
}

function NumberSetting({
  id,
  label,
  value,
  min,
  max,
  step,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  disabled: boolean;
  onChange: (value: number) => void;
}) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <Label htmlFor={id}>{label}</Label>
        <span className="text-sm tabular-nums text-muted-foreground">
          {value.toFixed(2)}
        </span>
      </div>
      <Slider
        id={id}
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={[value]}
        disabled={disabled}
        onValueChange={([next]) => onChange(next)}
      />
    </div>
  );
}

export function ChatbotPipeline({
  pipeline,
  variant,
}: {
  pipeline: AudioPipelineResponse;
  variant: AudioPipelineVariantResponse;
}) {
  const navigate = useNavigate();
  const defaults = pipeline.defaults;
  const device = variant.device;
  const isRag = pipeline.operation === "rag";
  const isVoice = pipeline.operation === "audio_chatbot";
  const rag = useRagRetrieval({
    enabled: isRag,
    defaultEmbedding: defaults.embedding_model,
    defaultReranker: defaults.reranker_model,
  });
  const voice = useVoiceChat({
    enabled: isVoice,
    defaultStt: defaults.stt_model,
    defaultTts: defaults.tts_model,
    defaultVoice: defaults.tts_voice,
    // Whisper Large v3 Turbo needs about 3 s per question on CPU but 0.3 s on GPU.
    defaultDevice: device === "CPU" ? "CPU" : "GPU",
  });
  // The RAG examples are about the bundled menu, so they need it indexed.
  const prompts = isRag
    ? rag.exampleLoaded
      ? RAG_PROMPTS
      : []
    : isVoice
      ? VOICE_PROMPTS
      : PREPARED_PROMPTS;
  const ragReady = !isRag || (rag.ready && rag.indexedDocuments.length > 0);
  const voiceReady = !isVoice || voice.ready;
  const auxReady = ragReady && voiceReady;
  const {
    data: models = [],
    isLoading: modelsLoading,
    isFetching: modelsFetching,
    isError: modelsFailed,
    refetch: refetchModels,
  } = useListModelsChatModelsGetQuery(undefined, {
    refetchOnMountOrArgChange: true,
  });
  const [modelId, setModelId] = useState<string | null>(null);
  const selectedModel = models.find((model) => model.id === modelId);
  const [systemPrompt, setSystemPrompt] = useState(
    defaults.system_prompt ?? "",
  );
  const [temperature, setTemperature] = useState(defaults.temperature ?? 0.7);
  const [topP, setTopP] = useState(defaults.top_p ?? 0.9);
  const [maxTokens, setMaxTokens] = useState(defaults.max_tokens ?? 512);
  const [enableThinking, setEnableThinking] = useState(false);
  const [conversation, setConversation] = useState<ConversationEntry[]>([]);
  const [prompt, setPrompt] = useState("");
  const [requestActive, setGenerating] = useState(false);
  const [stressing, setStressing] = useState(false);
  const [showOptions, setShowOptions] = useState(false);
  const [stressStats, setStressStats] = useState({ requests: 0, errors: 0 });
  const stressActive = useRef(false);
  // Settings and model stay locked for the whole stress run, not just each request.
  const generating = requestActive || stressing;
  const [metrics, setMetrics] = useState<ChatResponseMetrics | null>(null);
  const controller = useRef<AbortController | null>(null);
  const nextId = useRef(0);
  const scrollArea = useRef<HTMLDivElement | null>(null);
  const recordController = useRef<AbortController | null>(null);
  const speechQueue = useRef<SpeechQueue | null>(null);
  const [finishRecording, setFinishRecording] = useState<(() => void) | null>(
    null,
  );
  const [transcribing, setTranscribing] = useState(false);
  const [speaking, setSpeaking] = useState(false);

  const {
    modelStatuses,
    missingModels,
    isDialogOpen,
    setIsDialogOpen,
    refresh: refreshRequiredModels,
  } = useRequiredModelsStatus(pipeline.required_models, {
    autoOpenDialog: false,
    errorMessage: "Failed to check models used in Chatbot pipeline",
  });

  const [loadModel] = useLoadModelChatServablePostMutation();
  const [loadRequested, setLoadRequested] = useState(false);
  const [pollingInterval, setPollingInterval] = useState(2000);
  const { data: servable } = useGetModelStatusChatServableGetQuery(
    { modelId: modelId ?? "", device },
    { skip: !modelId || !loadRequested, pollingInterval },
  );
  const servableReady =
    servable?.state === "AVAILABLE" &&
    servable.model_id === modelId &&
    servable.device === device;

  useEffect(() => {
    setPollingInterval(servableReady ? 5000 : 2000);
  }, [servableReady]);

  useEffect(() => {
    if (models.length === 0) return;
    if (modelId && models.some((model) => model.id === modelId)) return;
    setModelId(pickDefaultModel(models, defaults.model)?.id ?? null);
  }, [models, modelId, defaults.model]);

  useEffect(() => {
    if (!modelId) return;
    let active = true;
    setLoadRequested(false);
    loadModel({ chatServableRequest: { model_id: modelId, device } })
      .unwrap()
      .then(() => active && setLoadRequested(true))
      .catch((failure: unknown) => {
        if (active) handleApiError(failure, "Failed to load chat model");
      });
    return () => {
      active = false;
    };
  }, [modelId, device, loadModel]);

  useEffect(
    () => () => {
      stressActive.current = false;
      controller.current?.abort();
      recordController.current?.abort();
      speechQueue.current?.stop();
    },
    [],
  );

  useEffect(() => {
    const element = scrollArea.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [conversation]);

  const servableState: ChatServableState = !modelId
    ? "NOT_LOADED"
    : !loadRequested ||
        !servable ||
        servable.model_id !== modelId ||
        servable.device !== device
      ? "LOADING"
      : servable.state;
  const badge = STATE_BADGE[servableState];
  const canSend =
    servableReady &&
    auxReady &&
    !generating &&
    prompt.trim().length > 0 &&
    !!modelId;
  const recording = finishRecording !== null;
  const canTalk =
    servableReady && auxReady && !generating && !transcribing && !!modelId;

  const defaultModelMissing = missingModels.length > 0;
  const modelOptions = useMemo(
    () =>
      models.map((model) => ({
        id: model.id,
        label: `${model.name}${model.precision ? ` (${model.precision})` : ""}`,
        source: SOURCE_LABEL[model.source],
      })),
    [models],
  );

  function updateConversation(id: number, update: Partial<ConversationEntry>) {
    setConversation((entries) =>
      entries.map((entry) =>
        entry.id === id ? { ...entry, ...update } : entry,
      ),
    );
  }

  async function send(
    message: string = prompt,
    standalone = false,
    transcriptionMs: number | null = null,
  ): Promise<boolean> {
    const text = message.trim();
    if (
      !text ||
      !modelId ||
      !servableReady ||
      !auxReady ||
      controller.current ||
      (!standalone && stressActive.current)
    )
      return false;
    const history: ChatMessage[] = standalone
      ? []
      : conversation
          .slice(-198)
          .filter((entry) => !entry.error && entry.content)
          .map((entry) => ({
            role: entry.role,
            content:
              entry.role === "assistant"
                ? stripThinking(entry.content)
                : entry.content,
          }));
    const messages: ChatMessage[] = [
      ...(systemPrompt.trim()
        ? [{ role: "system" as const, content: systemPrompt.trim() }]
        : []),
      ...history,
      { role: "user", content: text },
    ];
    const userId = nextId.current++;
    const assistantId = nextId.current++;
    setConversation((entries) => [
      ...(standalone ? entries.slice(-STRESS_KEPT_ENTRIES) : entries),
      { id: userId, role: "user", content: text },
      { id: assistantId, role: "assistant", content: "" },
    ]);
    if (!standalone) setPrompt("");
    setGenerating(true);

    const abort = new AbortController();
    controller.current = abort;
    const startedAt = performance.now();
    let firstTokenAt: number | null = null;
    let content = "";
    let chunks = 0;
    let usageTokens: number | null = null;
    let timings: RagTimings | null = null;
    let succeeded = true;
    let firstAudioAt: number | null = null;
    let metricsPublished = false;
    let spoken = 0;
    speechQueue.current?.stop();
    // Stress runs are not spoken: the next request would cut the reply off.
    const speech =
      isVoice && voice.speakReplies && !standalone
        ? new SpeechQueue(
            voice.synthesize,
            () => {
              const at = performance.now();
              firstAudioAt = at;
              if (metricsPublished)
                setMetrics((current) =>
                  current
                    ? { ...current, firstAudioMs: at - startedAt }
                    : current,
                );
            },
            (description) =>
              toast.error("Speech playback failed", { description }),
          )
        : null;
    speechQueue.current = speech;
    setSpeaking(speech !== null);
    const speakNew = (final: boolean) => {
      if (!speech) return;
      const visible = content.replace(THINK_PATTERN, "");
      const { sentences, consumed } = takeSentences(
        visible.slice(spoken),
        final,
      );
      spoken += consumed;
      sentences.forEach((sentence) => speech.enqueue(sentence));
    };
    try {
      const request = {
        model_id: modelId,
        device,
        messages,
        temperature,
        top_p: topP,
        max_tokens: maxTokens,
        enable_thinking: enableThinking,
      };
      await streamChatCompletion(
        isRag && rag.embeddingId
          ? {
              ...request,
              embedding_model_id: rag.embeddingId,
              reranker_model_id: rag.reranker,
              retrieval_device: rag.device,
              top_k: rag.topK,
              top_n: rag.topN,
            }
          : request,
        abort.signal,
        {
          onToken: (token) => {
            firstTokenAt ??= performance.now();
            chunks += 1;
            content += token;
            updateConversation(assistantId, { content });
            speakNew(false);
          },
          onUsage: (tokens) => {
            usageTokens = tokens;
          },
          onSources: (sources, retrievalTimings) => {
            timings = retrievalTimings;
            updateConversation(assistantId, { sources });
          },
        },
        isRag ? "/rag/completions" : "/chat/completions",
      );
      speakNew(true);
    } catch (failure) {
      succeeded = false;
      if (!abort.signal.aborted) {
        const message =
          failure instanceof Error ? failure.message : "Generation failed.";
        updateConversation(assistantId, { error: message });
      }
    } finally {
      const finishedAt = performance.now();
      const outputTokens: number | null = usageTokens ?? (chunks || null);
      // Assigned in the stream callback, which TypeScript's narrowing cannot see.
      const retrievalTimings = timings as RagTimings | null;
      const firstAudio = firstAudioAt as number | null;
      setMetrics({
        transcriptionMs,
        firstAudioMs: firstAudio !== null ? firstAudio - startedAt : null,
        retrievalMs:
          retrievalTimings?.embedding_ms !== undefined
            ? retrievalTimings.embedding_ms + (retrievalTimings.search_ms ?? 0)
            : null,
        rerankMs: retrievalTimings?.rerank_ms ?? null,
        ttftMs: firstTokenAt !== null ? firstTokenAt - startedAt : null,
        totalMs: finishedAt - startedAt,
        outputTokens,
        tokensPerSecond:
          firstTokenAt !== null &&
          outputTokens !== null &&
          outputTokens > 1 &&
          finishedAt > firstTokenAt
            ? ((outputTokens - 1) * 1000) / (finishedAt - firstTokenAt)
            : null,
      });
      metricsPublished = true;
      if (speech) {
        if (!succeeded) speech.stop();
        void speech.finished().then(() => {
          if (speechQueue.current !== speech) return;
          speechQueue.current = null;
          setSpeaking(false);
        });
      }
      if (controller.current === abort) controller.current = null;
      setGenerating(false);
    }
    return succeeded;
  }

  async function talk() {
    const abort = new AbortController();
    recordController.current = abort;
    stopSpeaking();
    try {
      const file = await captureWav(abort.signal, (finish) =>
        setFinishRecording(() => finish),
      );
      setFinishRecording(null);
      setTranscribing(true);
      const startedAt = performance.now();
      const text = await voice.transcribe(file, abort.signal);
      const transcriptionMs = performance.now() - startedAt;
      setTranscribing(false);
      if (!text.trim()) {
        toast.warning("No speech recognized");
        return;
      }
      await send(text, false, transcriptionMs);
    } catch (failure) {
      if (!abort.signal.aborted)
        toast.error("Voice input failed", {
          description:
            failure instanceof Error ? failure.message : "Recording failed.",
        });
    } finally {
      setFinishRecording(null);
      setTranscribing(false);
      if (recordController.current === abort) recordController.current = null;
    }
  }

  function stopSpeaking() {
    speechQueue.current?.stop();
    speechQueue.current = null;
    setSpeaking(false);
  }

  async function runStress() {
    stressActive.current = true;
    setStressing(true);
    setStressStats({ requests: 0, errors: 0 });
    let consecutiveErrors = 0;
    for (
      let index = 0;
      stressActive.current && consecutiveErrors < STRESS_MAX_ERRORS;
      index += 1
    ) {
      const item = prompts[index % prompts.length];
      const ok = await send(item.prompt, true);
      if (!stressActive.current) break;
      consecutiveErrors = ok ? 0 : consecutiveErrors + 1;
      setStressStats((stats) => ({
        requests: stats.requests + 1,
        errors: stats.errors + (ok ? 0 : 1),
      }));
      if (!ok) await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    stressActive.current = false;
    setStressing(false);
  }

  function stop() {
    stressActive.current = false;
    controller.current?.abort();
    recordController.current?.abort();
    stopSpeaking();
  }

  function clearConversation() {
    stop();
    setConversation([]);
    setMetrics(null);
  }

  return (
    <div className="min-h-full w-full min-w-0 self-start bg-muted text-foreground [color-scheme:light] dark:[color-scheme:dark]">
      <header className="flex h-[3.75rem] shrink-0 items-center gap-2 border-b">
        <div className="flex flex-wrap items-center gap-2 px-2">
          <BackButton to="/pipelines?tab=audio" aria-label="Back" />
          <h1 className="font-medium">{pipeline.name}</h1>
          <PipelineVariantSelect
            pipelineId={pipeline.id}
            currentVariant={variant.id}
            variants={pipeline.variants}
            routeBase={`/pipelines/audio/${pipeline.id}`}
            disabled={generating}
          />
          <Badge variant={badge.variant}>
            {servableState === "LOADING" && (
              <LoaderCircle className="animate-spin" />
            )}
            {badge.label}
          </Badge>
        </div>
        <div className="ml-auto flex items-center gap-3 px-4">
          {(stressing || stressStats.requests > 0) && (
            <span className="text-sm tabular-nums text-muted-foreground">
              {stressStats.requests} requests
              {stressStats.errors > 0 && `, ${stressStats.errors} failed`}
            </span>
          )}
          {stressing ? (
            <Button variant="destructive" onClick={stop}>
              <Square />
              Stop stress test
            </Button>
          ) : (
            <Button
              disabled={
                !servableReady ||
                !auxReady ||
                generating ||
                prompts.length === 0
              }
              title="Send the prepared prompts back to back until stopped"
              onClick={() => void runStress()}
            >
              <Repeat />
              Run continuously
            </Button>
          )}
        </div>
      </header>
      <div className="mx-auto w-full max-w-[1600px] px-4 py-4 sm:px-8">
        <div className="grid min-w-0 gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(28rem,36rem)]">
          <div className="min-w-0 space-y-4">
            <section
              aria-label="Chat"
              className="flex h-[65vh] min-h-[24rem] min-w-0 flex-col bg-background shadow-md"
            >
              <div className="flex items-center justify-between border-b px-4 py-3">
                <h2 className="text-base font-semibold">Conversation</h2>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={conversation.length === 0}
                  onClick={clearConversation}
                >
                  <Eraser />
                  Clear
                </Button>
              </div>
              <div
                ref={scrollArea}
                className="flex-1 space-y-4 overflow-y-auto px-4 py-4"
                aria-live="polite"
              >
                {conversation.length === 0 ? (
                  <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-sm text-muted-foreground">
                    <Bot className="size-10 text-brand-accent" />
                    <p>
                      {servableReady && !ragReady
                        ? rag.ready
                          ? "Upload a PDF or load example below to start asking questions about it."
                          : "Loading the retrieval models..."
                        : servableReady && !voiceReady
                          ? voice.sttModels.length === 0 ||
                            voice.ttsModels.length === 0
                            ? "No speech-to-text or text-to-speech model available. Install the default models first."
                            : "Loading the voice models..."
                          : servableReady
                            ? isRag
                              ? "Ask a question about your documents."
                              : isVoice
                                ? "Press Talk and ask anything, or type a message."
                                : "Ask anything to start the conversation."
                            : models.length === 0 && !modelsLoading
                              ? "No chat model available. Install one first."
                              : `Loading ${selectedModel?.name ?? "model"} on ${device}...`}
                    </p>
                    {prompts.length > 0 && (
                      <p className="mt-11 w-full max-w-3xl text-left">
                        Ready-to-use prompts
                      </p>
                    )}
                    <div className="grid w-full max-w-3xl gap-2 sm:grid-cols-2 lg:grid-cols-3">
                      {prompts.map((item) => (
                        <button
                          key={item.title}
                          type="button"
                          disabled={!servableReady || !auxReady || generating}
                          onClick={() => void send(item.prompt)}
                          className="border border-border bg-muted p-3 text-left text-foreground transition-colors hover:border-brand-accent disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          <span className="block text-sm font-medium">
                            {item.title}
                          </span>
                          <span className="mt-1 line-clamp-3 text-xs text-muted-foreground">
                            {item.prompt}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  conversation.map((entry) => (
                    <div
                      key={entry.id}
                      className={cn(
                        "flex gap-3",
                        entry.role === "user" && "flex-row-reverse",
                      )}
                    >
                      <span
                        className={cn(
                          "flex size-8 shrink-0 items-center justify-center rounded-full",
                          entry.role === "user"
                            ? "bg-brand-accent text-white"
                            : "bg-muted text-brand-accent",
                        )}
                      >
                        {entry.role === "user" ? (
                          <User className="size-4" />
                        ) : (
                          <Bot className="size-4" />
                        )}
                      </span>
                      <div
                        className={cn(
                          "max-w-[80%] rounded-lg px-4 py-2 text-sm",
                          entry.role === "user"
                            ? "bg-brand-accent/10"
                            : "bg-muted",
                        )}
                      >
                        {entry.role === "user" ? (
                          <p className="whitespace-pre-wrap break-words">
                            {entry.content}
                          </p>
                        ) : entry.content ? (
                          <AssistantContent content={entry.content} />
                        ) : (
                          !entry.error && (
                            <LoaderCircle className="size-4 animate-spin text-muted-foreground" />
                          )
                        )}
                        {entry.error && (
                          <p role="alert" className="text-destructive text-sm">
                            {entry.error}
                          </p>
                        )}
                        {entry.sources && (
                          <RagSources
                            sources={entry.sources}
                            answer={stripThinking(entry.content)}
                          />
                        )}
                      </div>
                    </div>
                  ))
                )}
              </div>
              {conversation.length > 0 && prompts.length > 0 && (
                <div className="flex gap-2 overflow-x-auto px-3 pb-2">
                  {prompts.map((item) => (
                    <Button
                      key={item.title}
                      type="button"
                      variant="outline"
                      size="sm"
                      title={item.prompt}
                      disabled={generating}
                      onClick={() => setPrompt(item.prompt)}
                      className="shrink-0"
                    >
                      {item.title}
                    </Button>
                  ))}
                </div>
              )}
              <form
                className="flex items-end gap-2 border-t p-3"
                onSubmit={(event) => {
                  event.preventDefault();
                  void send();
                }}
              >
                <Textarea
                  aria-label="Message"
                  placeholder={
                    servableReady
                      ? "Type a message. Enter to send, Shift+Enter for a new line."
                      : "Waiting for the model..."
                  }
                  value={prompt}
                  onChange={(event) => setPrompt(event.target.value)}
                  onKeyDown={(event) => {
                    if (
                      event.key === "Enter" &&
                      !event.shiftKey &&
                      !event.nativeEvent.isComposing
                    ) {
                      event.preventDefault();
                      void send();
                    }
                  }}
                  maxLength={32000}
                  className="max-h-40 min-h-9 flex-1 resize-none bg-background py-[7px] text-sm leading-5"
                />
                {isVoice && speaking && !generating && (
                  <Button
                    type="button"
                    variant="outline"
                    className="shrink-0"
                    onClick={stopSpeaking}
                  >
                    <VolumeX />
                    Mute
                  </Button>
                )}
                {isVoice &&
                  (recording ? (
                    <Button
                      type="button"
                      variant="destructive"
                      className="shrink-0"
                      title="Stop recording and send the question"
                      onClick={() => finishRecording?.()}
                    >
                      <Square />
                      Done
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      variant="outline"
                      className="shrink-0"
                      disabled={!canTalk}
                      title="Record a spoken question"
                      onClick={() => void talk()}
                    >
                      {transcribing ? (
                        <LoaderCircle className="animate-spin" />
                      ) : (
                        <Mic />
                      )}
                      {transcribing ? "Transcribing..." : "Talk"}
                    </Button>
                  ))}
                {generating ? (
                  <Button
                    type="button"
                    variant="destructive"
                    className="shrink-0"
                    onClick={stop}
                  >
                    <Square />
                    Stop
                  </Button>
                ) : (
                  <Button
                    type="submit"
                    className="shrink-0"
                    disabled={!canSend}
                  >
                    <SendHorizontal />
                    Send
                  </Button>
                )}
              </form>
            </section>
            {isRag && <RagDocumentsPanel rag={rag} disabled={generating} />}
            <section
              aria-label="Model configuration"
              className="space-y-4 bg-background p-4 shadow-md sm:p-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <h2 className="text-base font-semibold">
                    Model Configuration
                  </h2>
                  {!showOptions && (
                    <p className="truncate text-sm text-muted-foreground">
                      {selectedModel
                        ? `${selectedModel.name}${selectedModel.precision ? ` (${selectedModel.precision})` : ""}`
                        : "No model selected"}
                      {` · ${device} · temperature ${temperature.toFixed(2)} · max ${maxTokens} tokens`}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  {!showOptions && defaultModelMissing && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setIsDialogOpen(true)}
                    >
                      <Download />
                      Install default model
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-expanded={showOptions}
                    aria-controls="chat-model-options"
                    onClick={() => setShowOptions((value) => !value)}
                  >
                    {showOptions ? <ChevronUp /> : <ChevronDown />}
                    {showOptions ? "Hide options" : "Show options"}
                  </Button>
                </div>
              </div>
              {showOptions && (
                <div id="chat-model-options" className="space-y-4">
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <Label htmlFor="chat-model">Model</Label>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={modelsFetching}
                        onClick={() => {
                          void refetchModels();
                          void refreshRequiredModels();
                          if (isRag) void rag.refetchModels();
                          if (isVoice) void voice.refetchModels();
                        }}
                      >
                        <RefreshCw
                          className={cn(modelsFetching && "animate-spin")}
                        />
                        Refresh
                      </Button>
                    </div>
                    <Select
                      value={modelId ?? undefined}
                      disabled={generating || models.length === 0}
                      onValueChange={setModelId}
                    >
                      <SelectTrigger
                        id="chat-model"
                        className="h-10 w-full bg-background"
                      >
                        <SelectValue
                          placeholder={
                            modelsLoading
                              ? "Loading models..."
                              : "No models found"
                          }
                        />
                      </SelectTrigger>
                      <SelectContent>
                        {modelOptions.map((option) => (
                          <SelectItem key={option.id} value={option.id}>
                            {option.label}
                            <span className="ml-2 text-xs text-muted-foreground">
                              {option.source}
                            </span>
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    {modelsFailed && (
                      <p role="alert" className="text-destructive text-sm">
                        Unable to list chat models.
                      </p>
                    )}
                    <p className="text-xs text-muted-foreground">
                      OpenVINO LLMs downloaded by the Model Download service are
                      listed here. Download more on the{" "}
                      <Link
                        to="/models"
                        className="font-medium text-foreground underline underline-offset-4"
                      >
                        Models page
                      </Link>
                      .
                    </p>
                    {defaultModelMissing && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setIsDialogOpen(true)}
                      >
                        <Download />
                        Install default model
                      </Button>
                    )}
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="chat-device">Device</Label>
                    <Select
                      value={variant.id}
                      disabled={generating}
                      onValueChange={(variantId) =>
                        navigate(`/pipelines/audio/${pipeline.id}/${variantId}`)
                      }
                    >
                      <SelectTrigger
                        id="chat-device"
                        className="h-10 w-full bg-background"
                      >
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {pipeline.variants.map((item) => (
                          <SelectItem key={item.id} value={item.id}>
                            {item.name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    {(servableState === "FAILED" ||
                      servableState === "UNAVAILABLE") && (
                      <p
                        role="alert"
                        className="text-destructive break-words text-sm"
                      >
                        {servable?.error ??
                          `Unable to load the model on ${device}.`}
                      </p>
                    )}
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="chat-system-prompt">System prompt</Label>
                    <Textarea
                      id="chat-system-prompt"
                      value={systemPrompt}
                      maxLength={4000}
                      disabled={generating}
                      onChange={(event) => setSystemPrompt(event.target.value)}
                      className="min-h-20 resize-y bg-background"
                    />
                  </div>
                  <NumberSetting
                    id="chat-temperature"
                    label="Temperature"
                    value={temperature}
                    min={0}
                    max={2}
                    step={0.05}
                    disabled={generating}
                    onChange={setTemperature}
                  />
                  <NumberSetting
                    id="chat-top-p"
                    label="Top P"
                    value={topP}
                    min={0.05}
                    max={1}
                    step={0.05}
                    disabled={generating}
                    onChange={setTopP}
                  />
                  <div className="space-y-2">
                    <Label htmlFor="chat-max-tokens">Max tokens</Label>
                    <Input
                      id="chat-max-tokens"
                      type="number"
                      min={1}
                      max={MAX_TOKENS_LIMIT}
                      value={maxTokens}
                      disabled={generating}
                      onChange={(event) => {
                        const value = Number.parseInt(event.target.value, 10);
                        if (!Number.isNaN(value))
                          setMaxTokens(
                            Math.min(MAX_TOKENS_LIMIT, Math.max(1, value)),
                          );
                      }}
                      className="h-10 bg-background"
                    />
                  </div>
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <Label htmlFor="chat-thinking">Thinking</Label>
                      <p className="text-xs text-muted-foreground">
                        Let reasoning models such as Qwen3 think before
                        answering.
                      </p>
                    </div>
                    <Switch
                      id="chat-thinking"
                      checked={enableThinking}
                      disabled={generating}
                      onCheckedChange={setEnableThinking}
                    />
                  </div>
                  {isRag && (
                    <RagRetrievalOptions rag={rag} disabled={generating} />
                  )}
                  {isVoice && (
                    <VoiceOptions
                      voice={voice}
                      disabled={generating || recording || transcribing}
                    />
                  )}
                </div>
              )}
            </section>
          </div>
          <aside
            aria-label="Performance and platform metrics"
            className="min-w-0 space-y-4"
          >
            <ChatMetrics
              metrics={metrics}
              showRetrieval={isRag}
              showVoice={isVoice}
            />
            <MetricsDashboard showVideoMetrics={false} />
          </aside>
        </div>
      </div>
      <PipelineModelsRequiredDialog
        open={isDialogOpen}
        onOpenChange={setIsDialogOpen}
        models={modelStatuses}
        onModelsChanged={async () => {
          await refreshRequiredModels();
          await refetchModels();
          if (isRag) await rag.refetchModels();
          if (isVoice) await voice.refetchModels();
        }}
      />
    </div>
  );
}
