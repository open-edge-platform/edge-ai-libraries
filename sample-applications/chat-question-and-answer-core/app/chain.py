from .config import config
from .document import load_file_document
from .logger import logger
from . import metrics, service_metrics
from .metrics import count_steps as _count_steps
from .openvino_xpu import PromptTooLongError
from langchain_classic.retrievers.contextual_compression import ContextualCompressionRetriever
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_core.runnables import RunnablePassthrough
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_text_splitters import RecursiveCharacterTextSplitter
from starlette.concurrency import run_in_threadpool
import anyio
import contextlib
import os
import json
import importlib
import threading
import time
import pandas as pd

vectorstore = None
# Set from init_models() below; stays None when RUN_TEST bypasses model loading.
embedding = None
llm = None

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
# Bump when the saved index layout or the document loading changes.
INDEX_SCHEMA = 1
INDEX_FILE = "index.bin"
FINGERPRINT_FILE = "fingerprint.json"

# One OpenVINO infer request serves the LLM: generations must not overlap.
_generation_lock = threading.Lock()

# The RUN_TEST flag is used to bypass the model download and conversion steps during pytest unit testing.
# If RUN_TEST is set to "True", the model download and conversion steps are skipped.
# This flag is set in the conftest.py file before running the tests.
if os.getenv("RUN_TEST", "").lower() != "true":
    if config.MODEL_RUNTIME == "openvino":
        runtime_module = importlib.import_module("app.openvino_backend")
        runtime_instance = runtime_module.OpenVINOBackend()

    elif config.MODEL_RUNTIME == "ollama":
        runtime_module = importlib.import_module("app.ollama_backend")
        runtime_instance = runtime_module.OllamaBackend()

    else:
        raise ValueError(f"Unsupported model runtime: {config.MODEL_RUNTIME}")

    embedding, llm, reranker = runtime_instance.init_models()

    template = config.PROMPT_TEMPLATE

    prompt = ChatPromptTemplate.from_template(template)

else:
    logger.info("Bypassing to mock these functions because RUN_TEST is set to 'True' to run pytest unit test.")


def default_context(docs):
    """
    Returns a default context when the retriever is None.

    This function is used to provide a default context in scenarios where
    the retriever is not available or not provided.

    Returns:
        str: An empty string as the default context.
    """

    return ""


def get_retriever():
    """
    Creates and returns a retriever object with optional reranking capability.

    Returns:
        retriever: A retriever object, optionally wrapped with a contextual compression reranker.

    """

    enable_rerank = config._ENABLE_RERANK
    logger.info(f"Reranker enabled: {enable_rerank}")
    search_method = config._SEARCH_METHOD
    fetch_k = config._FETCH_K

    if vectorstore == None:
        return None

    else:
        retriever = vectorstore.as_retriever(
            search_kwargs={
                "k": config.RETRIEVAL_K,
                "fetch_k": max(fetch_k, 2 * config.RETRIEVAL_K),
            },
            search_type=search_method
        )
        if enable_rerank:
            return ContextualCompressionRetriever(
                base_compressor=reranker, base_retriever=retriever
            )
        else:
            return retriever


def build_chain(retriever=None):
    """
    Builds a Retrieval-Augmented Generation (RAG) chain using the provided retriever.

    Args:
        retriever: A retriever object that fetches relevant documents based on a query.

    Returns:
        A RAG chain that processes the context and question, and generates a response.
    """

    if retriever:
        def context(query):
            docs = fit_documents(_timed_retrieve(retriever, query), query, plain_context)
            return plain_context(docs)
    else:
        context = default_context

    chain = (
        {
            "context": context,
            "question": RunnablePassthrough(),
        }
        | prompt
        | llm
        | StrOutputParser()
    )

    return chain


def invoke_chain(chain, query: str) -> str:
    with _generation_lock:
        return _invoke_buffered(chain, query)


def _invoke_buffered(chain, inputs):
    callback = metrics.GenerationCallback(request_kpis=False)
    if callback.generation_stats.native is None:
        return chain.invoke(inputs)
    return chain.invoke(inputs, config={"callbacks": [callback]})


