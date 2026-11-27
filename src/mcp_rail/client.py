"""Minimal MCP (Model Context Protocol) client over stdio JSON-RPC 2.0.

The client spawns a stdio MCP server as a subprocess and speaks
newline-delimited JSON-RPC 2.0. Only the subset needed for a tool-calling
agent is implemented: ``initialize``, ``notifications/initialized``,
``tools/list`` and ``tools/call``.

A background reader thread demultiplexes responses by request id (and drops
server notifications, which have no id), so a chatty server cannot deadlock a
request. Every request has its own timeout. Runtime dependencies: Python
standard library only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional


class MCPError(Exception):
    """Raised for transport failures and JSON-RPC error responses."""


def extract_text(result: Dict[str, Any]) -> str:
    """Return the concatenated text of an MCP ``tools/call`` result.

    Handles the standard ``content`` block list and falls back to
    ``structuredContent`` / the raw result so callers always get a string.
    """
    if not isinstance(result, dict):
        return str(result)
    parts: List[str] = []
    for block in result.get("content", []) or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
    if parts:
        return "\n".join(parts)
    if "structuredContent" in result:
        return json.dumps(result["structuredContent"], ensure_ascii=False)
    return json.dumps(result, ensure_ascii=False)


class MCPClient:
    """A stdio JSON-RPC 2.0 client for one MCP server subprocess.

    ``command`` is an argv list, or a single path (treated as a Python script,
    run with ``sys.executable -u``). The subprocess always inherits the full
    parent environment (Windows needs SYSTEMROOT to initialise Python), with
    any ``env`` overrides applied on top.
    """

    def __init__(
        self,
        command,
        *,
        timeout: float = 30.0,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        client_info: Optional[Dict[str, Any]] = None,
    ):
        if isinstance(command, (str, os.PathLike)):
            command = [sys.executable, "-u", os.fspath(command)]
        self.command: List[str] = list(command)
        self.timeout = float(timeout)
        self.client_info = client_info or {"name": "mcp-rail", "version": "0.1.0"}
        self._env = os.environ.copy()
        if env:
            self._env.update({str(k): str(v) for k, v in env.items()})
        self._cwd = cwd

        self._proc: Optional[subprocess.Popen] = None
        self._next_id = 1
        self._send_lock = threading.Lock()
        self._cond = threading.Condition()
        self._responses: Dict[int, Dict[str, Any]] = {}
        self._closed = False
        self._stderr_lines: List[str] = []
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None

    @classmethod
    def from_script(cls, path, **kwargs) -> "MCPClient":
        """Build a client that runs a Python MCP server script."""
        return cls([sys.executable, "-u", os.fspath(path)], **kwargs)

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> "MCPClient":
        if self._proc is not None:
            return self
        try:
            self._proc = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self._env,
                cwd=self._cwd,
                bufsize=1,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            raise MCPError(f"could not start MCP server {self.command!r}: {exc}") from exc
        with self._cond:
            self._responses.clear()
            self._closed = False
        self._reader_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()
        return self

    def _read_stdout(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if isinstance(msg, dict) and msg.get("id") is not None:
                    with self._cond:
                        self._responses[msg["id"]] = msg
                        self._cond.notify_all()
                # no-id messages are server notifications -> ignore
        finally:
            with self._cond:
                self._closed = True
                self._cond.notify_all()

    def _read_stderr(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stderr is not None
        try:
            for line in proc.stderr:
                self._stderr_lines.append(line.rstrip("\n"))
                if len(self._stderr_lines) > 200:
                    del self._stderr_lines[:-200]
        except (ValueError, OSError):
            pass

    # -- transport ---------------------------------------------------------
    def _send(self, msg: Dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise MCPError("MCP server is not running")
        try:
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise MCPError(f"MCP server stdin closed unexpectedly: {exc}") from exc

    def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        with self._send_lock:
            self._send(msg)

    def request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        timeout: Optional[float] = None,
    ) -> Any:
        """Send a JSON-RPC request, wait for its response, return ``result``."""
        self.start()
        wait = self.timeout if timeout is None else float(timeout)
        with self._send_lock:
            req_id = self._next_id
            self._next_id += 1
            msg: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                msg["params"] = params
            self._send(msg)
        return self._await(req_id, method, wait)

    def _await(self, req_id: int, method: str, wait: float) -> Any:
        deadline = time.monotonic() + wait
        with self._cond:
            while req_id not in self._responses:
                if self._closed:
                    raise MCPError(self._server_died_message(method))
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MCPError(
                        f"timeout after {wait:.2f}s waiting for '{method}' "
                        f"(id={req_id}) response"
                    )
                self._cond.wait(remaining)
            msg = self._responses.pop(req_id)
        if "error" in msg:
            err = msg.get("error") or {}
            raise MCPError(
                f"JSON-RPC error for '{method}': "
                f"[{err.get('code', '?')}] {err.get('message', 'unknown error')}"
            )
        return msg.get("result")

    def _server_died_message(self, method: str) -> str:
        tail = "; ".join(self._stderr_lines[-5:]).strip()
        base = f"MCP server exited before answering '{method}'"
        return f"{base}: {tail}" if tail else base

    # -- MCP methods -------------------------------------------------------
    def initialize(self) -> Dict[str, Any]:
        """Perform the MCP handshake and send ``notifications/initialized``."""
        result = self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": self.client_info,
            },
        )
        self._notify("notifications/initialized")
        return result if isinstance(result, dict) else {}

    def list_tools(self) -> List[Dict[str, Any]]:
        """Return the server's advertised tools (each with an inputSchema)."""
        result = self.request("tools/list", {})
        if not isinstance(result, dict):
            return []
        return list(result.get("tools", []) or [])

    def call_tool(
        self, name: str, arguments: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Call a tool and return the raw MCP result dict."""
        result = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        if not isinstance(result, dict):
            return {
                "content": [{"type": "text", "text": str(result)}],
                "isError": False,
            }
        return result

    # -- shutdown ----------------------------------------------------------
    def close(self) -> None:
        """Close stdin, terminate the subprocess, and wake any waiters."""
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        except OSError:
            pass
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self._proc = None

    def __enter__(self) -> "MCPClient":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
