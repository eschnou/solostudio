"""Lenient parsing of tool-call arguments.

Local models occasionally emit almost-JSON: code fences, trailing commas, Python
literals, single quotes, an unclosed brace when the output was cut short, or
trailing chatter after the object. `parse_args` fixes what it safely can and
raises `ArgsError` (with a message written for the model) otherwise.
"""

from __future__ import annotations

import json
import re
from typing import Any


class ArgsError(ValueError):
    pass


_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


def parse_args(raw: str | dict | None) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        value = _repair(text)
    if isinstance(value, str):
        # Double-encoded: "{\"a\": 1}"
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            pass
    if not isinstance(value, dict):
        raise ArgsError(f"Arguments must be a JSON object, got {type(value).__name__}.")
    return value


def _repair(text: str) -> Any:
    m = _FENCE.match(text)
    if m:
        text = m.group(1)
    # Keep from the first { to the matching end (drops leading/trailing chatter).
    start = text.find("{")
    if start == -1:
        raise ArgsError("Arguments are not a JSON object.")
    text = text[start:]
    candidates = [text]
    end = _matching_end(text)
    if end is not None:
        candidates.insert(0, text[: end + 1])
    last_err: Exception | None = None
    for cand in candidates:
        for fixed in _variants(cand):
            try:
                return json.loads(fixed)
            except json.JSONDecodeError as e:
                last_err = e
    raise ArgsError(f"Arguments are not valid JSON ({last_err}).")


def _variants(text: str):
    yield text
    t = _strip_trailing_commas(text)
    yield t
    t = _python_literals(t)
    yield t
    if "'" in t and '"' not in t:
        yield t.replace("'", '"')
    yield _close_open(t)
    yield _close_open(_strip_trailing_commas(_close_open(t)))


def _strip_trailing_commas(text: str) -> str:
    return re.sub(r",\s*([}\]])", r"\1", text)


def _python_literals(text: str) -> str:
    out, i, in_str, esc = [], 0, False, False
    while i < len(text):
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        for word, rep in (("True", "true"), ("False", "false"), ("None", "null")):
            if text.startswith(word, i) and not (i and text[i - 1].isalnum()):
                out.append(rep)
                i += len(word)
                break
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _scan(text: str) -> tuple[list[str], bool, int | None]:
    """Returns (open bracket stack, inside a string?, index where depth returned to 0)."""
    stack: list[str] = []
    in_str = esc = False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if stack:
                stack.pop()
            if not stack:
                return stack, in_str, i
    return stack, in_str, None


def _matching_end(text: str) -> int | None:
    return _scan(text)[2]


def _close_open(text: str) -> str:
    """Close an object that was cut off (unterminated string, open brackets)."""
    stack, in_str, end = _scan(text)
    if end is not None:
        return text
    out = text
    if in_str:
        out += '"'
    out = re.sub(r",\s*$", "", out.rstrip())
    out = re.sub(r':\s*$', ": null", out)
    for opener in reversed(stack):
        out += "}" if opener == "{" else "]"
    return out