def _timed_retrieve(retriever, query: str):
    """
    Runs `retriever` for the default `/chat` context, timing retrieval and reranking
    separately. A reranking retriever is run in its two steps, as
    ContextualCompressionRetriever does.
    """

    if not isinstance(retriever, ContextualCompressionRetriever):
        with service_metrics.stage("retrieval") as attempt:
            docs = retriever.invoke(query)
        metrics.observe(metrics.RETRIEVAL_SECONDS, attempt.elapsed)
        return docs

    with service_metrics.stage("retrieval") as attempt:
        docs = retriever.base_retriever.invoke(query)
    metrics.observe(metrics.RETRIEVAL_SECONDS, attempt.elapsed)
    if not docs:
        return []
    with service_metrics.stage("rerank") as attempt:
        docs = list(retriever.base_compressor.compress_documents(docs, query))
    metrics.observe(metrics.RERANK_SECONDS, attempt.elapsed)
    return docs


def _tokenizer():
    # Hugging Face tokenizer of the OpenVINO LLM on CPU/GPU; None for Ollama and NPU.
    return getattr(getattr(llm, "pipeline", None), "tokenizer", None)


async def process_query(chain=None, query: str = ""):
    """
    Processes a query using the provided chain and yields the results asynchronously.
    Args:
        chain: An optional chain object that has an `astream` method to process the query.
        query (str): The query string to be processed.
    Yields:
        str: The processed data chunks in the format "data: {chunk}\n\n".
    """

    callback = metrics.GenerationCallback(_tokenizer())
    async with contextlib.aclosing(chain.astream(query, config={"callbacks": [callback]})) as chunks:
        async for chunk in chunks:
            yield f"data: {chunk}\n\n"
    # Only completed answers are recorded (not failures or client disconnects). The token
    # recount runs on the metrics thread, off the event loop and the response.
    metrics.record_later(callback.record)


def retrieve_documents(query: str):
    """
    Retrieves the context documents for a query, keeping their metadata.

    The reranker returns new documents that carry only the index of the input document
    (`id`) and a `relevance_score`, so the original metadata (`source`, `page`, ...) is
    restored from the base retriever results.

    Args:
        query (str): The question text.

    Returns:
        list[Document]: Context documents in rank order, each with a `relevance_score`
        in its metadata when reranking is enabled.
    """

    if vectorstore is None:
        return []

    base_retriever = vectorstore.as_retriever(
        search_kwargs={
            "k": config.RETRIEVAL_K,
            "fetch_k": max(config._FETCH_K, 2 * config.RETRIEVAL_K),
        },
        search_type=config._SEARCH_METHOD,
    )
    with service_metrics.stage("retrieval") as attempt:
        candidates = base_retriever.invoke(query)
    metrics.observe(metrics.RETRIEVAL_SECONDS, attempt.elapsed)

    if not config._ENABLE_RERANK or not candidates:
        return list(candidates)

    reranker.top_n = config.RERANK_TOP_N
    with service_metrics.stage("rerank") as attempt:
        reranked = reranker.compress_documents(candidates, query)
    metrics.observe(metrics.RERANK_SECONDS, attempt.elapsed)
    results = []
    for doc in reranked:
        idx = doc.metadata.get("id")
        original = candidates[idx] if isinstance(idx, int) and 0 <= idx < len(candidates) else doc
        metadata = dict(original.metadata)
        if "relevance_score" in doc.metadata:
            metadata["relevance_score"] = float(doc.metadata["relevance_score"])
        results.append(Document(page_content=original.page_content, metadata=metadata))

    return results


def format_labelled_context(docs) -> str:
    """
    Formats context documents as numbered sources `[S1]..[Sn]` for the prompt.

    Args:
        docs (list[Document]): Context documents in rank order.

    Returns:
        str: The labelled context string.
    """

    blocks = []
    for n, doc in enumerate(docs, start=1):
        header = f"[S{n}]"
        source = os.path.basename(str(doc.metadata.get("source", "")))
        if source:
            header += f" {source}"
        page = _page_label(doc.metadata)
        if page is not None:
            header += f", page {page}"
        blocks.append(f"{header}\n{doc.page_content}")

    return "\n\n".join(blocks)


