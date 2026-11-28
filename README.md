# mcp-rail

**A minimal, stdlib-only MCP client and tool-calling agent loop for local OpenAI-compatible models — with a tracegate-format trace on every run.**

[![CI](https://github.com/TRUE-BLUE-INDUSTRIES/mcp-rail/actions/workflows/ci.yml/badge.svg)](https://github.com/TRUE-BLUE-INDUSTRIES/mcp-rail/actions/workflows/ci.yml)
[![Python 3.10–3.13](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue.svg)](https://pypi.org/project/mcp-rail/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![stdlib only](https://img.shields.io/badge/dependencies-none-brightgreen.svg)](pyproject.toml)

`mcp-rail` is a small, readable reference implementation of the plumbing that
sits between a chat model and the systems it is allowed to touch. It spawns a
[Model Context Protocol](https://modelcontextprotocol.io) server over stdio,
speaks newline-delimited JSON-RPC 2.0, drives a `chat/completions` loop against
a local OpenAI-compatible endpoint, enforces a run-time tool/resource budget,
and emits a [tracegate](https://github.com/TRUE-BLUE-INDUSTRIES/tracegate)-compatible
JSONL trace of the whole run.

## Why this exists

Integrating agents into *real systems* is the forward-deployed engineer's job.
The interesting, hard part is rarely the prompt — it is the boundary: a real
subprocess, a real protocol, a real timeout, a real policy about which tools a
model may call and how many tokens/turns/dollars it may spend, and a real,
inspectable record of what happened so the run can be gated in CI. `mcp-rail`
is that boundary, kept small enough to read in one sitting and honest enough to
run offline with no API key and no third-party runtime dependencies.

It was built by someone who works in **commercial construction**, so the bundled
example server serves construction specification data rather than a toy
"hello world" tool.

## How it fits together

```mermaid
flowchart LR
    U[User prompt] --> L[AgentLoop]
    L -->|"POST /v1/chat/completions"| M[OpenAI-compatible model]
    M -->|"assistant tool_calls"| L
    L -->|"tools/call (stdio JSON-RPC)"| S[MCP server]
    S -->|"tool result"| L
    L -->|"role=tool message"| M
    M -->|"final answer + citations"| L
    L -->|"tracegate JSONL"| T[(demo.jsonl)]
    B[Budget] -.->|"check_tool / record"| L
```

The `Budget` is consulted *during* the run, not after it: a denied tool or an
exceeded cap aborts the loop before the next model call.

## Quickstart

These commands work from the repository root after an editable install.

```bash
python -m venv .venv
./.venv/Scripts/python -m pip install -e ".[dev]"        # Windows (use .venv/bin/python elsewhere)
./.venv/Scripts/python -m pytest tests -q                 # run the offline test suite
./.venv/Scripts/python -m mcp_rail demo                   # full offline demo -> examples/traces/demo.jsonl
```

List the tools advertised by the bundled spec server:

```bash
./.venv/Scripts/python -m mcp_rail tools --server examples/servers/spec_server.py
```

Validate a trace (checks step types, span ids, and citation references):

```bash
./.venv/Scripts/python -m mcp_rail validate --trace examples/traces/demo.jsonl
```

Run the loop against your own local OpenAI-compatible server (e.g. llama.cpp,
Ollama with the OpenAI shim, vLLM, or the bundled mock model):

```bash
# terminal 1 — standalone mock model (optional; `demo` starts its own)
./.venv/Scripts/python examples/mock_model.py --port 8765

# terminal 2 — real MCP subprocess + real HTTP model
./.venv/Scripts/python -m mcp_rail run \
  --server examples/servers/spec_server.py \
  --endpoint http://127.0.0.1:8765/v1 \
  --model local-model \
  --prompt "What are the fire-rating requirements for gypsum board?" \
  --max-turns 6 \
  --allowed search_specs get_document calculator \
  --output examples/traces/run.jsonl
```

`run` reads `OPENAI_API_KEY` from the environment if present and sends it as a
Bearer token; the key is never written to the trace or printed. Set it only if
your endpoint requires it. `--endpoint` may end in `/v1` or
`/v1/chat/completions`.

## Governance

The `Budget` is enforced inside `AgentLoop.run`:

| Control | CLI flag / field | Effect |
| --- | --- | --- |
| Tool allow-list | `--allowed ...` / `Budget.allowed_tools` | only listed tools may be called (empty = allow all) |
| Tool deny-list | `--denied ...` / `Budget.denied_tools` | listed tools are always rejected; takes precedence |
| Turn cap | `--max-turns N` / `Budget.max_turns` | raises `BudgetExceeded` past N model turns |
| Token cap | `Budget.max_tokens` | raises `BudgetExceeded` on prompt+completion tokens |
| Latency cap | `Budget.max_latency_ms` | raises `BudgetExceeded` on accumulated model latency |
| Cost cap | `Budget.max_cost_usd` | raises `BudgetExceeded` on accumulated reported cost |

`Budget.check()` returns a dict of measured-vs-cap for every dimension;
`mcp-rail run` prints it on success. `validate` re-checks that every citation
in the trace points at a span that actually exists.

## Trace format

One JSON object per line. Step `type` is one of `user`, `retrieval`,
`tool_call`, `tool_result`, `assistant`, `usage`, `meta`, `error`. Optional
fields: `content`, `name`, `arguments`, `spans` (`[{id, source, text}]`),
`citations` (list of span ids), `prompt_tokens`, `completion_tokens`,
`latency_ms`, `cost_usd`. Empty/default fields are omitted. This is the
[tracegate](https://github.com/TRUE-BLUE-INDUSTRIES/tracegate) format, so the
emitted trace can be fed to eval gates directly.

## Limitations (honest)

- **Minimal MCP subset.** Only `initialize`, `notifications/initialized`,
  `tools/list`, and `tools/call` are implemented. No resources, prompts,
  sampling, cancellation, progress, or capability negotiation beyond the
  handshake.
- **stdio transport only.** The server must be a local subprocess reading
  newline-delimited JSON-RPC on stdin/stdout. No HTTP/SSE transport.
- **No auth or TLS on the MCP channel.** The subprocess is fully trusted. The
  HTTP model leg supports a plain Bearer header; there is no certificate
  pinning, retry/backoff, or streaming.
- **Not a sandbox.** `tools/call` executes in the server process with that
  process's full privileges. The `Budget` is a policy guard for the loop, not a
  security boundary around the tool server. Run untrusted servers in a real
  sandbox/container.
- **Simple loop.** Sequential tool dispatch, no parallel tool calls, no
  streaming, no automatic retries. Turns are bounded by a hard cap (default 10)
  to avoid runaway loops.
- **Accounting is what the endpoint reports.** Token/cost/latency numbers come
  from the model's `usage` object (plus measured wall-clock latency); `mcp-rail`
  does not compute billing-grade totals.
- **The demo servers are scripted.** `examples/mock_model.py` returns a canned
  tool call then a grounded final answer offline. It is a fixture, not a model.
  `demo` requires the source checkout (editable install), since the example
  servers live in `examples/`.

## Roadmap

- HTTP/SSE MCP transport and streaming chat completions.
- Resources, prompts, and capability negotiation.
- Retries with backoff, parallel tool dispatch, and per-tool timeouts.
- Structured run logging and pluggable cost accounting.
- A richer `validate` that enforces site-specific tracegate gates.

## The stack

These repos are one body of work joined by a shared JSONL trace format. An agent runs against tools, retrieves from documents, gets evaluated and gated, has its commitments notarized, and produces a reviewable artifact.

- [tracegate](https://github.com/TRUE-BLUE-INDUSTRIES/tracegate) — eval + governance gates
- [traceviz](https://github.com/TRUE-BLUE-INDUSTRIES/traceviz) — self-contained HTML trace reports
- [mcp-rail](https://github.com/TRUE-BLUE-INDUSTRIES/mcp-rail) — MCP client + tool-calling agent loop
- [specground](https://github.com/TRUE-BLUE-INDUSTRIES/specground) — grounded retrieval with enforced citations
- [hungry-hippa](https://github.com/TRUE-BLUE-INDUSTRIES/hungry-hippa) — local-first MCP memory runtime
- [stableboy](https://github.com/TRUE-BLUE-INDUSTRIES/stableboy) — offline tamper-evident receipts for economic commitments
- [specclerk](https://github.com/TRUE-BLUE-INDUSTRIES/specclerk) — as-of-date authority resolution for versioned construction documents
- [changewake](https://github.com/TRUE-BLUE-INDUSTRIES/changewake) — deterministic revision-impact and decision-revalidation engine

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Dennis Rotherham / True Blue Industries.
