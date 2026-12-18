"""Offline tests: tool-argument repair and assembling streamed responses."""

from __future__ import annotations

import pytest

from solostudio.agent.jsonrepair import ArgsError, parse_args
from solostudio.agent.llm import Chunk, ToolCallDelta
from solostudio.agent.stream import RoundAccumulator

KNOWN = {"rename_film", "update_shot", "write_storyboard"}


# ───────────────────────────── JSON repair ─────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"title": "Storm"}', {"title": "Storm"}),
        ("", {}),
        (None, {}),
        ('```json\n{"title": "Storm"}\n```', {"title": "Storm"}),
        ('{"a": 1, "b": [1, 2,],}', {"a": 1, "b": [1, 2]}),
        ('{"force": True, "x": None}', {"force": True, "x": None}),
        ("{'title': 'Storm'}", {"title": "Storm"}),
        ('{"title": "Storm"} and some chatter', {"title": "Storm"}),
        ('Sure: {"title": "Storm"}', {"title": "Storm"}),
        ('"{\\"title\\": \\"Storm\\"}"', {"title": "Storm"}),
        ('{"id": "s_1", "notes": "cut off', {"id": "s_1", "notes": "cut off"}),
        ('{"shots": [{"title": "A"}, {"title": "B"', {"shots": [{"title": "A"}, {"title": "B"}]}),
        ('{"text": "say \\"True\\" here"}', {"text": 'say "True" here'}),
    ],
)
def test_parse_args_repairs(raw, expected):
    assert parse_args(raw) == expected


@pytest.mark.parametrize("raw", ["not json at all", "[1, 2]", "42"])
def test_parse_args_rejects(raw):
    with pytest.raises(ArgsError):
        parse_args(raw)


# ───────────────────────────── stream accumulation ─────────────────────────────


def _feed(acc: RoundAccumulator, chunks: list[Chunk]) -> list[tuple[str, str]]:
    out = []
    for c in chunks:
        out += acc.feed(c)
    out += acc.finish()
    return out


def test_parallel_tool_calls_accumulate_by_index():
    acc = RoundAccumulator()
    chunks = [
        Chunk(tool_calls=[ToolCallDelta(0, id="c0", name="rename_film", arguments="")]),
        Chunk(tool_calls=[ToolCallDelta(0, arguments='{"title":')]),
        Chunk(tool_calls=[ToolCallDelta(1, id="c1", name="update_shot", arguments='{"id": "s_1"')]),
        Chunk(tool_calls=[ToolCallDelta(0, arguments=' "Storm"}')]),
        Chunk(tool_calls=[ToolCallDelta(1, arguments=', "duration_s": 3}')]),
        Chunk(finish_reason="tool_calls"),
        Chunk(usage={"prompt_tokens": 10, "completion_tokens": 5}),
    ]
    _feed(acc, chunks)
    calls = acc.tool_calls(KNOWN)
    assert [(c.id, c.name, c.arguments) for c in calls] == [
        ("c0", "rename_film", '{"title": "Storm"}'),
        ("c1", "update_shot", '{"id": "s_1", "duration_s": 3}'),
    ]
    assert acc.usage == {"prompt_tokens": 10, "completion_tokens": 5}
    assert acc.finish_reason == "tool_calls"


def test_repeated_name_is_not_doubled_and_missing_id_is_generated():
    acc = RoundAccumulator()
    _feed(acc, [
        Chunk(tool_calls=[ToolCallDelta(0, name="rename_film", arguments='{"title"')]),
        Chunk(tool_calls=[ToolCallDelta(0, name="rename_film", arguments=': "X"}')]),
    ])
    (call,) = acc.tool_calls(KNOWN, round_no=3)
    assert call.name == "rename_film"
    assert call.id.startswith("call_3_")


def test_text_and_reasoning_stream_through():
    acc = RoundAccumulator()
    out = _feed(acc, [Chunk(reasoning="hmm "), Chunk(reasoning="ok"), Chunk(content="Hel"), Chunk(content="lo"),
                      Chunk(finish_reason="stop")])
    assert "".join(s for k, s in out if k == "thinking") == "hmm ok"
    assert "".join(s for k, s in out if k == "text") == "Hello"
    assert acc.text == "Hello"
    assert acc.tool_calls(KNOWN) == []


def test_think_tags_in_content_are_routed_to_thinking():
    acc = RoundAccumulator()
    out = _feed(acc, [Chunk(content="<thi"), Chunk(content="nk>plan</th"), Chunk(content="ink>Done."),
                      Chunk(finish_reason="stop")])
    assert "".join(s for k, s in out if k == "thinking") == "plan"
    assert acc.text == "Done."


