# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.0] - 2026-11-27

Initial release.

### Added
- `MCPClient`: stdio subprocess transport speaking newline-delimited JSON-RPC
  2.0 with incremental request ids, per-request timeouts, JSON-RPC error
  handling, `initialize` + `notifications/initialized` handshake, `tools/list`,
  `tools/call`, clean shutdown, and context-manager support.
- `AgentLoop`: `urllib.request`-only `chat/completions` tool-calling loop for
  local OpenAI-compatible endpoints; handles `tool_calls` with string or dict
  arguments; emits a tracegate-format `Trace`. The API key is never logged.
- `Trace` / `Step` dataclasses with `to_jsonl` / `from_jsonl` / `save` / `load`,
  matching the tracegate JSONL format; empty fields are omitted.
- `Budget`: run-time tool allow/deny policy and turn/token/latency/cost caps,
  raising `ToolNotAllowed` / `BudgetExceeded`, with a `check()` summary.
- CLI subcommands: `demo`, `tools`, `run`, `validate`. Errors go to stderr and
  return exit code 2 with no traceback.
- Bundled offline examples: `examples/servers/spec_server.py` (3 construction
  spec tools) and `examples/mock_model.py` (scripted OpenAI-compatible server).
- Offline test suite (30+ tests) using a real subprocess MCP server and a real
  threaded `http.server`.
- CI matrix: ubuntu + windows, Python 3.10/3.11/3.12/3.13, pytest + demo smoke
  test.
- Project docs: README, LICENSE (MIT), CONTRIBUTING, SECURITY, issue template.
