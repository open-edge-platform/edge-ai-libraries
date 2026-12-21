# API Reference

<!--hide_directive```{eval-rst}
.. swagger-plugin:: _assets/chatqna-api.yml
```hide_directive-->

The Chat Q&A Core sample application exposes REST APIs for health checks, document ingestion, chat inference, Prometheus metrics, and runtime-specific model/device inspection.

The full OpenAPI specification is available in [`_assets/chatqna-api.yml`](_assets/chatqna-api.yml).

## Interactive API Documentation

When the application is running, interactive API documentation is available through Swagger UI.

| Service                    | URL                                             |
| -------------------------- | ----------------------------------------------- |
| **Chat Q&A Core API docs** | `http://<HOST_IP>:8102/v1/chatqna/docs`         |
| **OpenAPI JSON**           | `http://<HOST_IP>:8102/v1/chatqna/openapi.json` |

Replace `<HOST_IP>` with the hostname or IP address of the machine running the application.

## Base URL

All endpoint paths in this page are relative to the following base URL:

```text
http://<HOST_IP>:8102/v1/chatqna
```

Examples in this guide assume Docker Compose default networking and ports from the getting-started flow.

## API Overview

| Category                       | Endpoints                                                | Description                                                   |
| ------------------------------ | -------------------------------------------------------- | ------------------------------------------------------------- |
| **Health API**                 | `GET /health`                                            | Service health check.                                         |
| **Model API**                  | `GET /model`, `GET /ollama-models`, `GET /ollama-model`  | Runtime model metadata and model status.                      |
| **Document Ingestion API**     | `GET /documents`, `POST /documents`, `DELETE /documents` | Document upload/listing/deletion for vector store management. |
| **Device API (OpenVINO only)** | `GET /devices`, `GET /devices/{device}`                  | OpenVINO device discovery and device properties.              |
| **Chat API**                   | `POST /chat`                                             | Question answering with streamed or non-streamed response.    |
| **Metrics API**                | `GET /metrics`                                           | Prometheus metrics for service operations, pipeline stages, and LLM generation. |

> **Runtime note:**
>
> - `GET /devices` and `GET /devices/{device}` are available when using the `OPENVINO` runtime.
> - `GET /ollama-models` and `GET /ollama-model` are available when using the `OLLAMA` runtime.

## Endpoints

### `GET /health`

Returns service liveness information.

Example:

```bash
curl -X GET "http://<HOST_IP>:8102/v1/chatqna/health"
```

Success response (`200`):

```json
{
  "status": "Success",
  "message": "Service is up and running."
}
```

### `GET /model`

Returns the currently configured LLM model identifier.

Example:

```bash
curl -X GET "http://<HOST_IP>:8102/v1/chatqna/model"
```

Typical response (`200`):

```json
{
  "status": "Success",
  "llm_model": "<model-id>"
}
```

### `GET /documents`

Returns the list of ingested documents currently present in the vector store.

Example:

```bash
curl -X GET "http://<HOST_IP>:8102/v1/chatqna/documents"
```

Success response (`200`):

```json
{
  "status": "Success",
  "metadata": {
    "documents": ["doc1.pdf", "doc2.txt"]
  }
}
```

### `POST /documents`

Uploads one or more documents and creates embeddings.

- Supported formats: `pdf`, `txt`, `docx`
- Content type: `multipart/form-data`
- Form field: `files`

Example:

```bash
curl -X POST "http://<HOST_IP>:8102/v1/chatqna/documents" \
 -H "Content-Type: multipart/form-data" \
 -F "files=@./doc1.pdf" \
 -F "files=@./doc2.txt"
```

Success response (`200`):

```json
{
  "status": "Success",
  "message": "Files have been successfully ingested and embeddings created.",
  "metadata": {
    "documents": ["doc1.pdf", "doc2.txt"]
  }
}
```

Common errors:

- `400`: Invalid file format.
- `500`: Ingestion or embedding creation failure.

### `DELETE /documents`

Deletes embeddings for a specific document or deletes all embeddings.

Query parameters:

- `document` (string, optional): Document filename to delete.
- `delete_all` (boolean, optional): If `true`, deletes all embeddings.

Examples:

