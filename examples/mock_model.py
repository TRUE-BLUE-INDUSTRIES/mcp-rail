"""A tiny stdlib http.server that mimics an OpenAI-compatible chat endpoint.

It is intentionally *scripted* and fully offline: the first completion request
returns a tool call, subsequent requests return a grounded final answer with
citations. It is used by ``mcp-rail demo`` and by the test-suite. A custom
``responder(messages, call_index, state)`` callable can be supplied to drive
other scenarios (e.g. always return a tool call to exercise turn budgets).

Standard library only. Run standalone::

    python examples/mock_model.py --port 8765
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional


def tool_call_response(
    name: str,
    arguments: Any,
    *,
    call_id: str = "call_1",
    model: str = "mock-model",
    usage: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a chat-completion response containing one ``tool_calls`` entry.

    ``arguments`` may be a dict (serialized to a JSON string, the OpenAI
    convention) or an already-serialized JSON string.
    """
    arguments_str = json.dumps(arguments) if isinstance(arguments, dict) else arguments
    return {
        "id": "chatcmpl-mock-1",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": arguments_str},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": usage
        or {"prompt_tokens": 24, "completion_tokens": 12, "cost_usd": 0.0},
    }


def final_response(
    content: str,
    citations: Optional[List[str]] = None,
    *,
    model: str = "mock-model",
    usage: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a chat-completion response with a final answer + citations."""
    return {
        "id": "chatcmpl-mock-2",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": content,
                    # Extension: the loop reads this to ground the answer.
                    "citations": list(citations or []),
                },
                "finish_reason": "stop",
            }
        ],
        "usage": usage
        or {"prompt_tokens": 48, "completion_tokens": 32, "cost_usd": 0.0},
    }


def default_responder(messages: List[Dict[str, Any]], call_index: int, state: Dict[str, Any]) -> Dict[str, Any]:
    """Scripted: one tool call, then a grounded final answer with citations."""
    if call_index == 0:
        return tool_call_response("search_specs", {"query": "fire rating gypsum"})
    tool_msgs = [
        m for m in messages if isinstance(m, dict) and m.get("role") == "tool"
    ]
    citations = [f"span-{i + 1}" for i in range(len(tool_msgs))]
    snippet = ""
    if tool_msgs:
        snippet = str(tool_msgs[-1].get("content", ""))[:160].replace("\n", " ")
    answer = (
        "Per the retrieved construction specification text, gypsum board "
        "assemblies must meet the fire-rating called out in the approved "
        "documents; verify the rated assembly and its listed design before "
        "installation. Grounded in: "
        + (snippet or "retrieved specs")
        + "."
    )
    return final_response(answer, citations=citations)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:  # silence stderr logging
        pass

    def _json(self, status: int, obj: Any) -> None:
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._json(200, {"status": "ok", "service": "mcp-rail-mock-model"})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            length = 0
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeError):
            payload = {}
        server = self.server
        with server.lock:
            server.state["requests"].append(payload)
            server.state.setdefault("headers", []).append(
                {"Authorization": self.headers.get("Authorization", "")}
            )
            idx = server.state["call_count"]
            server.state["call_count"] += 1
        try:
            result = server.responder(payload.get("messages", []), idx, server.state)
        except Exception as exc:  # surface responder bugs as HTTP 400
            result = {"error": {"message": str(exc), "type": "responder_error"}}
        if isinstance(result, dict) and "error" in result and "choices" not in result:
            self._json(400, result)
        else:
            self._json(200, result)


class MockModelServer:
    """A threaded, real ``http.server`` bound to a local free port."""

    def __init__(
        self,
        responder: Optional[Callable] = None,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
    ):
        self.responder: Callable = responder or default_responder
        self.host = host
        self.port = port
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "MockModelServer":
        httpd = ThreadingHTTPServer((self.host, self.port), _Handler)
        httpd.daemon_threads = True
        httpd.lock = threading.Lock()
        httpd.state = {"call_count": 0, "requests": [], "headers": []}
        httpd.responder = self.responder
        self._httpd = httpd
        self.port = httpd.server_address[1]
        self._thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    @property
    def endpoint(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    @property
    def state(self) -> Dict[str, Any]:
        assert self._httpd is not None
        return self._httpd.state

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2)


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="standalone bundled mock model server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    srv = MockModelServer(host=args.host, port=args.port).start()
    print(f"mock model listening at {srv.endpoint}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
