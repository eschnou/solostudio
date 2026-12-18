"""Thin streaming client for the local OpenAI-compatible server.

The rest of the agent consumes `Chunk`s, a normalised form of the streamed
deltas, so it can be driven by a scripted fake in tests (`testing.ScriptedLLM`).
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .. import llmhost
from ..config import Settings

# Long enough in total (≈2 min) to outlast the render that was running when the turn began.
MEMORY_RETRY_DELAYS_S = (5.0, 10.0, 20.0, 30.0, 45.0)


class LLMError(RuntimeError):
    """A failure the user should see, phrased for them."""


@dataclass
class ToolCallDelta:
    index: int
    id: str | None = None
    name: str | None = None
    arguments: str | None = None


@dataclass
class Chunk:
    reasoning: str = ""
    content: str = ""
    tool_calls: list[ToolCallDelta] = field(default_factory=list)
    finish_reason: str | None = None
    usage: dict[str, int] | None = None


@dataclass
class RequestOptions:
    reasoning_effort: str | None = "low"  # none | low | medium | high (None: server default)
    tool_choice: str | None = None  # auto | none | required
    max_tokens: int = 8192
    temperature: float = 0.6


class LLM(Protocol):
    base_url: str

    def stream(
        self, messages: list[dict], tools: list[dict] | None, options: RequestOptions
    ) -> AsyncIterator[Chunk]: ...


# ───────────────────────────── model discovery / health ─────────────────────────────

_models_cache: dict[str, tuple[float, list[dict]]] = {}


async def list_models(base_url: str, api_key: str = "local", timeout: float = 3.0) -> list[dict]:
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.get(base_url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {api_key}"})
        r.raise_for_status()
        data = r.json().get("data") or []
        _models_cache[base_url] = (time.monotonic(), data)
        return data


async def resolve_model(settings: Settings) -> str:
    if settings.llm.model:
        return settings.llm.model
    cached = _models_cache.get(settings.llm.base_url)
    models = cached[1] if cached else None
    if not models:
        try:
            models = await list_models(settings.llm.base_url, settings.llm.api_key)
        except (httpx.HTTPError, ValueError) as e:
            raise LLMError(unreachable_message(settings.llm.base_url)) from e
    if not models:
        raise LLMError(f"The local model server at {settings.llm.base_url} lists no models.")
    return models[0]["id"]


def unreachable_message(base_url: str) -> str:
    return (
        f"The local model server is not reachable at {base_url}. Start it with "
        "`mtplx serve --model Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed` and try again."
    )


_health_cache: dict[tuple[str, int, bool], tuple[float, dict]] = {}
HEALTH_TTL_S = 10.0
_last_vision = True  # what the model said last time it was awake


async def health(settings: Settings) -> dict:
    global _last_vision
    base_url = settings.llm.base_url
    key = (base_url, llmhost.epoch, llmhost.managed(settings))
    hit = _health_cache.get(key)
    if hit and time.monotonic() - hit[0] < HEALTH_TTL_S:
        return dict(hit[1])
    info: dict[str, Any] = {"ok": False, "detail": "", "model": settings.llm.model, "base_url": base_url,
                            "vision": False}
    try:
        models = await list_models(base_url, settings.llm.api_key, timeout=2.0)
        if not models:
            info["detail"] = "Server is up but lists no models"
        else:
            entry = next((m for m in models if m.get("id") == settings.llm.model), None)
            if settings.llm.model and entry is None:
                info["detail"] = f"Model '{settings.llm.model}' is not served (available: " + ", ".join(
                    m.get("id", "?") for m in models) + ")"
            else:
                entry = entry or models[0]
                info["ok"] = True
                info["model"] = entry.get("id")
                info["detail"] = entry.get("display_name") or entry.get("id") or "ready"
                modalities = (entry.get("modalities") or {}).get("input") or []
                info["vision"] = _last_vision = bool(entry.get("supports_vision") or "image" in modalities)
    except Exception as e:  # noqa: BLE001 - health must never raise
        if llmhost.managed(settings) and llmhost.can_start(settings):
            # Not running (stopped to leave its memory to the renders, or not started
            # yet): the app starts it on the next message.
            info.update(ok=True, asleep=True, vision=_last_vision, detail="Asleep: wakes when you chat")
        else:
            info["detail"] = f"Not reachable at {base_url} ({type(e).__name__})"
    _health_cache[key] = (time.monotonic(), info)
    return dict(info)


# ───────────────────────────── OpenAI client ─────────────────────────────


class OpenAILLM:
    def __init__(self, settings: Settings):
        from openai import AsyncOpenAI

        self.settings = settings
        self.base_url = settings.llm.base_url
        self._client = AsyncOpenAI(
            base_url=settings.llm.base_url,
            api_key=settings.llm.api_key or "local",
            timeout=settings.llm.request_timeout_s,
            max_retries=0,
        )
        self._model: str | None = None
        # Seconds without any streamed token before we give up on a request.
        self.idle_timeout_s = float(os.environ.get("SOLOSTUDIO_LLM_IDLE_TIMEOUT", "180"))
        # Debug: SOLOSTUDIO_LLM_TRACE=/path/file.jsonl appends every raw streamed chunk.
        trace = os.environ.get("SOLOSTUDIO_LLM_TRACE")
        self._trace = open(trace, "a", encoding="utf-8") if trace else None  # noqa: SIM115 - lives with the client

    async def stream(
        self, messages: list[dict], tools: list[dict] | None, options: RequestOptions
    ) -> AsyncIterator[Chunk]:
        import openai

        if self._model is None:
            self._model = await resolve_model(self.settings)
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": options.max_tokens,
            "temperature": options.temperature,
        }
        if tools:
            kwargs["tools"] = tools
            if options.tool_choice:
                kwargs["tool_choice"] = options.tool_choice
        if options.reasoning_effort:
            kwargs["reasoning_effort"] = options.reasoning_effort
        delays = list(MEMORY_RETRY_DELAYS_S)
        while True:
            yielded = False
            try:
                stream = await self._client.chat.completions.create(**kwargs)
                iterator = stream.__aiter__()
                while True:
                    try:
                        raw = await asyncio.wait_for(iterator.__anext__(), timeout=self.idle_timeout_s)
                    except StopAsyncIteration:
                        break
                    if self._trace:
                        self._trace.write(raw.model_dump_json(exclude_none=True) + "\n")
                        self._trace.flush()
                    chunk = _normalise(raw)
                    # Heartbeats and role-only chunks do not count: a refusal after them is still retryable.
                    yielded = yielded or bool(chunk.reasoning or chunk.content or chunk.tool_calls)
                    yield chunk
                return
            except TimeoutError as e:
                raise LLMError(
                    f"The local model stopped responding (no output for {self.idle_timeout_s:.0f} s).") from e
            except openai.APIConnectionError as e:
                if isinstance(e, openai.APITimeoutError):
                    raise LLMError(
                        f"The local model did not answer within {self.settings.llm.request_timeout_s:.0f} s."
                    ) from e
                raise LLMError(unreachable_message(self.base_url)) from e
            except openai.APIError as e:
                detail = _error_detail(e)
                if "memory" in detail.lower() and not yielded and delays:
                    # The GPU is shared with renders; memory frees up when a job finishes.
                    await asyncio.sleep(delays.pop(0))
                    continue
                status = getattr(e, "status_code", None)
                if "memory" in detail.lower():
                    raise LLMError(
                        "The local model is out of memory right now (a render may be using the GPU). "
                        f"Try again in a moment. Server said: {detail}") from e
                raise LLMError(
                    f"The local model server returned an error{f' ({status})' if status else ''}: {detail}") from e


def _error_detail(e: Any) -> str:
    try:
        body = getattr(e, "body", None) or e.response.json()
        err = body.get("error", body)
        msg = err.get("message") if isinstance(err, dict) else str(err)
        return str(msg or getattr(e, "message", None) or e)[:400]
    except (AttributeError, TypeError, ValueError):
        return str(e)[:300]


def _normalise(raw: Any) -> Chunk:
    chunk = Chunk()
    usage = getattr(raw, "usage", None)
    if usage:
        chunk.usage = {
            "prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
        }
    if not raw.choices:
        return chunk
    choice = raw.choices[0]
    delta = choice.delta
    extra = getattr(delta, "model_extra", None) or {}
    chunk.reasoning = getattr(delta, "reasoning_content", None) or extra.get("reasoning_content") or extra.get(
        "reasoning") or ""
    chunk.content = delta.content or ""
    for tc in delta.tool_calls or []:
        fn = tc.function
        chunk.tool_calls.append(
            ToolCallDelta(
                index=tc.index if tc.index is not None else 0,
                id=tc.id,
                name=fn.name if fn else None,
                arguments=fn.arguments if fn else None,
            )
        )
    chunk.finish_reason = choice.finish_reason
    return chunk
