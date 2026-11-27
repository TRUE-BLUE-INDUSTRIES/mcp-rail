"""Command-line interface for mcp-rail.

Subcommands
-----------
``demo``      run the bundled scripted MCP server + mock model server locally,
              write ``examples/traces/demo.jsonl``, print a summary, exit 0.
``tools``     list tools advertised by an MCP server.
``run``       drive the agent loop against an OpenAI-compatible endpoint.
``validate``  check a tracegate JSONL trace.

All errors are printed to stderr and produce exit code 2 with no traceback.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, List, Optional

from .budget import Budget
from .client import MCPClient
from .loop import AgentLoop
from .traces import Trace

_PKG_ROOT = Path(__file__).resolve().parent          # .../src/mcp_rail
_REPO_ROOT = _PKG_ROOT.parents[1]                    # repository root


def _examples_dir() -> Path:
    """Locate the bundled example servers (source-checkout / editable install)."""
    candidates = [
        Path.cwd() / "examples",
        _REPO_ROOT / "examples",
        _PKG_ROOT / "examples",
    ]
    for c in candidates:
        if (c / "servers" / "spec_server.py").is_file() and (
            c / "mock_model.py"
        ).is_file():
            return c
    return _REPO_ROOT / "examples"  # informative failure if truly missing


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load module from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- subcommands ----------------------------------------------------------
def cmd_demo(args: argparse.Namespace) -> int:
    ex = _examples_dir()
    spec_server = ex / "servers" / "spec_server.py"
    mock = _load_module("mcp_rail_demo_mock_model", ex / "mock_model.py")
    out_path = ex / "traces" / "demo.jsonl"

    server = mock.MockModelServer()
    server.start()
    client = MCPClient.from_script(spec_server)
    try:
        client.initialize()
        loop = AgentLoop(
            server.endpoint,
            "mock-model",
            client,
            timeout=10.0,
            system_prompt=(
                "You are a construction-spec assistant. Ground every answer in "
                "the retrieved specification text."
            ),
        )
        trace = loop.run(
            "What are the fire-rating requirements for gypsum board assemblies?"
        )
        trace.save(out_path)
    finally:
        client.close()
        server.stop()

    counts = trace.by_type()
    width = max((len(k) for k in counts), default=5)
    lines = [
        "mcp-rail demo",
        "==============",
        "model      : mock-model (bundled, scripted, offline)",
        f"mcp server : {spec_server.name} (bundled stdio JSON-RPC)",
        f"trace      : {out_path}",
        f"steps      : {len(trace)}",
        "",
        "Trace step summary",
        "------------------",
    ]
    for k in sorted(counts):
        lines.append(f"{k:<{width}}  {counts[k]}")
    print("\n".join(lines))
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    client = MCPClient.from_script(args.server)
    try:
        client.initialize()
        tools = client.list_tools()
        for t in tools:
            print(f"{t.get('name', '')}\t{t.get('description', '')}")
        if not tools:
            print("(no tools advertised)")
        return 0
    finally:
        client.close()


def cmd_run(args: argparse.Namespace) -> int:
    client = MCPClient.from_script(args.server)
    try:
        client.initialize()
        budget = Budget(
            allowed_tools=list(args.allowed or []),
            denied_tools=list(args.denied or []),
            max_turns=args.max_turns or 0,
        )
        # Leave one extra turn of headroom so the Budget (not the hard cap)
        # raises BudgetExceeded for --max-turns.
        loop_cap = (args.max_turns + 1) if args.max_turns else 10
        loop = AgentLoop(
            args.endpoint,
            args.model,
            client,
            api_key=os.environ.get("OPENAI_API_KEY", ""),
            timeout=args.timeout,
            system_prompt=args.system_prompt or "",
        )
        trace = loop.run(args.prompt, budget=budget, max_turns=loop_cap)
        out = args.output or str(Path.cwd() / "mcp-rail-run.jsonl")
        trace.save(out)
        print(f"wrote {len(trace)} trace steps to {out}")
        state = budget.check()
        summary = ", ".join(
            f"{k}={v['measured']}/{v['cap'] or '-'}" for k, v in state.items()
        )
        print("budget: " + summary)
        return 0
    finally:
        client.close()


def cmd_validate(args: argparse.Namespace) -> int:
    trace = Trace.load(args.trace)
    errors = trace.validate()
    if errors:
        for e in errors:
            print(f"invalid: {e}", file=sys.stderr)
        return 2
    counts = trace.by_type()
    detail = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    print(f"valid trace: {len(trace)} steps ({detail})")
    return 0


# -- parser / entrypoint --------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mcp-rail",
        description=(
            "Minimal, stdlib-only MCP client + tool-calling agent loop for "
            "local OpenAI-compatible models."
        ),
    )
    sub = p.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="run the bundled offline demo")
    demo.set_defaults(func=cmd_demo)

    tools = sub.add_parser("tools", help="list tools from an MCP server")
    tools.add_argument("--server", required=True, help="path to a stdio MCP server script")
    tools.set_defaults(func=cmd_tools)

    run = sub.add_parser("run", help="run the agent loop against an endpoint")
    run.add_argument("--server", required=True, help="path to a stdio MCP server script")
    run.add_argument("--endpoint", required=True, help="OpenAI-compatible base URL")
    run.add_argument("--model", required=True, help="model name")
    run.add_argument("--prompt", required=True, help="user prompt")
    run.add_argument("--output", help="trace output path")
    run.add_argument("--max-turns", type=int, default=0, help="turn budget (0 = default 10)")
    run.add_argument("--allowed", nargs="*", default=[], help="tool allow-list")
    run.add_argument("--denied", nargs="*", default=[], help="tool deny-list")
    run.add_argument("--timeout", type=float, default=30.0, help="per-request timeout")
    run.add_argument("--system-prompt", default="", help="system prompt")
    run.set_defaults(func=cmd_run)

    val = sub.add_parser("validate", help="validate a tracegate JSONL trace")
    val.add_argument("--trace", required=True, help="path to a JSONL trace")
    val.set_defaults(func=cmd_validate)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except Exception as exc:  # no traceback, no leaked secrets
        print(f"error: {exc}", file=sys.stderr)
        return 2
