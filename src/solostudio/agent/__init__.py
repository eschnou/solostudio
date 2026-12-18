"""The assistant: a local LLM that edits the film with the user through chat.

Entry points live in `agent.chat` (`run_turn`, `load_history`, `clear_history`,
`llm_health`). Modules:

- `llm`        streaming client for the OpenAI-compatible server, health, model discovery
- `stream`     assembling a streamed response (text, reasoning, tool calls, recovery)
- `jsonrepair` lenient parsing of tool-call arguments
- `context`    film → compact YAML, status, focus, conversation history
- `prompt`     the system prompt (role, craft guidance, live film)
- `tools`      tool schemas and execution against `StudioActions`
- `testing`    `FakeStudio` and `ScriptedLLM` for tests and `scripts/chat_repl.py`
"""