```bash
# Delete all embeddings
curl -X DELETE "http://<HOST_IP>:8102/v1/chatqna/documents?delete_all=true"

# Delete one document's embeddings
curl -X DELETE "http://<HOST_IP>:8102/v1/chatqna/documents?document=doc1.pdf"
```

Responses:

- `204`: Deleted successfully.
- `422`: Missing required query context (for example no `document` when `delete_all=false`).
- `404`: No documents found in vector store.
- `500`: Internal error.

### `GET /devices` (OpenVINO runtime)

Returns available OpenVINO target devices.

Example:

```bash
curl -X GET "http://<HOST_IP>:8102/v1/chatqna/devices"
```

Success response (`200`):

```json
{
  "devices": ["CPU", "GPU"]
}
```

### `GET /devices/{device}` (OpenVINO runtime)

Returns OpenVINO properties for a specific device.

Example:

```bash
curl -X GET "http://<HOST_IP>:8102/v1/chatqna/devices/CPU"
```

Responses:

- `200`: Device properties object.
- `404`: Device not found.
- `500`: Internal error.

### `POST /chat`

Submits a question and returns either a standard JSON answer or a streamed SSE response.

Request body:

```json
{
  "input": "What is Retrieval-Augmented Generation?",
  "stream": true
}
```

Fields:

- `input` (string, required): User question.
- `stream` (boolean, optional, default `true`):
  - `true`: Returns `text/event-stream`.
  - `false`: Returns regular JSON.

Examples:

```bash
# Streamed response (default)
curl -N -X POST "http://<HOST_IP>:8102/v1/chatqna/chat" \
 -H "Content-Type: application/json" \
 -d '{"input":"What is load_chain?","stream":true}'

# Non-streamed JSON response
curl -X POST "http://<HOST_IP>:8102/v1/chatqna/chat" \
 -H "Content-Type: application/json" \
 -d '{"input":"What is load_chain?","stream":false}'
```

Typical non-stream response (`200`):

```json
{
  "status": "Success",
  "metadata": "<answer text>"
}
```

Common errors:

- `422`: Missing or empty `input`.
- `413`: The question does not fit the LLM prompt limit even without context (LLM on NPU,
  see `NPU_MAX_PROMPT_LEN`).
- `500`: Inference or processing failure.

#### Returning sources (opt-in)

Set `RETURN_SOURCES: true` under `model_settings` in the model configuration YAML (or the
`RETURN_SOURCES` environment variable) to make answers traceable to the retrieved chunks. The
default is `false`, and the responses above are unchanged.

When enabled:

- The retrieved (and reranked) chunks are labelled `[S1]`, `[S2]`, … in the prompt, with the
  file name and page, so a prompt template can ask the model to cite them.
- A non-stream response adds a `sources` array:

  ```json
  {
    "status": "Success",
    "metadata": "<answer text that may contain [S1] markers>",
    "sources": [
      {"id": "S1", "source": "manual.pdf", "page": 4, "page_label": "5",
       "snippet": "<first SOURCE_SNIPPET_CHARS characters>", "relevance_score": 0.93}
    ]
  }
  ```

  `page` is 0-based as set by the document loader (`null` for formats without pages).
  `page_label` is the printed page label when the PDF has one, otherwise `page + 1`.
  `relevance_score` is the reranker score (`null` when reranking is disabled).
- A streamed response starts with one extra event, sent before the first token, so a client
  can inspect the sources (for example, their `relevance_score`) without waiting for the answer:

  ```text
  event: sources
  data: {"sources": [ ... ]}
  ```

  Each token chunk that follows is encoded as standard SSE `data:` lines (one per line of
  text, so newlines are preserved). With the OpenVINO runtime, generation stops at the next
  token when the client disconnects, and generations run one at a time.

Related settings (same `model_settings` section or environment variables):

| Setting | Default | Description |
|---|---|---|
| `SOURCE_SNIPPET_CHARS` | `300` | Maximum snippet length. |
| `RETRIEVAL_K` | `3` | Chunks retrieved from the vector store (also when `RETURN_SOURCES` is off). |
| `RERANK_TOP_N` | `2` | Chunks kept after reranking (also when `RETURN_SOURCES` is off). |
| `RETRIEVAL_TRANSLATE_PROMPT` | empty | Optional prompt with a `{question}` placeholder. When set, the LLM (OpenVINO runtime) rewrites the question before retrieval, for example into English for an English-only embedding model. The answer still uses the original question. Used only with `RETURN_SOURCES`; skipped when the rewrite prompt exceeds the LLM prompt limit. |

