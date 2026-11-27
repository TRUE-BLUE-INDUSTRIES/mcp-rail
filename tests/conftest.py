"""Shared fixtures for the mcp-rail test suite.

Everything here is offline: a real ``subprocess``-backed MCP server and a real
threaded ``http.server``. No network mocks, no third-party runtime packages
(pytest is the only test dependency). Subprocesses inherit the full
``os.environ`` — Windows needs SYSTEMROOT to initialise Python.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for _p in (str(SRC), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mcp_rail.budget import Budget, BudgetExceeded, ToolNotAllowed  # noqa: E402
from mcp_rail.client import MCPClient, MCPError, extract_text  # noqa: E402
from mcp_rail.loop import AgentLoop, ModelError  # noqa: E402
from mcp_rail.traces import STEP_TYPES, Step, Trace  # noqa: E402

SPEC_SERVER = ROOT / "examples" / "servers" / "spec_server.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOCK = _load("mcp_rail_test_mock_model", ROOT / "examples" / "mock_model.py")

# A tiny JSON-RPC "probe" MCP server, written to a temp file per test. It logs
# every received line so framing/id/handshake assertions inspect real bytes.
PROBE_SERVER = r'''
import sys, json
log = sys.argv[1]

def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    with open(log, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    try:
        msg = json.loads(line)
    except Exception:
        continue
    method = msg.get("method")
    rid = msg.get("id")
    if rid is None:
        continue  # notification: no response
    if method == "fail":
        emit({"jsonrpc": "2.0", "id": rid,
              "error": {"code": -32000, "message": "deliberate failure"}})
        continue
    if method == "hang":
        continue  # never respond -> forces a client timeout
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {},
                  "serverInfo": {"name": "probe", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": "echo", "description": "echo",
                             "inputSchema": {"type": "object", "properties": {}}}]}
    elif method == "tools/call":
        result = {"content": [{"type": "text", "text": "ok"}], "isError": False}
    else:
        result = {"echo": msg.get("params")}
    emit({"jsonrpc": "2.0", "id": rid, "result": result})
'''


@pytest.fixture
def spec_server_path() -> str:
    return str(SPEC_SERVER)


@pytest.fixture
def make_client():
    """Factory for a spec-server MCPClient, auto-closed at teardown."""
    created = []

    def _make(command=None):
        c = MCPClient(command or [sys.executable, "-u", str(SPEC_SERVER)])
        created.append(c)
        return c

    yield _make
    for c in created:
        c.close()


@pytest.fixture
def model_server_factory():
    """Factory for a real threaded http.server, auto-stopped at teardown."""
    servers = []

    def _make(responder=None, **kw):
        srv = MOCK.MockModelServer(responder=responder, **kw)
        srv.start()
        servers.append(srv)
        return srv

    yield _make
    for srv in servers:
        srv.stop()


@pytest.fixture
def probe(tmp_path):
    """A probe MCP server + a helper that returns the logged JSON-RPC messages."""
    script = tmp_path / "probe_server.py"
    log = tmp_path / "rpc.log"
    script.write_text(PROBE_SERVER, encoding="utf-8")
    client = MCPClient([sys.executable, "-u", str(script), str(log)])

    def messages():
        if not log.exists():
            return []
        out = []
        for line in log.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
        return out

    yield {"client": client, "log": log, "messages": messages}
    client.close()


# Re-export common names so test modules can import them from conftest.
__all__ = [
    "ROOT",
    "SRC",
    "SPEC_SERVER",
    "MOCK",
    "Budget",
    "BudgetExceeded",
    "ToolNotAllowed",
    "MCPClient",
    "MCPError",
    "extract_text",
    "AgentLoop",
    "ModelError",
    "STEP_TYPES",
    "Step",
    "Trace",
    "os",
    "sys",
]