def _page_label(metadata: dict):
    if metadata.get("page_label") not in (None, ""):
        return str(metadata["page_label"])
    if isinstance(metadata.get("page"), int):
        return str(metadata["page"] + 1)
    return None


def build_sources(docs) -> list:
    """
    Builds the `sources` list returned with an answer.

    Args:
        docs (list[Document]): Context documents in the same order as in the prompt.

    Returns:
        list[dict]: One entry per source with `id` (S1..Sn), `source` (file name),
        `page` (0-based, as set by the loader, or None), `page_label`, `snippet` and
        `relevance_score` (None when reranking is disabled).
    """

    sources = []
    for n, doc in enumerate(docs, start=1):
        page = doc.metadata.get("page")
        score = doc.metadata.get("relevance_score")
        sources.append(
            {
                "id": f"S{n}",
                "source": os.path.basename(str(doc.metadata.get("source", ""))),
                "page": page if isinstance(page, int) else None,
                "page_label": _page_label(doc.metadata),
                "snippet": doc.page_content[: config.SOURCE_SNIPPET_CHARS],
                "relevance_score": float(score) if score is not None else None,
            }
        )

    return sources


def build_answer_chain():
    """
    Builds the generation chain that takes a prepared `context` and `question`.

    Returns:
        A runnable mapping {"context", "question"} to the answer text.
    """

    return prompt | llm | StrOutputParser()


def sse_data(chunk: str) -> str:
    """
    Encodes a text chunk as one SSE event, with one `data:` line per text line, so
    that newlines inside the chunk survive standard SSE parsing. Empty chunks are skipped.
    """

    if not chunk:
        return ""

    return "".join(f"data: {line}\n" for line in chunk.split("\n")) + "\n"


def _is_genai() -> bool:
    # GenAILLM (LLM on NPU) streams through a callback instead of an HF pipeline.
    return hasattr(llm, "stream_text")


def _render_prompt(docs, query: str, format_context=format_labelled_context) -> str:
    # Same text as `prompt | llm` sends (ChatPromptValue.to_string()).
    return prompt.invoke({"context": format_context(docs), "question": query}).to_string()


def _prompt_limit():
    limit = getattr(llm, "max_prompt_tokens", None)
    return limit if isinstance(limit, int) and limit > 0 else None


def plain_context(docs) -> str:
    """Joins context documents without source labels (the default `/chat` context)."""

    return "\n\n".join(doc.page_content for doc in docs)


def fit_documents(docs, query: str, format_context=format_labelled_context):
    """
    Drops the lowest-ranked context documents until the rendered prompt fits the LLM
    prompt limit (`max_prompt_tokens`, set for the LLM on NPU). Without a limit the
    documents are returned unchanged.
    """

    limit = _prompt_limit()
    if limit is None:
        return docs

    docs = list(docs)
    while docs and llm.count_tokens(_render_prompt(docs, query, format_context)) > limit:
        logger.warning(f"Prompt exceeds {limit} tokens; dropping context chunk {len(docs)}.")
        docs.pop()

    return docs


def check_prompt_fits(query: str) -> None:
    """
    Raises PromptTooLongError when the question does not fit the LLM prompt limit even
    without context, so the request can be rejected before any response is sent.
    """

    limit = _prompt_limit()
    if limit is None:
        return

    tokens = llm.count_tokens(_render_prompt([], query))
    if tokens > limit:
        raise PromptTooLongError(
            f"The question needs {tokens} prompt tokens; the LLM on this device accepts at most {limit}."
        )