#### Devices (OpenVINO runtime)

`EMBEDDING_DEVICE`, `RERANKER_DEVICE` and `LLM_DEVICE` (`device_settings`) accept `CPU`, `GPU`
or `NPU`, independently per model.

- On `NPU`, the LLM runs through OpenVINO GenAI from an int4 channel-wise export in
  `LLM_NPU_MODEL_DIR` (created at startup when missing; the image needs the NPU user-space driver).
  The embedding model and reranker are compiled with static shapes.
- NPU jobs (encoder batches and LLM generations) run one at a time with a short gap between
  them, because concurrent or back-to-back jobs of different models fault the NPU. With the LLM
  on NPU, retrieval for another request waits until the current answer ends.

| Setting | Default | Description |
|---|---|---|
| `LLM_NPU_MODEL_DIR` | `<model cache>/<LLM_MODEL_ID>/npu` | OpenVINO GenAI model directory for the LLM on NPU. |
| `NPU_MAX_PROMPT_LEN` | `4096` | Prompt token limit of the LLM on NPU. Lowest-ranked chunks are dropped to fit (with or without `RETURN_SOURCES`); a question that does not fit even without context is rejected with `413`. |
| `NPU_EMBEDDING_BATCH` | `4` | Static batch size of the embedding model on NPU. |
| `NPU_RERANKER_BATCH` | `2` | Static batch size of the reranker on NPU. |
| `NPU_ENCODER_SEQ_LEN` | `512` | Static sequence length of the embedding model and reranker on NPU. |

Embedding model output (`model_settings`, OpenVINO runtime). The defaults keep the stock
behaviour; models such as EmbeddingGemma need mean pooling and their own task prefixes.

| Setting | Default | Description |
|---|---|---|
| `EMBEDDING_POOLING` | `cls` | `cls` (first token) or `mean` (mean over the attention mask). Embeddings are always L2-normalized. |
| `EMBEDDING_QUERY_PREFIX` | LangChain BGE prefix | Text prepended to retrieval queries. |
| `EMBEDDING_DOCUMENT_PREFIX` | none | Text prepended to document chunks before indexing. |
| `EMBEDDING_INFERENCE_PRECISION` | device default | OpenVINO `INFERENCE_PRECISION_HINT` of the embedding model on CPU and GPU, for example `f32` for models that overflow in fp16. |

### Persistent index

By default the FAISS index lives in memory and is lost on restart. With `INDEX_DIR` set
(environment variable or `model_settings`), the index is saved to that directory after every
upload and delete and loaded at startup, so documents do not need to be ingested again.

The saved index records the embedding model, the embedding output settings above and the
chunking. When any of them differs at startup, the saved index is deleted and the service starts
with an empty index. The embedding device is not recorded: CPU, GPU and NPU vectors of the same
model are interchangeable. Only this service should write to `INDEX_DIR`: the index is loaded
with pickle.

| Setting | Default | Description |
|---|---|---|
| `INDEX_DIR` | empty (in memory only) | Directory for `index.bin` and `fingerprint.json`. |

### `GET /metrics`

Returns Prometheus text from the service itself. Scrape the backend directly
on port `8888` within the deployment network or use the gateway's
`/v1/chatqna/metrics` route. Metrics Manager and other collectors are
optional; startup and chat inference do not depend on a collector or send it
any requests. If `/metrics` is absent on an older image or returns `503`
because metric storage or collection is unavailable, check health and
inference separately.

Examples (use the URL reachable from your client):

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8102/v1/chatqna/metrics  # default gateway binding
curl --noproxy '*' -fsS http://127.0.0.1:8888/metrics             # if the backend is exposed on loopback
```

For example, after a streamed request with `RETURN_SOURCES` off:

```bash
curl --noproxy '*' -fsSN http://127.0.0.1:8102/v1/chatqna/chat \
  -H 'Content-Type: application/json' -d '{"input":"What is RAG?","stream":true}'
curl --noproxy '*' -fsS http://127.0.0.1:8102/v1/chatqna/metrics |
  grep -E '^chatqna_(operation_seconds_count|first_stream_text_seconds_count|native_tokens_total)\{'
