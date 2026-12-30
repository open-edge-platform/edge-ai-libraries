// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { CONFIG_STATE } from 'src/features/features.model';

export type QueuePolicy = 'fair' | 'fifo';

/**
 * Environment values are strings. Arithmetic on an unparsed value silently
 * concatenates (`0 + '2'` is `'02'`), so numeric limits are parsed here and a
 * malformed value fails startup instead of disabling a limit.
 */
export function positiveIntEnv(name: string, fallback: number): number {
  const raw = process.env[name]?.trim();
  if (!raw) {
    return fallback;
  }
  if (!/^\d+$/.test(raw) || Number(raw) < 1) {
    throw new Error(`${name} must be a positive integer, got '${raw}'`);
  }
  return Number(raw);
}

export function nonNegativeIntEnv(name: string, fallback: number): number {
  const raw = process.env[name]?.trim();
  if (!raw) {
    return fallback;
  }
  if (!/^\d+$/.test(raw)) {
    throw new Error(`${name} must be a non-negative integer, got '${raw}'`);
  }
  return Number(raw);
}

export function queuePolicyEnv(): QueuePolicy {
  const raw = (process.env.QUEUE_POLICY ?? '').trim().toLowerCase();
  if (!raw) {
    return 'fair';
  }
  if (raw !== 'fair' && raw !== 'fifo') {
    throw new Error(`QUEUE_POLICY must be 'fair' or 'fifo', got '${raw}'`);
  }
  return raw;
}

