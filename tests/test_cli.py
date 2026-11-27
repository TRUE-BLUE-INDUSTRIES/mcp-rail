"""CLI exit-code tests.

Each subcommand is exercised as a real subprocess via ``python -m mcp_rail``.
The ``run`` cases talk to a real threaded http.server living in the test
process (started by the ``model_server_factory`` fixture); no network mocks.
"""

import os
import subprocess
import sys
from pathlib import Path

from examples.mock_model import tool_call_response
from mcp_rail import Step, Trace

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SPEC = str(ROOT / "examples" / "servers" / "spec_server.py")


def run_cli(*args, cwd=None):
    # Inherit the FULL environment (Windows needs SYSTEMROOT to start Python).
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "mcp_rail", *args],
        cwd=cwd or str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


def always_tool(messages, idx, state):
    return tool_call_response("calculator", {"expression": "1+1"})


# --- parser / help -------------------------------------------------------
def test_help_exit_0():
    r = run_cli("--help")
    assert r.returncode == 0
    assert "demo" in r.stdout and "validate" in r.stdout


def test_no_command_exit_2():
    assert run_cli().returncode == 2


def test_unknown_subcommand_exit_2():
    assert run_cli("bogus").returncode == 2


# --- demo ----------------------------------------------------------------
def test_demo_exit_0():
    r = run_cli("demo")
    assert r.returncode == 0, r.stderr
    assert "mcp-rail demo" in r.stdout
    assert "Trace step summary" in r.stdout


def test_demo_writes_valid_trace():
    assert run_cli("demo").returncode == 0
    trace = Trace.load(ROOT / "examples" / "traces" / "demo.jsonl")
    assert len(trace) > 0
    assert trace.validate() == []


# --- tools ---------------------------------------------------------------
def test_tools_exit_0():
    r = run_cli("tools", "--server", SPEC)
    assert r.returncode == 0, r.stderr
    for name in ("search_specs", "get_document", "calculator"):
        assert name in r.stdout


def test_tools_missing_server_exit_2():
    r = run_cli("tools", "--server", str(ROOT / "nope_missing_server.py"))
    assert r.returncode == 2


def test_tools_no_traceback_in_error():
    r = run_cli("tools", "--server", str(ROOT / "nope_missing_server.py"))
    assert "Traceback" not in r.stderr
    assert r.stderr.strip()  # a clean error message was printed


# --- run -----------------------------------------------------------------
def test_run_exit_0(model_server_factory, tmp_path):
    srv = model_server_factory()
    out = tmp_path / "out.jsonl"
    r = run_cli(
        "run", "--server", SPEC, "--endpoint", srv.endpoint,
        "--model", "mock-model", "--prompt", "fire rating?",
        "--output", str(out),
    )
    assert r.returncode == 0, r.stderr
    assert out.exists()
    assert "wrote" in r.stdout


def test_run_output_trace_valid(model_server_factory, tmp_path):
    srv = model_server_factory()
    out = tmp_path / "out.jsonl"
    r = run_cli(
        "run", "--server", SPEC, "--endpoint", srv.endpoint,
        "--model", "mock-model", "--prompt", "fire rating?",
        "--output", str(out),
    )
    assert r.returncode == 0, r.stderr
    assert Trace.load(out).validate() == []


def test_run_denied_tool_exit_2(model_server_factory, tmp_path):
    srv = model_server_factory()
    r = run_cli(
        "run", "--server", SPEC, "--endpoint", srv.endpoint,
        "--model", "mock-model", "--prompt", "p",
        "--output", str(tmp_path / "o.jsonl"),
        "--denied", "search_specs",
    )
    assert r.returncode == 2
    assert "Traceback" not in r.stderr


def test_run_max_turns_exceeded_exit_2(model_server_factory, tmp_path):
    srv = model_server_factory(always_tool)
    r = run_cli(
        "run", "--server", SPEC, "--endpoint", srv.endpoint,
        "--model", "mock-model", "--prompt", "p",
        "--max-turns", "1",
        "--output", str(tmp_path / "o.jsonl"),
    )
    assert r.returncode == 2
    assert "Traceback" not in r.stderr


def test_run_unreachable_endpoint_exit_2(tmp_path):
    r = run_cli(
        "run", "--server", SPEC, "--endpoint", "http://127.0.0.1:59897/v1",
        "--model", "m", "--prompt", "p", "--timeout", "2",
        "--output", str(tmp_path / "o.jsonl"),
    )
    assert r.returncode == 2
    assert "Traceback" not in r.stderr


# --- validate ------------------------------------------------------------
def test_validate_valid_exit_0(tmp_path):
    p = tmp_path / "t.jsonl"
    Trace(steps=[Step(type="user", content="hi")]).save(p)
    r = run_cli("validate", "--trace", str(p))
    assert r.returncode == 0, r.stderr
    assert "valid trace" in r.stdout


def test_validate_unknown_type_exit_2(tmp_path):
    p = tmp_path / "t.jsonl"
    Trace(steps=[Step(type="fiction")]).save(p)
    r = run_cli("validate", "--trace", str(p))
    assert r.returncode == 2
    assert "unknown type" in r.stderr


def test_validate_broken_citation_exit_2(tmp_path):
    p = tmp_path / "t.jsonl"
    Trace(steps=[Step(type="assistant", citations=["ghost"])]).save(p)
    r = run_cli("validate", "--trace", str(p))
    assert r.returncode == 2
    assert "no matching span" in r.stderr


def test_validate_missing_file_exit_2(tmp_path):
    r = run_cli("validate", "--trace", str(tmp_path / "missing.jsonl"))
    assert r.returncode == 2
    assert "Traceback" not in r.stderr
