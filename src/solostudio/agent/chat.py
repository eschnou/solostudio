"""One assistant turn: model → tools → model … until it answers, streamed as events.

Events (see "Chat stream" in docs/ARCHITECTURE.md):
    start    {message}                      the stored user message
    thinking {delta}                        model reasoning
    text     {delta}                        assistant prose
    tool     {id, name, args, status: "running"} then {id, name, status: "ok"|"error", summary}
    done     {message}                      the stored assistant message
    error    {message}                      terminal; the partial assistant message is stored with `error`
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ..actions import StudioActions
from ..config import Settings
from ..models import new_id
from . import llm as llm_mod
from .context import conversation, focus_note
from .jsonrepair import ArgsError, parse_args
from .llm import LLM, LLMError, OpenAILLM, RequestOptions
from .prompt import system_prompt
from .stream import RoundAccumulator
from .tools import ToolBox, ToolOutcome, all_tools

log = logging.getLogger("solostudio.agent")

_FAKE_NOTE = re.compile(r"\s*\[(system note|tools used|tool calls?)\b", re.IGNORECASE)

CHAT_FILE = "chat.jsonl"
MAX_ROUNDS = 8
# Reasoning effort per request. The first draft benefits from a little planning;
# edits stay snappy. Override both with SOLOSTUDIO_LLM_REASONING=none|low|medium|high.
FIRST_DRAFT_EFFORT = "low"
EDIT_EFFORT = "low"
# Output budget. The server reserves memory for the longest possible answer before it
# starts, so a smaller cap is admitted more easily while a render holds the GPU. A
# 12-shot write_storyboard call is ~3k tokens.
EDIT_MAX_TOKENS = 6144
# The server aborts an answer when memory runs short (e.g. while a video render
# holds the GPU); waiting a little and asking again usually succeeds.
ABORT_RETRY_DELAYS_S = (3.0, 10.0, 25.0)


def make_llm(settings: Settings) -> LLM:
    """Factory (tests monkeypatch this to inject a scripted model)."""
    return OpenAILLM(settings)


# ───────────────────────────── history ─────────────────────────────


def _chat_path(project_dir: Path) -> Path:
    return Path(project_dir) / CHAT_FILE


def load_history(project_dir: Path) -> list[dict]:
    path = _chat_path(project_dir)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(msg, dict) and msg.get("role") in ("user", "assistant"):
            out.append(msg)
    return out


def clear_history(project_dir: Path) -> None:
    _chat_path(project_dir).unlink(missing_ok=True)


def _append(project_dir: Path, msg: dict) -> None:
    path = _chat_path(project_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(msg, ensure_ascii=False) + "\n")


async def llm_health(settings: Settings) -> dict:
    try:
        return await llm_mod.health(settings)
    except Exception as e:  # noqa: BLE001 - health must never raise
        return {"ok": False, "detail": str(e), "model": settings.llm.model, "base_url": settings.llm.base_url,
                "vision": False}


# ───────────────────────────── the turn ─────────────────────────────


class _TurnState:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.thinking = ""
        self.tools: list[dict] = []
        self.persisted = False
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.rounds = 0
        self.sep_pending = False
        self.partial = ""  # prose of the round in progress (kept if the turn is cancelled)

    @property
    def text(self) -> str:
        return "\n\n".join(t.strip() for t in [*self.texts, self.partial] if t.strip())


def _effort(first_draft: bool) -> str | None:
    env = os.environ.get("SOLOSTUDIO_LLM_REASONING")
    if env:
        return None if env == "default" else env
    return FIRST_DRAFT_EFFORT if first_draft else EDIT_EFFORT


async def run_turn(
    studio: StudioActions, settings: Settings, project_id: str, message: str, focus: dict | None = None
) -> AsyncIterator[dict]:
    project_dir = studio.project_dir(project_id)
    history = load_history(project_dir)
    user_msg = {"id": new_id("m"), "role": "user", "text": message, "created_at": time.time()}
    _append(project_dir, user_msg)
    yield {"event": "start", "data": {"message": user_msg}}

    state = _TurnState()
    started = time.monotonic()

    def persist(error: str | None = None) -> dict:
        msg: dict[str, Any] = {"id": new_id("m"), "role": "assistant", "text": state.text, "created_at": time.time()}
        if state.thinking.strip():
            msg["thinking"] = state.thinking.strip()
        if state.tools:
            msg["tools"] = state.tools
        if error:
            msg["error"] = error
        if not state.persisted:
            state.persisted = True
            _append(project_dir, msg)
        return msg

    try:
        async for ev in _loop(studio, settings, project_id, message, focus, history, state):
            yield ev
        msg = persist()
        elapsed = time.monotonic() - started
        log.info(
            "turn done: %d rounds, %d tools, %.1fs, prompt %d tok, completion %d tok (%.0f tok/s overall)",
            state.rounds, len(state.tools), elapsed, state.prompt_tokens, state.completion_tokens,
            state.completion_tokens / elapsed if elapsed else 0,
        )
        yield {"event": "done", "data": {"message": msg}}
    except LLMError as e:
        persist(error=str(e))
        yield {"event": "error", "data": {"message": str(e)}}
    except (asyncio.CancelledError, GeneratorExit):
        persist(error="stopped")
        raise
    except Exception as e:
        log.exception("assistant turn failed")
        text = f"The assistant failed: {type(e).__name__}: {e}"
        persist(error=text)
        yield {"event": "error", "data": {"message": text}}


async def _loop(
    studio: StudioActions,
    settings: Settings,
    project_id: str,
    message: str,
    focus: dict | None,
    history: list[dict],
    state: _TurnState,
) -> AsyncIterator[dict]:
    llm = make_llm(settings)
    view = studio.view(project_id)
    first_draft = not view.film.storyboard.shots
    tools = all_tools()
    toolbox = ToolBox(studio, project_id)
    known = toolbox.names

    messages: list[dict] = [{"role": "system", "content": system_prompt(view, focus)}]
    messages += conversation(history, message)
    selected = focus_note(view, focus)
    if selected:
        # Repeated next to the request: recency beats the system prompt for "this shot".
        messages[-1]["content"] = f"{selected}\n\n{messages[-1]['content']}"

    options = RequestOptions(
        reasoning_effort=_effort(first_draft),
        max_tokens=settings.llm.max_tokens if first_draft else min(settings.llm.max_tokens, EDIT_MAX_TOKENS),
        temperature=settings.llm.temperature,
    )
    nudged = False
    fake_fixed = False
    retry_delays = list(ABORT_RETRY_DELAYS_S)
    round_no = 0
    while round_no < MAX_ROUNDS:
        state.rounds = round_no + 1
        last = round_no == MAX_ROUNDS - 1
        options.tool_choice = "none" if last or (nudged and state.tools) else None
        state.sep_pending = bool(state.text)
        state.partial = ""
        acc = RoundAccumulator()
        async for chunk in llm.stream(messages, tools, options):
            for ev in _deltas(acc.feed(chunk), state):
                yield ev
        for ev in _deltas(acc.finish(), state):
            yield ev
        state.partial = ""
        if acc.usage:
            state.prompt_tokens += acc.usage.get("prompt_tokens", 0)
            state.completion_tokens += acc.usage.get("completion_tokens", 0)
        if acc.aborted:
            # The server stopped the answer (seen under memory pressure while a render runs).
            if not retry_delays:
                raise LLMError("The local model stopped mid-answer repeatedly (it may be short of memory while a "
                               "render is running). Try again in a moment.")
            log.warning("model answer aborted by the server (%s); retrying the round", acc.finish_reason)
            # Take back what the aborted answer already streamed: the retry writes it again.
            yield {"event": "text", "data": {"replace": state.text}}
            await asyncio.sleep(retry_delays.pop(0))
            continue

        round_no += 1
        calls = [] if last else acc.tool_calls(known, round_no)
        if acc.text.strip():
            state.texts.append(acc.text)

        if not calls and not fake_fixed and _FAKE_NOTE.match(acc.text):
            # The model narrated tool use instead of calling tools: nothing was applied.
            fake_fixed = True
            state.texts.pop()
            messages.append({"role": "assistant", "content": acc.text})
            messages.append({"role": "user", "content": "[system note: you wrote a note instead of calling tools, so "
                             "nothing was changed. Make the change now with real tool calls, then reply briefly.]"})
            continue
        if not calls:
            if state.text or nudged:
                if not state.text:
                    state.texts.append(_fallback_text(state))
                    yield {"event": "text", "data": {"delta": state.texts[-1]}}
                return
            # Empty answer: ask once more for a short reply.
            nudged = True
            if acc.thinking.strip() or acc.text:
                messages.append({"role": "assistant", "content": acc.text or "…"})
            messages.append({"role": "user", "content": "(Reply to me briefly now.)"})
            continue

        truncated = acc.finish_reason == "length"
        assistant_calls: list[dict] = []
        images: list[tuple[str, str]] = []
        parsed_args: list[dict | None] = []
        for call in calls:
            try:
                args = None if truncated else parse_args(call.arguments)
            except ArgsError:
                args = None
            parsed_args.append(args)
            assistant_calls.append({
                "id": call.id, "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(args if args is not None else {},
                                                                         ensure_ascii=False)},
            })
        messages.append({"role": "assistant", "content": acc.text or None, "tool_calls": assistant_calls})

        for call, args in zip(calls, parsed_args):
            shown_args = args if args is not None else {"_raw": call.arguments[:500]}
            yield {"event": "tool", "data": {"id": call.id, "name": call.name, "args": shown_args, "status": "running"}}
            if truncated:
                outcome = ToolOutcome(
                    False, "Output was cut off before the call was complete",
                    "Error: your response hit the output limit before this call's arguments were complete, so "
                    "nothing was applied. Make the call again with more concise text (or split the work across "
                    "several smaller calls).")
            elif args is None:
                try:
                    parse_args(call.arguments)
                    detail = "invalid arguments"
                except ArgsError as e:
                    detail = str(e)
                outcome = ToolOutcome(False, f"Malformed arguments: {detail}",
                                      f"Error: {detail} Nothing was applied; call {call.name} again with a valid "
                                      "JSON object.")
            else:
                outcome = await toolbox.run(call.name, args)
            record = {"id": call.id, "name": call.name, "args": shown_args, "ok": outcome.ok,
                      "summary": outcome.summary}
            state.tools.append(record)
            yield {"event": "tool", "data": {"id": call.id, "name": call.name,
                                             "status": "ok" if outcome.ok else "error", "summary": outcome.summary}}
            images.extend(outcome.images)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": outcome.content})
        if images:
            # This server reads images in user-role content parts; attach them after the tool results.
            parts: list[dict] = [{"type": "text", "text": "Images returned by look_at:"}]
            for caption, url in images:
                parts.append({"type": "text", "text": caption})
                parts.append({"type": "image_url", "image_url": {"url": url}})
            messages.append({"role": "user", "content": parts})
    # Round cap reached without a final answer (the last round forbids tools).
    if not state.text:
        state.texts.append(_fallback_text(state))
        yield {"event": "text", "data": {"delta": state.texts[-1]}}


def _deltas(pairs: list[tuple[str, str]], state: _TurnState) -> list[dict]:
    out = []
    for kind, delta in pairs:
        if kind == "thinking":
            state.thinking += delta
            out.append({"event": "thinking", "data": {"delta": delta}})
        else:
            if state.sep_pending:
                state.sep_pending = False
                delta = "\n\n" + delta.lstrip()
            state.partial += delta
            out.append({"event": "text", "data": {"delta": delta}})
    return out


def _fallback_text(state: _TurnState) -> str:
    ok = [t["summary"] for t in state.tools if t["ok"]]
    if not ok:
        return "I couldn't complete that. Could you rephrase?"
    return "Done: " + "; ".join(ok[:6]) + ("…" if len(ok) > 6 else "") + "."