def retrieval_query(query: str) -> str:
    """
    Returns the text used for retrieval. With RETRIEVAL_TRANSLATE_PROMPT set (a template
    with a `{question}` placeholder), the LLM first rewrites the question, for example
    into English for an English-only embedding model; the answer still uses `query`.
    """

    template = config.RETRIEVAL_TRANSLATE_PROMPT
    if not template or not (hasattr(llm, "pipeline") or _is_genai()):
        return query

    with _generation_lock:
        try:
            native = service_metrics.native_generation("retrieval_rewrite")
            if _is_genai():
                kwargs = {"stats": metrics.GenerationStats(native, request_kpis=False)} if native else {}
                generated = llm.generate_text(template.replace("{question}", query), max_new_tokens=64, **kwargs)
            else:
                pipeline = service_metrics.measure_hf_forward(llm.pipeline, native)
                out = pipeline(
                    template.replace("{question}", query),
                    max_new_tokens=64,
                    do_sample=False,
                    return_full_text=False,
                )
                generated = out[0]["generated_text"]
        except PromptTooLongError as exc:
            logger.warning(f"Retrieval query rewrite skipped: {exc}")
            return query
    lines = [line.strip() for line in str(generated).splitlines() if line.strip()]

    return lines[0] if lines else query


def answer_with_sources(query: str):
    """
    Answers a query with labelled context and returns the sources used.

    Args:
        query (str): The question text.

    Returns:
        tuple[str, list[dict]]: The answer text and the sources.
    """

    docs = fit_documents(retrieve_documents(retrieval_query(query)), query)
    wait = time.perf_counter()
    with _generation_lock:
        metrics.observe_since(metrics.QUEUE_WAIT_SECONDS, wait)
        answer = _invoke_buffered(
            build_answer_chain(), {"context": format_labelled_context(docs), "question": query}
        )

    return answer, build_sources(docs)


def _generate(prompt_text: str, streamer, cancel: threading.Event, errors: list, stats=None) -> None:
    stats = stats if stats is not None else metrics.GenerationStats()
    # generate() must not terminate the consumer before postprocessing can fail.
    end = streamer.end
    streamer.end = lambda: None
    try:
        wait = time.perf_counter()
        while not _generation_lock.acquire(timeout=0.1):
            if cancel.is_set():
                return
        try:
            if cancel.is_set():
                return
            if _is_genai():
                # GenAILLM observes the wait once it also holds its own (NPU) lock.
                stats.queue_started = wait
            else:
                metrics.observe_since(metrics.QUEUE_WAIT_SECONDS, wait)
            if _is_genai():
                llm.stream_text(
                    prompt_text, on_text=streamer.put, cancel=cancel, max_new_tokens=config.MAX_TOKENS,
                    stats=stats,
                )
            else:
                from transformers import StoppingCriteria, StoppingCriteriaList

                class Cancelled(StoppingCriteria):
                    def __call__(self, input_ids, scores, **kwargs):
                        return cancel.is_set()

                stats.start(engine=True)
                pipeline = service_metrics.measure_hf_forward(
                    llm.pipeline, stats.native, stream_stats=stats, cancel=cancel,
                )
                pipeline(
                    prompt_text,
                    streamer=streamer,
                    stopping_criteria=StoppingCriteriaList([Cancelled()]),
                    max_new_tokens=config.MAX_TOKENS,
                    return_full_text=False,
                )
        finally:
            _generation_lock.release()
    except Exception as exc:
        errors.append(exc)
    finally:
        # Unblocks the consumer also when generation failed or never started.
        end()


async def stream_answer(prompt_text: str):
    """
    Streams LLM text for a rendered prompt. Generation stops at the next token when the
    consumer goes away (client disconnect), so the next request does not find the
    infer request busy.
    """

    if _is_genai():
        from .openvino_xpu import TextQueue

        streamer = TextQueue()
    else:
        from transformers import TextIteratorStreamer

        streamer = TextIteratorStreamer(
            llm.pipeline.tokenizer, timeout=None, skip_prompt=True, skip_special_tokens=True
        )
    stats = metrics.GenerationStats(service_metrics.native_generation())
    if not _is_genai():
        _count_steps(streamer, stats)
    cancel = threading.Event()
    errors: list = []
    threading.Thread(
        target=_generate, args=(prompt_text, streamer, cancel, errors, stats), daemon=True
    ).start()
    try:
        while True:
            # Abandoned on cancellation (client disconnect); streamer.end() unblocks the thread.
            chunk = await anyio.to_thread.run_sync(next, streamer, None, abandon_on_cancel=True)
            if chunk is None:
                break
            yield chunk
    finally:
        cancel.set()

    if errors:
        raise errors[0]
    stats.record()