def test_tool_call_written_as_text_is_captured_not_shown():
    acc = RoundAccumulator()
    out = _feed(acc, [
        Chunk(content="Renaming. <tool_"),
        Chunk(content='call>{"name": "rename_film", "arguments": {"title": "Storm"}}</tool_call>'),
        Chunk(finish_reason="stop"),
    ])
    assert "".join(s for k, s in out if k == "text") == "Renaming. "
    (call,) = acc.tool_calls(KNOWN)
    assert call.name == "rename_film"
    assert parse_args(call.arguments) == {"title": "Storm"}


def test_qwen_xml_tool_call_in_text():
    acc = RoundAccumulator()
    _feed(acc, [
        Chunk(content="<tool_call>\n<function=update_shot>\n<parameter=id>\ns_1\n</parameter>\n"),
        Chunk(content="<parameter=duration_s>\n3\n</parameter>\n</function>\n</tool_call>"),
        Chunk(finish_reason="stop"),
    ])
    (call,) = acc.tool_calls(KNOWN)
    assert call.name == "update_shot"
    assert parse_args(call.arguments) == {"id": "s_1", "duration_s": 3}


def test_bare_json_reply_becomes_a_call():
    acc = RoundAccumulator()
    _feed(acc, [Chunk(content='{"name": "rename_film", "arguments": {"title": "X"}}'), Chunk(finish_reason="stop")])
    (call,) = acc.tool_calls(KNOWN)
    assert call.name == "rename_film"
    assert acc.text == ""


def test_less_than_sign_in_prose_is_kept():
    acc = RoundAccumulator()
    _feed(acc, [Chunk(content="Keep it <5 s and a<b"), Chunk(content="."), Chunk(finish_reason="stop")])
    assert acc.text == "Keep it <5 s and a<b."


def test_aborted_answer_retracts_flushed_markup():
    acc = RoundAccumulator()
    out = []
    out += acc.feed(Chunk(reasoning="planning"))
    out += acc.feed(Chunk(content='\n\nA logline.\n\n[{"title": "Storm", "keyframe_prompt": "Wide'))
    out += acc.feed(Chunk(finish_reason="cancelled"))
    out += acc.finish()
    assert acc.aborted
    assert all(k == "thinking" for k, _ in out)
    assert acc.text == ""
    assert acc.tool_calls(KNOWN) == []


# ───────────────────────────── server client retries ─────────────────────────────


def _chunk(content: str | None = None, finish: str | None = None):
    from openai.types.chat import ChatCompletionChunk

    return ChatCompletionChunk.model_validate({
        "id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m",
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}],
    })


class _FakeCompletions:
    def __init__(self, plans):
        self.plans = plans
        self.calls = 0

    async def create(self, **kwargs):
        plan = self.plans[self.calls]
        self.calls += 1

        async def gen():
            for item in plan:
                if isinstance(item, Exception):
                    raise item
                yield item

        return gen()


def _memory_error():
    import httpx2
    import openai

    return openai.APIError("insufficient memory: other apps leave 2 GiB free",
                           httpx2.Request("POST", "http://x"), body=None)


async def _drain(llm):
    from solostudio.agent.llm import RequestOptions

    return [c async for c in llm.stream([{"role": "user", "content": "hi"}], None, RequestOptions())]


def _client(plans, monkeypatch):
    from types import SimpleNamespace

    from solostudio.agent import llm as llm_mod
    from solostudio.config import Settings

    monkeypatch.setattr(llm_mod, "MEMORY_RETRY_DELAYS_S", (0.0, 0.0))
    s = Settings()
    s.llm.model = "m"
    client = llm_mod.OpenAILLM(s)
    fake = _FakeCompletions(plans)
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return client, fake


async def test_memory_refusal_before_output_is_retried(monkeypatch):
    client, fake = _client([[_chunk(None), _memory_error()], [_chunk("ok"), _chunk(None, "stop")]], monkeypatch)
    chunks = await _drain(client)
    assert fake.calls == 2
    assert "".join(c.content for c in chunks) == "ok"


async def test_memory_refusal_after_output_is_reported(monkeypatch):
    from solostudio.agent.llm import LLMError

    client, fake = _client([[_chunk("par"), _memory_error()]], monkeypatch)
    with pytest.raises(LLMError, match="out of memory"):
        await _drain(client)
    assert fake.calls == 1