```

#### Existing `/chat` metrics

These series retain the labels `model` (`LLM_MODEL_ID`), `device` (`LLM_DEVICE`) and `precision`
(LLM weight format: `int8` on CPU/GPU, `int4` on NPU, `unknown` with Ollama). Durations are in
seconds.

| Series | Type | Description |
|---|---|---|
| `chatqna_ttft_seconds` | histogram | LLM call start to the first generated token. Excludes retrieval and the generation-lock wait. Streamed answers only. |
| `chatqna_queue_wait_seconds` | histogram | Wait for the LLM, from before to after acquiring its lock: the generation lock with `RETURN_SOURCES`, and with the LLM on NPU also the NPU lock (on every streamed path). Streamed answers only: not observed for buffered answers (which also wait for the generation lock; see `chatqna_operation_seconds`), for streams with the LLM on CPU/GPU without `RETURN_SOURCES` (no lock there), or when the client leaves while waiting. |
| `chatqna_decode_tokens_per_second` | histogram | `(output tokens - 1) / (last token time - first token time)`, for streamed answers of at least 2 tokens. Tokens are counted with the model tokenizer (OpenVINO runtime only). |
| `chatqna_request_seconds` | histogram | Successful `/chat` request, from request received to the last byte sent, including retrieval and queue wait. |
| `chatqna_requests_total` | counter | `/chat` requests by `outcome`: `ok`, `error` (5xx response, or a failure before or after the stream starts), `timeout` (always `0`; the service has no request timeout). |
| `chatqna_requests_in_flight` | gauge | `/chat` requests being processed. |
| `chatqna_retrieval_seconds` | histogram | Question embedding and vector search. |
| `chatqna_rerank_seconds` | histogram | Reranking (when enabled). |
| `chatqna_input_tokens_total` | counter | Rendered prompt tokens of streamed answers (OpenVINO runtime). |
| `chatqna_output_tokens_total` | counter | Generated tokens of streamed answers (OpenVINO runtime). |

Notes:

- Each `/chat` request is counted once. Rejected requests (`422`, `413`) and requests whose
  client disconnects before the last byte are not counted as `ok` or `error`.
- Non-streamed `/chat` requests do not add TTFT, decode-rate or token samples to these
  existing series. Use the separate native generation series below for buffered work.
  Internal model warm-up calls bypass `/chat` and are not counted.
- TTFT, decode rate and token counts are recorded only for answers that completed. With the
  LLM on NPU they come from the OpenVINO GenAI performance metrics; decode rate requires
  raw first/last-token timestamps and is omitted when they are unavailable.
- On CPU/GPU, both streaming paths count the actual prompt and generated token IDs before
  text decoding buffers them. Counts include special tokens such as end-of-sequence;
  neither decoded chunks nor re-encoded answer text substitute for generated tokens.
- Stream completion waits for pipeline postprocessing, so a late pipeline error is counted
  as `error`, not `ok`. Generation metrics are best-effort; the background recorder drops
  work instead of blocking inference if its bounded queue is full.
- Histograms and counters are cumulative since the service started.

#### Operation and pipeline metrics

The new operation and stage series use `runtime` (`openvino` or `ollama`), `operation`,
`mode` (`stream` or `buffered` for `/chat`; `unknown` before its body validates),
and `sources` (`on` or `off`, from `RETURN_SOURCES`). Non-chat operations use `mode="na"`
and `sources="na"`. No path parameters, queries, prompts, or filenames are labels.

| HTTP route | `operation` |
|---|---|
| `POST /chat` | `chat` |
| `GET`, `POST`, `DELETE /documents` | `documents_list`, `documents_ingest`, `documents_delete` |

Only the operations above are counted. Filter to `operation="chat"` for chat dashboards.

| Series | Type | Population and boundaries |
|---|---|---|
| `chatqna_operation_seconds` | histogram (seconds) | One terminal observation per matched request, from route entry to the last response body sent, observed failure, or termination. Use `_count` for totals by outcome: `ok`, `rejected` (4xx), `error` (5xx or exception, even after 200), `disconnected`, `cancelled`, or `incomplete`. |
| `chatqna_first_stream_text_seconds` | histogram (seconds) | After chat input and prompt-size checks pass, until the ASGI send of the first nonempty answer text returns. Includes retrieval and queueing; excludes sources events and empty deltas. This is server-side readiness, not client receipt or model TTFT. Omitted for buffered or textless responses. |
| `chatqna_stage_seconds` | histogram (seconds) | One observation per actual stage call, from entry to return or failure. `retrieval`: query embedding and search; `rerank`: configured reranker when there are candidates; neither is observed if skipped. `extract`: file loader; `embed_index_build`: chunk embedding and FAISS build; `index_save`: configured persistence, including removal of an emptied index. Completed stages use `ok`; raised failures use `error` or `cancelled`. |
| `chatqna_indexed_items_total` | counter | One `unit="document"` per successful addition to the live index and `unit="chunk"` for each added chunk, by `runtime`. Failed optional persistence is a separate failure and does not undo successful in-memory indexing. Restoring a saved index is not new ingestion. |

#### Native generation by response mode

These series use `runtime`, `mode`, `sources`, configured `model`, `device`
(resolved for OpenVINO; `unknown` for Ollama), and
`purpose="answer"` or `purpose="retrieval_rewrite"`. A configured OpenVINO retrieval
rewrite is separate from the answer and does not contribute to the `/chat` request metrics.
Backend measurements may be recorded before a later response failure; they measure work,
not delivered answers.

| Series | OpenVINO CPU/GPU | OpenVINO GenAI (NPU) | Ollama |
|---|---|---|---|
| `chatqna_generation_attempt_seconds` | Generation pipeline forward call, including failure or cancellation. | `LLMPipeline.generate` call, excluding waits on dispatch and NPU locks. | Adapter call from LLM start to terminal callback, including any client/server overhead. |
| `chatqna_native_tokens_total` | Actual prompt and generated IDs from the streamer or buffered decoder-only output. | Native input and generated token counts. | Terminal `prompt_eval_count` and `eval_count`. |
| `chatqna_native_ttft_seconds` | Stream only: pipeline call to first generated ID. Buffered: unsupported. | Native TTFT when reported (ms to seconds), in either mode. | Unsupported; the adapter exposes no equivalent token timestamps. |
| `chatqna_native_decode_tokens_per_second` | Stream only: `(output tokens − 1) / (last ID time − first ID time)`. Buffered: unsupported. | Same rate from native timestamps and tokens, only with at least two tokens and a positive first-to-last interval. | Unsupported. |
| `chatqna_ollama_evaluation_seconds`, `chatqna_ollama_evaluation_tokens_per_second` | Not applicable. | Not applicable. | Terminal native `eval_duration` in seconds and `eval_count / eval_duration` when both are positive. This aggregate evaluation rate is not first-to-last decode throughput. |

Token counters add direction (`input` or `output`). Attempt histograms add
outcome (`ok`, `error`, or `cancelled` when signaled by the backend path).
The Ollama adapter can expose terminal metadata in both modes because its existing
buffered call aggregates Ollama results internally. No request is switched to streaming
for measurement. Unknown fields are omitted, not re-created by tokenizing answer text,
measuring text chunks as tokens, or reporting zeros.

### `GET /ollama-models` (Ollama runtime)

Returns the list of currently loaded Ollama models.

Example:

```bash
curl -X GET "http://<HOST_IP>:8102/v1/chatqna/ollama-models"
```

Success response (`200`):

```json
{
  "model_list": ["llama2", "mistral", "phi3"]
}
```

### `GET /ollama-model` (Ollama runtime)

Returns metadata for a specific Ollama model.

Query parameters:

- `model_id` (string, optional): Model identifier.

Example:

```bash
curl -X GET "http://<HOST_IP>:8102/v1/chatqna/ollama-model?model_id=llama2"
```

Responses:

- `200`: Model metadata object.
- `404`: Model not found.
- `500`: Internal error.

## Using the OpenAPI Specification Offline

You can import [`docs/user-guide/_assets/chatqna-api.yml`](_assets/chatqna-api.yml) into OpenAPI-compatible tools:

- [Swagger Editor](https://editor.swagger.io/) to inspect schemas and run requests.
- [Bruno](https://www.usebruno.com/) to generate an API collection.

For complete request and response schemas, use either the embedded specification on this page or the live Swagger UI endpoint from a running deployment.
