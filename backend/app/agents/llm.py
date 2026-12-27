import logging
import time
from typing import Any, Dict, Optional, Tuple, Type, TypeVar

from pydantic import BaseModel

from app.config import Config, MODEL_PRICING_PER_1M

logger = logging.getLogger("sentinelops.llm")
T = TypeVar("T", bound=BaseModel)


def estimate_cost_usd(model: Optional[str], input_tokens: int, output_tokens: int) -> float:
    if not model or (input_tokens == 0 and output_tokens == 0):
        return 0.0
    pricing = MODEL_PRICING_PER_1M.get(model)
    if not pricing:
        return 0.0
    in_price, out_price = pricing
    return round((input_tokens / 1_000_000.0) * in_price + (output_tokens / 1_000_000.0) * out_price, 8)


def extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
        return "\n".join(parts)
    return str(content)


def extract_usage(raw_message: Any) -> Tuple[int, int]:
    """Extract (input_tokens, output_tokens) from LangChain AIMessage usage_metadata."""
    if raw_message is None:
        return 0, 0
    usage = getattr(raw_message, "usage_metadata", None)
    if isinstance(usage, dict):
        return int(usage.get("input_tokens", 0) or 0), int(usage.get("output_tokens", 0) or 0)
    resp_meta = getattr(raw_message, "response_metadata", None)
    if isinstance(resp_meta, dict):
        token_usage = resp_meta.get("token_usage") or resp_meta.get("usage")
        if isinstance(token_usage, dict):
            in_tok = token_usage.get("prompt_tokens") or token_usage.get("input_tokens") or 0
            out_tok = token_usage.get("completion_tokens") or token_usage.get("output_tokens") or 0
            return int(in_tok), int(out_tok)
    return 0, 0


def get_llm_client() -> Tuple[Optional[Any], Optional[str]]:
    """Return (async-capable LangChain chat client, model_name), or (None, None)."""
    provider = Config.LLM_PROVIDER
    if provider == "none":
        return None, None

    def _try_gemini() -> Tuple[Optional[Any], Optional[str]]:
        if not Config.GEMINI_API_KEY:
            return None, None
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            model = Config.GEMINI_MODEL
            return (
                ChatGoogleGenerativeAI(
                    model=model,
                    temperature=0.1,
                    google_api_key=Config.GEMINI_API_KEY,
                    timeout=Config.LLM_TIMEOUT_SECONDS,
                    max_retries=1,
                ),
                model,
            )
        except Exception as exc:
            logger.warning("Failed to initialize Gemini client: %s", exc)
            return None, None

    def _try_openai() -> Tuple[Optional[Any], Optional[str]]:
        if not Config.OPENAI_API_KEY:
            return None, None
        try:
            from langchain_openai import ChatOpenAI

            model = Config.OPENAI_MODEL
            return (
                ChatOpenAI(
                    model=model,
                    temperature=0.1,
                    api_key=Config.OPENAI_API_KEY,
                    timeout=Config.LLM_TIMEOUT_SECONDS,
                    max_retries=1,
                ),
                model,
            )
        except Exception as exc:
            logger.warning("Failed to initialize OpenAI client: %s", exc)
            return None, None

    if provider == "gemini":
        return _try_gemini()
    if provider == "openai":
        return _try_openai()

    client, model = _try_gemini()
    if client:
        return client, model
    return _try_openai()


def get_embeddings_client() -> Tuple[Optional[Any], Optional[str]]:
    """Return (LangChain embeddings client, model_name), or (None, None)."""
    provider = Config.EMBEDDING_PROVIDER
    if provider == "none" or Config.LLM_PROVIDER == "none":
        return None, None

    def _try_gemini_emb() -> Tuple[Optional[Any], Optional[str]]:
        if not Config.GEMINI_API_KEY:
            return None, None
        try:
            from langchain_google_genai import GoogleGenerativeAIEmbeddings

            model = Config.GEMINI_EMBEDDING_MODEL
            return (
                GoogleGenerativeAIEmbeddings(
                    model=model,
                    google_api_key=Config.GEMINI_API_KEY,
                ),
                model,
            )
        except Exception as exc:
            logger.warning("Failed to initialize Gemini embeddings: %s", exc)
            return None, None

    def _try_openai_emb() -> Tuple[Optional[Any], Optional[str]]:
        if not Config.OPENAI_API_KEY:
            return None, None
        try:
            from langchain_openai import OpenAIEmbeddings

            model = Config.OPENAI_EMBEDDING_MODEL
            return (
                OpenAIEmbeddings(
                    model=model,
                    api_key=Config.OPENAI_API_KEY,
                ),
                model,
            )
        except Exception as exc:
            logger.warning("Failed to initialize OpenAI embeddings: %s", exc)
            return None, None

    if provider == "gemini":
        return _try_gemini_emb()
    if provider == "openai":
        return _try_openai_emb()

    client, model = _try_gemini_emb()
    if client:
        return client, model
    return _try_openai_emb()


async def ainvoke_structured(
    node_name: str,
    schema: Type[T],
    prompt: str,
) -> Tuple[Optional[T], Dict[str, Any]]:
    """Execute an async structured-output LLM call with real latency/token/cost telemetry.

    Returns (parsed_schema_or_none, telemetry_dict). Never raises on LLM failure so
    callers can degrade gracefully and explicitly record the error in telemetry.
    """
    llm, model_name = get_llm_client()
    started = time.perf_counter()

    if llm is None:
        return None, {
            "node_name": node_name,
            "mode": "fallback",
            "model": None,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "input_tokens": 0,
            "output_tokens": 0,
            "est_cost_usd": 0.0,
            "status": "ok",
            "error": None,
        }

    try:
        structured = llm.with_structured_output(schema, include_raw=True)
        result = await structured.ainvoke(prompt)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        raw_msg = None
        parsed: Optional[T] = None
        parsing_error = None
        if isinstance(result, dict):
            raw_msg = result.get("raw")
            parsed = result.get("parsed")
            parsing_error = result.get("parsing_error")
        elif isinstance(result, schema):
            parsed = result

        in_tokens, out_tokens = extract_usage(raw_msg)
        cost = estimate_cost_usd(model_name, in_tokens, out_tokens)

        if parsing_error or parsed is None:
            err_str = str(parsing_error or "Structured output returned empty payload")
            logger.warning("[%s] structured parse error: %s", node_name, err_str)
            return None, {
                "node_name": node_name,
                "mode": "fallback",
                "model": model_name,
                "latency_ms": latency_ms,
                "input_tokens": in_tokens,
                "output_tokens": out_tokens,
                "est_cost_usd": cost,
                "status": "error",
                "error": err_str[:300],
            }

        return parsed, {
            "node_name": node_name,
            "mode": "llm",
            "model": model_name,
            "latency_ms": latency_ms,
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "est_cost_usd": cost,
            "status": "ok",
            "error": None,
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        logger.warning("[%s] async LLM call failed: %s", node_name, exc)
        return None, {
            "node_name": node_name,
            "mode": "fallback",
            "model": model_name,
            "latency_ms": latency_ms,
            "input_tokens": 0,
            "output_tokens": 0,
            "est_cost_usd": 0.0,
            "status": "error",
            "error": str(exc)[:300],
        }
