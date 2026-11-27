# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | yes |

## What this project is (and is not)

`mcp-rail` is a **reference/learning implementation**, not a hardened runtime.
Two things are important before you point it at anything real:

- **The MCP server is fully trusted.** `MCPClient` spawns it as a local
  subprocess with your full environment and `tools/call` executes with that
  process's privileges. `Budget` is a *policy guard for the agent loop*, not a
  sandbox or a security boundary. Only run servers you trust, and isolate
  untrusted ones in a container/VM.
- **No transport security.** The MCP stdio channel has no authentication or
  TLS. The model leg is plain HTTP plus an optional Bearer header; there is no
  certificate pinning or secret redaction in the HTTP client beyond keeping
  the key out of traces and logs.

The bundled `examples/` servers are offline fixtures. They do not read files,
make outbound network calls, or evaluate arbitrary code (the `calculator` tool
uses a restricted `ast` evaluator). They are not intended to be exposed.

## Reporting a vulnerability

Please **do not** open a public GitHub issue for security problems. Report them
privately to the repository owner (Dennis Rotherham / True Blue Industries) via
a private channel. Include a description, impact, reproduction steps, and, if
possible, a suggested fix. You should get an acknowledgement within a few days.
Please give us a reasonable window to address the issue before any public
disclosure.

## Scope

In scope: issues in `src/mcp_rail/` (protocol handling, loop, budget, traces,
CLI). Out of scope: the security of third-party MCP servers you connect, the
model endpoint, or your own deployment of either.
