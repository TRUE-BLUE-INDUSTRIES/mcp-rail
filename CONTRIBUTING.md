# Contributing

Thanks for taking a look. This is a small, deliberately dependency-free
reference implementation; the goal is clarity and honesty over features.

## Ground rules

- **Runtime code is standard library only.** Anything under `src/mcp_rail/`
  and `examples/` must import only the Python standard library. `pytest` is
  allowed in `tests/` (declared in the `dev` extra); nothing else is.
- **No network in tests.** Tests must run fully offline. Use a real
  `subprocess`-backed MCP server and a real threaded `http.server`; do not
  monkeypatch `urllib` or the socket layer.
- **Windows matters.** Subprocess-based tests must inherit the full
  `os.environ` (Windows needs `SYSTEMROOT` to start Python).
- **Traces are tracegate format.** Do not invent new step types or fields;
  see `src/mcp_rail/traces.py`. One JSON object per line.
- **No secrets in traces or logs.** Never write the API key, tool output that
  contains credentials, or environment dumps into a trace or `stdout`.

## Setup

```bash
python -m venv .venv
./.venv/Scripts/python -m pip install -e ".[dev]"
./.venv/Scripts/python -m pytest tests -q
./.venv/Scripts/python -m mcp_rail demo
```

## Before opening a PR

1. `pytest tests -q` is green on your platform.
2. `python -m mcp_rail demo` exits 0 and writes `examples/traces/demo.jsonl`.
3. New behavior has a test. New public classes/functions are exported from
   `mcp_rail/__init__.py` and documented in the README.
4. Update `CHANGELOG.md`.

## Reporting bugs

Use the bug report template in `.github/ISSUE_TEMPLATE/`. Include your OS,
Python version, and the exact command that failed. For security issues, see
[SECURITY.md](SECURITY.md) rather than filing a public issue.
