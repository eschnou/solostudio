"""Assembling one model response from streamed chunks.

`RoundAccumulator.feed(chunk)` returns the deltas to forward to the UI right
away (`("thinking", s)` / `("text", s)`) and accumulates tool calls by index.
Prose is filtered on the fly: `<think>…</think>` that leaks into the content is
routed to thinking, and tool calls the model wrote as text (`<tool_call>{…}</tool_call>`)
are captured instead of shown, then parsed into real tool calls.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .llm import Chunk


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text as streamed


_TAGS = {"<think>": "think", "<tool_call>": "tool"}
_CLOSE = {"think": "</think>", "tool": "</tool_call>"}


class _ContentFilter:
    def __init__(self) -> None:
        self.mode = "text"  # text | think | tool
        self.buf = ""
        self.captured: list[str] = []
        self._tool_buf = ""

    def feed(self, s: str) -> list[tuple[str, str]]:
        self.buf += s
        out: list[tuple[str, str]] = []
        while self.buf:
            if self.mode == "text":
                i = self.buf.find("<")
                if i == -1:
                    out.append(("text", self.buf))
                    self.buf = ""
                    break
                if i:
                    out.append(("text", self.buf[:i]))
                    self.buf = self.buf[i:]
                tag = next((t for t in _TAGS if self.buf.startswith(t)), None)
                if tag:
                    self.mode = _TAGS[tag]
                    self.buf = self.buf[len(tag):]
                    continue
                if any(t.startswith(self.buf) for t in _TAGS):
                    break  # could become a tag: wait for more
                out.append(("text", "<"))
                self.buf = self.buf[1:]
            else:
                close = _CLOSE[self.mode]
                i = self.buf.find(close)
                if i == -1:
                    # keep a tail that could be the start of the closing tag
                    keep = next((k for k in range(len(close) - 1, 0, -1) if self.buf.endswith(close[:k])), 0)
                    body, self.buf = (self.buf[:-keep], self.buf[-keep:]) if keep else (self.buf, "")
                    self._emit_body(body, out)
                    break
                self._emit_body(self.buf[:i], out)
                self.buf = self.buf[i + len(close):]
                if self.mode == "tool":
                    self.captured.append(self._tool_buf)
                    self._tool_buf = ""
                self.mode = "text"
        return out

    def _emit_body(self, body: str, out: list[tuple[str, str]]) -> None:
        if not body:
            return
        if self.mode == "think":
            out.append(("thinking", body))
        else:
            self._tool_buf += body

    def flush(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if self.mode == "text" and self.buf:
            out.append(("text", self.buf))
        elif self.mode == "think" and self.buf:
            out.append(("thinking", self.buf))
        elif self.mode == "tool":
            self._tool_buf += self.buf
            if self._tool_buf.strip():
                self.captured.append(self._tool_buf)
        self.buf = ""
        self._tool_buf = ""
        return out


ABORTED = ("cancelled", "error", "abort", "aborted")


@dataclass
class RoundAccumulator:
    text: str = ""
    thinking: str = ""
    finish_reason: str | None = None
    usage: dict[str, int] | None = None
    aborted: bool = False
    _pending: str = ""
    _calls: dict[int, dict] = field(default_factory=dict)
    _filter: _ContentFilter = field(default_factory=_ContentFilter)

    def feed(self, chunk: Chunk) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if chunk.usage:
            self.usage = chunk.usage
        if chunk.finish_reason in ABORTED:
            # The server gave up mid-answer and may flush half-written tool markup as
            # content in the chunk just before this one: never show it.
            self.aborted = True
            self._pending = ""
        if self._pending:
            out.extend(self._filter.feed(self._pending))
            self._pending = ""
        if chunk.reasoning:
            out.append(("thinking", chunk.reasoning))
        if chunk.content and not self.aborted:
            # Content is released one chunk late so an abort can still retract it.
            if chunk.finish_reason:
                out.extend(self._filter.feed(chunk.content))
            else:
                self._pending = chunk.content
        for d in chunk.tool_calls:
            entry = self._calls.setdefault(d.index, {"id": None, "name": "", "arguments": ""})
            if d.id:
                entry["id"] = d.id
            # Most servers send the name once; some repeat it on every delta.
            if d.name and d.name != entry["name"]:
                entry["name"] += d.name
            if d.arguments:
                entry["arguments"] += d.arguments
        if chunk.finish_reason:
            self.finish_reason = chunk.finish_reason
        return self._record(out)

    def finish(self) -> list[tuple[str, str]]:
        if self.aborted:
            self._filter = _ContentFilter()
            self._calls.clear()
            self.text = ""
            return []
        out = self._filter.feed(self._pending) if self._pending else []
        self._pending = ""
        return self._record(out + self._filter.flush())

    def _record(self, out: list[tuple[str, str]]) -> list[tuple[str, str]]:
        merged: list[tuple[str, str]] = []
        for kind, s in out:
            if not s:
                continue
            if kind == "text":
                self.text += s
            else:
                self.thinking += s
            if merged and merged[-1][0] == kind:
                merged[-1] = (kind, merged[-1][1] + s)
            else:
                merged.append((kind, s))
        return merged

    def tool_calls(self, known_tools: set[str], round_no: int = 0) -> list[ToolCall]:
        calls = [
            ToolCall(id=e["id"] or f"call_{round_no}_{i}", name=e["name"].strip(), arguments=e["arguments"])
            for i, e in sorted(self._calls.items())
            if e["name"].strip()
        ]
        if calls:
            return calls
        # The model wrote its tool calls as text instead of using the API.
        for i, blob in enumerate(self._filter.captured):
            call = _parse_text_call(blob, known_tools)
            if call:
                calls.append(ToolCall(id=f"call_{round_no}_t{i}", name=call[0], arguments=call[1]))
        if not calls:
            calls = [
                ToolCall(id=f"call_{round_no}_j{i}", name=n, arguments=a)
                for i, (n, a) in enumerate(_bare_json_calls(self.text, known_tools))
            ]
            if calls:
                self.text = ""
        return calls


def _parse_text_call(blob: str, known_tools: set[str]) -> tuple[str, str] | None:
    blob = blob.strip()
    try:
        obj = json.loads(blob)
    except json.JSONDecodeError:
        obj = None
    if isinstance(obj, dict) and obj.get("name") in known_tools:
        args = obj.get("arguments", obj.get("parameters", {}))
        return obj["name"], args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
    # Qwen XML flavour: <function=name><parameter=key>value</parameter></function>
    m = re.search(r"<function=([\w.-]+)>(.*?)(?:</function>|$)", blob, re.DOTALL)
    if m and m.group(1) in known_tools:
        params = {}
        for pm in re.finditer(r"<parameter=([\w.-]+)>\s*(.*?)\s*</parameter>", m.group(2), re.DOTALL):
            value = pm.group(2)
            try:
                params[pm.group(1)] = json.loads(value)
            except json.JSONDecodeError:
                params[pm.group(1)] = value
        return m.group(1), json.dumps(params, ensure_ascii=False)
    return None


def _bare_json_calls(text: str, known_tools: set[str]) -> list[tuple[str, str]]:
    """A reply that is nothing but `{"name": "<tool>", "arguments": {...}}` (possibly fenced)."""
    t = text.strip()
    m = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", t, re.DOTALL)
    if m:
        t = m.group(1)
    if not t.startswith(("{", "[")):
        return []
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        return []
    items = obj if isinstance(obj, list) else [obj]
    out = []
    for item in items:
        if not (isinstance(item, dict) and item.get("name") in known_tools):
            return []
        args = item.get("arguments", item.get("parameters", {}))
        out.append((item["name"], args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)))
    return out
