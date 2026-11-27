"""A real stdlib stdio JSON-RPC MCP server over construction spec data.

Exposes three tools:

- ``search_specs(query, limit)``  keyword search over spec documents.
- ``get_document(doc_id)``        full text of one spec document.
- ``calculator(expression)``      safe arithmetic (restricted ``ast`` evaluator).

It speaks newline-delimited JSON-RPC 2.0 on stdin/stdout and is fully offline.
Run it directly, or let :class:`mcp_rail.MCPClient` spawn it as a subprocess.
"""

from __future__ import annotations

import ast
import json
import operator
import sys
from typing import Any, Dict

SPECS: Dict[str, Dict[str, str]] = {
    "092900": {
        "title": "09 29 00 Gypsum Board",
        "text": (
            "Gypsum board assemblies shall be installed in accordance with the "
            "manufacturer's listed fire-rated designs. Fire-rated assemblies "
            "require the specified type X board, correct fastener spacing, and "
            "intact membranes; penetrations must be protected with approved "
            "firestopping. Refer to the tested assembly design number for the "
            "required hourly rating."
        ),
    },
    "033000": {
        "title": "03 30 00 Cast-in-Place Concrete",
        "text": (
            "Concrete shall attain the specified 28-day compressive strength. "
            "Placement requires continuous vibration, approved formwork, and "
            "curing per ACI 308. Cold and hot weather concreting require "
            "additional protection and temperature control."
        ),
    },
    "072100": {
        "title": "07 21 00 Thermal Insulation",
        "text": (
            "Thermal insulation shall meet the specified R-value for the "
            "assembly. Insulation must be continuous, dry, and protected from "
            "compression. Fire-rated assemblies incorporate noncombustible "
            "insulation where required by the tested design."
        ),
    },
    "078100": {
        "title": "07 81 00 Applied Fireproofing",
        "text": (
            "Sprayed fire-resistive materials shall achieve the required "
            "fire-resistance rating for structural members. Thickness is "
            "verified by density and thickness testing per AWCI standards; "
            "surfaces must be clean and properly primed before application."
        ),
    },
    "042000": {
        "title": "04 20 00 Unit Masonry",
        "text": (
            "Masonry units shall comply with ASTM C90. Mortar type and "
            "reinforcement shall follow the structural drawings. Fire-rated "
            "masonry walls require the tested assembly thickness and fully "
            "grouted cells where specified."
        ),
    },
}

TOOLS = [
    {
        "name": "search_specs",
        "description": "Search construction specification documents by keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "keywords to search for"},
                "limit": {"type": "integer", "description": "maximum results"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_document",
        "description": "Retrieve the full text of a specification by document id.",
        "inputSchema": {
            "type": "object",
            "properties": {"doc_id": {"type": "string"}},
            "required": ["doc_id"],
        },
    },
    {
        "name": "calculator",
        "description": "Evaluate a safe arithmetic expression (no names, no calls).",
        "inputSchema": {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
    },
]

_ALLOWED_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
}
_ALLOWED_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _safe_eval(node: ast.AST) -> Any:
    """Evaluate only numeric literals and arithmetic operators."""
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
        return _ALLOWED_BINOPS[type(node.op)](
            _safe_eval(node.left), _safe_eval(node.right)
        )
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY:
        return _ALLOWED_UNARY[type(node.op)](_safe_eval(node.operand))
    raise ValueError("unsupported expression element")


def calculate(expression: str) -> Any:
    return _safe_eval(ast.parse(expression, mode="eval"))


def call_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    if name == "search_specs":
        query = str(arguments.get("query", "")).lower().strip()
        limit = int(arguments.get("limit", 5) or 5)
        words = [w for w in query.split() if len(w) >= 3]
        matches = []
        for doc_id, doc in SPECS.items():
            hay = (doc["title"] + " " + doc["text"]).lower()
            phrase_hit = bool(query) and query in hay
            word_hit = bool(words) and all(w in hay for w in words)
            if phrase_hit or word_hit:
                matches.append(
                    {"doc_id": doc_id, "title": doc["title"], "text": doc["text"]}
                )
            if len(matches) >= limit:
                break
        return {"matches": matches, "count": len(matches)}
    if name == "get_document":
        doc_id = str(arguments.get("doc_id", ""))
        doc = SPECS.get(doc_id)
        if not doc:
            return {"error": f"unknown doc_id {doc_id!r}"}
        return {"doc_id": doc_id, "title": doc["title"], "text": doc["text"]}
    if name == "calculator":
        expr = str(arguments.get("expression", ""))
        try:
            return {"expression": expr, "result": calculate(expr)}
        except Exception as exc:
            return {"expression": expr, "error": str(exc)}
    raise ValueError(f"unknown tool {name!r}")


def text_result(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "isError": False,
    }


def handle(msg: Dict[str, Any]):
    """Return a JSON-RPC response dict, or ``None`` for notifications."""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "spec-server", "version": "0.1.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            payload = call_tool(name, arguments)
            return {"jsonrpc": "2.0", "id": req_id, "result": text_result(payload)}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": str(exc)},
            }
    if req_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"method not found: {method}"},
        }
    return None


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except (ValueError, TypeError):
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