async def process_query_with_sources(query: str = ""):
    """
    Streams an `event: sources` frame first, then the answer with labelled context.

    Yields:
        str: SSE frames. The first frame is `event: sources` with `{"sources": [...]}`
        as JSON data; token frames use standard multi-line `data:` encoding.
    """

    retrieval_q = await run_in_threadpool(retrieval_query, query)
    docs = await run_in_threadpool(retrieve_documents, retrieval_q)
    docs = await run_in_threadpool(fit_documents, docs, query)
    yield f"event: sources\ndata: {json.dumps({'sources': build_sources(docs)})}\n\n"

    inputs = {"context": format_labelled_context(docs), "question": query}
    callback = None
    if hasattr(llm, "pipeline") or _is_genai():
        # Same text as `prompt | llm` sends (ChatPromptValue.to_string()).
        chunks = stream_answer(prompt.invoke(inputs).to_string())
    else:
        callback = metrics.GenerationCallback(_tokenizer())
        chunks = build_answer_chain().astream(inputs, config={"callbacks": [callback]})

    # Closes the inner generator (and cancels generation) as soon as the client goes away.
    async with contextlib.aclosing(chunks):
        async for chunk in chunks:
            frame = sse_data(chunk)
            if frame:
                yield frame
    if callback is not None:
        metrics.record_later(callback.record)


def index_fingerprint() -> dict:
    """
    Settings a saved index depends on. The embedding device is left out on purpose:
    CPU, GPU and NPU produce interchangeable vectors for the same model.
    """

    return {
        "schema": INDEX_SCHEMA,
        "embedding_model_id": config.EMBEDDING_MODEL_ID,
        "embedding_pooling": config.EMBEDDING_POOLING,
        "embedding_query_prefix": config.EMBEDDING_QUERY_PREFIX,
        "embedding_document_prefix": config.EMBEDDING_DOCUMENT_PREFIX,
        "embedding_inference_precision": config.EMBEDDING_INFERENCE_PRECISION,
        "chunk_size": CHUNK_SIZE,
        "chunk_overlap": CHUNK_OVERLAP,
    }


def _write_atomic(path: str, data: bytes) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def save_index() -> None:
    """Saves the vectorstore to INDEX_DIR; a no-op when INDEX_DIR is not set."""

    if not config.INDEX_DIR or vectorstore is None:
        return

    with service_metrics.stage("index_save"):
        os.makedirs(config.INDEX_DIR, exist_ok=True)
        if not vectorstore.docstore._dict:
            # Restart with no index, as without INDEX_DIR, rather than an empty one.
            _remove(os.path.join(config.INDEX_DIR, FINGERPRINT_FILE))
            _remove(os.path.join(config.INDEX_DIR, INDEX_FILE))
            return
        # Index first: a crash before the fingerprint is written leaves an index that is dropped at load.
        _write_atomic(os.path.join(config.INDEX_DIR, INDEX_FILE), vectorstore.serialize_to_bytes())
        _write_atomic(
            os.path.join(config.INDEX_DIR, FINGERPRINT_FILE),
            json.dumps(index_fingerprint(), sort_keys=True).encode(),
        )