export default () => ({
  features: {
    summary: process.env.SUMMARY_FEATURE,
    search: process.env.SEARCH_FEATURE,
  },
  datastore: {
    baseUrl: 'http://datastore:9009',
    host: process.env.MINIO_HOST,
    protocol: process.env.MINIO_PROTOCOL,
    port: process.env.MINIO_PORT,
    accessKey: process.env.MINIO_ROOT_USER,
    secretKey: process.env.MINIO_ROOT_PASSWORD,
    bucketName: process.env.MINIO_BUCKET,
    maxFileSize: process.env.MAX_FILE_SIZE ?? 1_000_000_000,
  },
  gateway: {
    // Externally reachable nginx gateway base URL, e.g. http://<HOST_IP>:12345.
    publicBaseUrl: process.env.PM_PUBLIC_BASE_URL,
  },
  search: {
    endpoint: process.env.SEARCH_ENDPOINT,
    queryTimeoutMs: process.env.SEARCH_QUERY_TIMEOUT_MS
      ? Number(process.env.SEARCH_QUERY_TIMEOUT_MS)
      : 30000,
    dataPrep: process.env.SEARCH_DATAPREP_ENDPOINT,
    vsIndexName: process.env.VS_INDEX_NAME,
    // Default minimum peak (frame) similarity a search keeps; 0 disables it.
    minPeakScore: process.env.SEARCH_MIN_PEAK_SCORE,
    // Informational only: shown on the Settings page's read-only Models tab.
    embeddingModel: process.env.EMBEDDING_MODEL_NAME,
    embeddingDevice: process.env.EMBEDDING_DEVICE,
    dataPrepTimeoutMs: process.env.SEARCH_DATAPREP_TIMEOUT_MS
      ? Number(process.env.SEARCH_DATAPREP_TIMEOUT_MS)
      : 30000,
    dataPrepPollMaxRetries: process.env.SEARCH_DATAPREP_POLL_MAX_RETRIES
      ? Number(process.env.SEARCH_DATAPREP_POLL_MAX_RETRIES)
      : 3,
    dataPrepPollTimeoutMs: process.env.SEARCH_DATAPREP_POLL_TIMEOUT_MS
      ? Number(process.env.SEARCH_DATAPREP_POLL_TIMEOUT_MS)
      : 10000,
    dataPrepPollRetryDelayMs: process.env.SEARCH_DATAPREP_POLL_RETRY_DELAY_MS
      ? Number(process.env.SEARCH_DATAPREP_POLL_RETRY_DELAY_MS)
      : 500,

    // Automatic refresh of "watched" search queries. New embeddings only mark
    // the vector index as dirty; this scheduler decides when watched queries
    // are actually re-run, which bounds the load produced by high-frequency
    // (e.g. continuous) ingestion.
    watchRefresh: {
      enabled: process.env.SEARCH_WATCH_REFRESH_ENABLED ?? 'true',
      intervalMs: process.env.SEARCH_WATCH_REFRESH_INTERVAL_MS
        ? Number(process.env.SEARCH_WATCH_REFRESH_INTERVAL_MS)
        : 10000,
      quietPeriodMs: process.env.SEARCH_WATCH_REFRESH_QUIET_PERIOD_MS
        ? Number(process.env.SEARCH_WATCH_REFRESH_QUIET_PERIOD_MS)
        : 2000,
      batchSize: process.env.SEARCH_WATCH_REFRESH_BATCH_SIZE
        ? Number(process.env.SEARCH_WATCH_REFRESH_BATCH_SIZE)
        : 10,
      minQueryIntervalMs: process.env.SEARCH_WATCH_REFRESH_MIN_QUERY_INTERVAL_MS
        ? Number(process.env.SEARCH_WATCH_REFRESH_MIN_QUERY_INTERVAL_MS)
        : 10000,
      maxQueriesPerTick: process.env.SEARCH_WATCH_REFRESH_MAX_QUERIES_PER_TICK
        ? Number(process.env.SEARCH_WATCH_REFRESH_MAX_QUERIES_PER_TICK)
        : 50,
    },
  },
  streams: {
    // Deliberately falls back to SEARCH_DATAPREP_ENDPOINT: dataprep is a
    // single service, and a second URL for the same host would silently drift.
    // Empty (summary-only mode) disables the feature rather than failing.
    endpoint:
      process.env.STREAMS_DATAPREP_ENDPOINT ??
      process.env.SEARCH_DATAPREP_ENDPOINT ??
      '',
    timeoutMs: process.env.STREAMS_TIMEOUT_MS
      ? Number(process.env.STREAMS_TIMEOUT_MS)
      : 15000,
    pollIntervalMs: process.env.STREAMS_POLL_INTERVAL_MS
      ? Number(process.env.STREAMS_POLL_INTERVAL_MS)
      : 5000,
  },
  geo: {
    apiUrl: process.env.GEO_API_URL,
    fallbackFile: process.env.GEO_FALLBACK_FILE,
    refreshMs: Number(process.env.GEO_REFRESH_MS ?? 60000),
    timeoutMs: Number(process.env.GEO_TIMEOUT_MS ?? 3000),
  },
  database: {
    host: process.env.DB_HOST,
    port: process.env.DB_PORT,
    username: process.env.DB_USER,
    password: process.env.DB_PASSWORD,
    database: process.env.DB_NAME,
  },
  proxy: {
    noProxy: process.env.no_proxy,
    url: process.env.proxy ?? 'http://proxy.example.com:8080',
  },
  evam: {
    host: process.env.EVAM_HOST,
    pipelinePort: process.env.EVAM_PIPELINE_PORT,
    publishPort: process.env.EVAM_PUBLISH_PORT,
    videoTopic: 'topic/video_stream',
    datetimeFormat: 'yyyy_MM_dd-HH_mm_ss.S',
    model: process.env.EVAM_DETECTION_MODEL || 'OpenVINO/yolox_s-int8-ov',
    modelPath:
      process.env.EVAM_DETECTION_MODEL_PATH ||
      '/home/pipeline-server/models/object-detection/huggingface/OpenVINO_yolox_s-int8-ov/yolox_s.xml',
    device: process.env.EVAM_DEVICE ?? 'CPU',
    rmq: {
      queue: 'my_mqtt_queue',
      exchange: 'amq.topic',
    },
  },

  audio: {
    host: process.env.AUDIO_HOST,
    device: process.env.AUDIO_DEVICE,
    useFullTranscriptSummary:
      process.env.AUDIO_USE_FULL_TRANSCRIPT_SUMMARY ?? 'true',
    version: 'api/v1',
    apiHealth: 'health',
    apiTranscription: 'transcriptions',
    apiModels: 'models',
  },

  summary: {
    produceFinalSummary: process.env.PRODUCE_FINAL_SUMMARY ?? 'true',
  },

  rmq: {
    host: process.env.RABBITMQ_HOST,
    amqpPort: process.env.RABBITMQ_AMQP_PORT,
    username: process.env.RABBITMQ_USER,
    password: process.env.RABBITMQ_PASSWORD,
  },

  // Summary pipeline scheduling. VLM/LLM request limits live under openai.*.
  pipeline: {
    // Videos ingesting (EVAM + audio transcription) at once; others wait as queued.
    ingestConcurrent: positiveIntEnv('INGEST_CONCURRENT', 2),
    // fair: captioning takes turns across videos in request order.
    // fifo: an earlier request's captions all run before a later request's.
    queuePolicy: queuePolicyEnv(),
    // Retries for a failed caption or summary request before it is marked error.
    inferenceMaxRetries: nonNegativeIntEnv('INFERENCE_MAX_RETRIES', 3),
  },

  // OpenAI-compatible API configuration for VLM captioning and LLM summarization.
  // USE_VLLM controls backend selection: CONFIG_ON = vLLM, CONFIG_OFF = OVMS.
  openai: {
    usecase: 'default',
    llmSummarization: {
      apiKey: process.env.LLM_SUMMARIZATION_KEY ?? '',
      apiBase: process.env.LLM_SUMMARIZATION_API,
      useVLLM: process.env.USE_VLLM ?? CONFIG_STATE.OFF,
      maxContextLength: positiveIntEnv('MAX_CONTEXT_LENGTH', 90_000),
      device: process.env.LLM_SUMMARIZATION_DEVICE,
      concurrent: positiveIntEnv('LLM_CONCURRENT', 2),
      modelName: process.env.LLM_MODEL_NAME,
      modelsAPI: process.env.LLM_MODEL_API ?? 'v1/config',
      defaults: {
        temperature: null,
        topP: null,
        presencePenalty: null,
        maxCompletionTokens: process.env.SUMMARIZATION_MAX_COMPLETION_TOKENS,
        frequencyPenalty: null,
        doSample: false,
        seed: 42,
      },
    },
    tick: {
      interval: positiveIntEnv('TICK_INTERVAL_MS', 5000),
      fastInterval: positiveIntEnv('FAST_TICK_INTERVAL_MS', 2000),
    },

    vlmCaptioning: {
      apiKey: process.env.VLM_CAPTIONING_KEY ?? '',
      apiBase: process.env.VLM_CAPTIONING_API,
      useVLLM: process.env.USE_VLLM ?? CONFIG_STATE.OFF,
      device: process.env.VLM_CAPTIONING_DEVICE,
      concurrent: positiveIntEnv('VLM_CONCURRENT', 4),
      modelName: process.env.VLM_MODEL_NAME,
      modelsAPI: process.env.VLM_MODEL_API ?? 'v1/config',
      multiFrame: process.env.MULTI_FRAME_COUNT ?? 12, // process.env.MULTI_FRAME_COUNT ?? 5,
      frameOverlap: 0, // process.env.FRAME_OVERFLAP ?? 0,
      // Frames per video_url request in POST /summary/video. Keep at or below
      // the VLM server's limit (OVMS video_max_frames, default 32).
      videoMaxFrames: positiveIntEnv('VLM_VIDEO_MAX_FRAMES', 32),
      defaults: {
        temperature: null,
        topP: null,
        presencePenalty: null,
        maxCompletionTokens: process.env.CAPTIONING_MAX_COMPLETION_TOKENS,
        frequencyPenalty: null,
        doSample: false,
        seed: 42,
      },
    },
  },
});