def load_index() -> None:
    """
    Loads the vectorstore saved in INDEX_DIR. A missing, unreadable or stale index
    (different fingerprint) is removed and the vectorstore starts empty.
    """

    global vectorstore

    if not config.INDEX_DIR:
        return

    index_path = os.path.join(config.INDEX_DIR, INDEX_FILE)
    fingerprint_path = os.path.join(config.INDEX_DIR, FINGERPRINT_FILE)
    if not os.path.isfile(index_path):
        return

    try:
        with open(fingerprint_path, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = None

    if saved == index_fingerprint():
        try:
            with open(index_path, "rb") as f:
                # INDEX_DIR is written only by this service.
                vectorstore = FAISS.deserialize_from_bytes(
                    f.read(), embedding, allow_dangerous_deserialization=True
                )
            logger.info(f"Loaded FAISS index from {index_path} ({len(vectorstore.docstore._dict)} chunks).")
            return
        except Exception:
            logger.exception(f"Could not load FAISS index from {index_path}; starting empty.")
    else:
        logger.info("Saved FAISS index was built with other embedding or chunking settings; starting empty.")

    _remove(fingerprint_path)
    _remove(index_path)


def create_faiss_vectordb(file_path: str = "", chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP):
    """
    Creates a FAISS vector database from a document file.
    This function loads a document from the specified file path, splits it into chunks,
    creates embeddings for the chunks, and stores them in a FAISS vector database. If a
    global vectorstore already exists, it merges the new embeddings into the existing
    vectorstore.

    Args:
        file_path (str): The path to the document file. Defaults to an empty string.
        chunk_size (int): The size of each chunk in characters. Defaults to 1000.
        chunk_overlap (int): The number of overlapping characters between chunks. Defaults to 200.

    Returns:
        bool: True if the vector database was created successfully.
    """

    global vectorstore
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )

    # Load the document from the /tmp path and create embedding
    with service_metrics.stage("extract"):
        docs = load_file_document(file_path)
    splits = text_splitter.split_documents(docs)

    if not splits:
        logger.error("No text data from the document.")
        return False

    with service_metrics.stage("embed_index_build"):
        doc_embedding = FAISS.from_documents(documents=splits, embedding=embedding)
    if vectorstore == None:
        vectorstore = doc_embedding
    else:
        vectorstore.merge_from(doc_embedding)

    # The in-memory index has changed even if optional persistence now fails.
    service_metrics.indexed(len(splits))
    save_index()

    return True


def get_document_from_vectordb():
    """
    Retrieve document names from the vector database.
    This function accesses the global `vectorstore` object, extracts document
    metadata, and returns a list of document names.

    Returns:
        []: Return empty list if the `vectorstore` is None.
        list: A list of document names extracted from the vector database.
    """

    global vectorstore

    if vectorstore is None:
        return []

    vstore = vectorstore.docstore._dict

    docs = {vstore[key].metadata["source"].split("/")[-1] for key in vstore.keys()}

    return list(docs)


def delete_embedding_from_vectordb(document: str = "", delete_all: bool = False):
    """
    Deletes embeddings from the vector database.

    Args:
        document (str): The name of the document whose embeddings are to be deleted. If empty, no specific document is targeted.
        delete_all (bool): If True, all embeddings in the vector database will be deleted. If False, only embeddings related to the specified document will be deleted.

    Returns:
        bool: True if the deletion process completes successfully.
    """

    global vectorstore

    if vectorstore is None:
        return False

    vstore = vectorstore.docstore._dict

    # Check if the vector store has any documents
    if not vstore:
        return False

    data_rows = []

    for key in vstore.keys():
        doc_name = vstore[key].metadata["source"].split("/")[-1]
        content = vstore[key].page_content
        data_rows.append(
            {
                "chunk_id": key,
                "document": doc_name,
                "content": content,
            }
        )

    vectordf = pd.DataFrame(data_rows)

    if delete_all:
        # delete all the embeddings in vectorstore
        chunk_list = vectordf["chunk_id"].tolist()
    else:
        # delete the specified document embeddings in vectorstore
        chunk_list = vectordf.loc[vectordf["document"] == document]["chunk_id"].tolist()

    # If no chunks are found for deletion, return False
    if not chunk_list:
        return False

    vectorstore.delete(chunk_list)
    save_index()

    return True


if os.getenv("RUN_TEST", "").lower() != "true":
    load_index()
