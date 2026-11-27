"""A minimal tool-calling agent loop for OpenAI-compatible chat endpoints.

Uses only :mod:`urllib.request` to POST to ``<endpoint>/v1/chat/completions``.
Assistant ``tool_calls`` are dispatched to :class:`MCPClient`, tool results are
fed back as ``role=tool`` messages, and the loop repeats until the model stops
calling tools (or a hard turn cap / Budget stops it). The whole run is recorded
as a tracegate-format :class:`Trace`.

The API key is sent as a Bearer header and is **never** written to the trace,
printed, or included in error messages.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from .budget import Budget
from .client import MCPClient, extract_text
from .traces import Trace


class ModelError(Exception):
    """Raised when the model endpoint is unreachable or returns malformed data."""


def _parse_arguments(raw: Any) -> Dict[str, Any]:
    """Accept tool_call arguments as a JSON string or an already-decoded dict."""
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except (ValueError, TypeError):
            return {"_unparsed": raw}
    if raw is None:
        return {}
    return {"value": raw}


class AgentLoop:
    """Drive a chat/completions tool-calling loop against one MCP client."""

    def __init__(
        self,
        endpoint: str,
        model: str,
        client: MCPClient,
        *,
        api_key: str = "",
        timeout: float = 30.0,
        system_prompt: str = "",
    ):
        self.endpoint = endpoint
        self.model = model
        self.client = client
        self.api_key = api_key or ""
        self.timeout = float(timeout)
        self.system_prompt = system_prompt or ""
        self.url = self._build_url(endpoint)

    @staticmethod
    def _build_url(endpoint: str) -> str:
        e = (endpoint or "").rstrip("/")
        if e.endswith("/v1/chat/completions") or e.endswith("/chat/completions"):
            return e
        if e.endswith("/v1"):
            return e + "/chat/completions"
        return e + "/v1/chat/completions"

    def _post(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        req = urllib.request.Request(
            self.url, data=data, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
            return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ModelError(f"model endpoint returned HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelError(
                f"could not reach model endpoint at {self.url}: {exc}"
            ) from None
        except (ValueError, UnicodeError):
            raise ModelError("model endpoint returned invalid JSON") from None

    def _tools_payload(self) -> List[Dict[str, Any]]:
        payload: List[Dict[str, Any]] = []
        for t in self.client.list_tools():
            payload.append(
                {
                    "type": "function",
                    "function": {
                        "name": t.get("name", ""),
                        "description": t.get("description", ""),
                        "parameters": t.get(
                            "inputSchema", {"type": "object", "properties": {}}
                        ),
                    },
                }
            )
        return payload

    def run(
        self,
        prompt: str,
        *,
        budget: Optional[Budget] = None,
        max_turns: int = 10,
    ) -> Trace:
        """Run the loop and return a tracegate-format :class:`Trace`.

        ``budget`` (if given) is enforced during the run and may raise
        :class:`ToolNotAllowed` / :class:`BudgetExceeded`. ``max_turns`` is a
        hard safety cap that produces a terminal ``error`` step if the model
        never stops calling tools.
        """
        trace = Trace()
        trace.push("meta", content="model=" + self.model)
        trace.push("user", content=prompt)

        messages: List[Dict[str, Any]] = []
        if self.system_prompt:
            messages.append({"role": "system", "content": self.system_prompt})
        messages.append({"role": "user", "content": prompt})

        tools_payload = self._tools_payload()

        span_no = 0
        total_pt = 0
        total_ct = 0
        total_latency = 0.0
        total_cost = 0.0

        def finish(final: bool) -> Trace:
            trace.push(
                "usage",
                prompt_tokens=total_pt,
                completion_tokens=total_ct,
                latency_ms=round(total_latency, 3),
                cost_usd=round(total_cost, 6),
            )
            if not final:
                trace.push("error", content="max_turns reached without a final answer")
            return trace

        for turn in range(max_turns):
            if budget is not None:
                budget.record(turns=1)

            payload: Dict[str, Any] = {"model": self.model, "messages": messages}
            if tools_payload:
                payload["tools"] = tools_payload

            t0 = time.perf_counter()
            response = self._post(payload)
            latency_ms = (time.perf_counter() - t0) * 1000.0

            usage: Dict[str, Any] = {}
            if isinstance(response, dict) and isinstance(response.get("usage"), dict):
                usage = response["usage"]
            pt = int(usage.get("prompt_tokens", 0) or 0)
            ct = int(usage.get("completion_tokens", 0) or 0)
            cost = float(usage.get("cost_usd", 0.0) or 0.0)
            total_pt += pt
            total_ct += ct
            total_latency += latency_ms
            total_cost += cost
            if budget is not None:
                budget.record(
                    prompt_tokens=pt,
                    completion_tokens=ct,
                    latency_ms=latency_ms,
                    cost_usd=cost,
                )

            try:
                message = response["choices"][0]["message"]
            except (KeyError, IndexError, TypeError) as exc:
                raise ModelError(
                    "malformed chat completion: missing choices[0].message"
                ) from exc

            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                content = message.get("content") or ""
                citations = message.get("citations") or []
                trace.push("assistant", content=content, citations=list(citations))
                return finish(final=True)

            assistant_msg: Dict[str, Any] = {
                "role": "assistant",
                "content": message.get("content"),
                "tool_calls": [],
            }
            dispatch: List[Dict[str, Any]] = []
            for i, tc in enumerate(tool_calls):
                fn = tc.get("function") or {}
                name = fn.get("name") or ""
                raw_args = fn.get("arguments", {})
                args = _parse_arguments(raw_args)
                call_id = tc.get("id") or f"call_{turn}_{i}"
                args_str = raw_args if isinstance(raw_args, str) else json.dumps(args)
                assistant_msg["tool_calls"].append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": name, "arguments": args_str},
                    }
                )
                dispatch.append({"id": call_id, "name": name, "args": args})
            messages.append(assistant_msg)

            for d in dispatch:
                name, args, call_id = d["name"], d["args"], d["id"]
                if budget is not None:
                    budget.check_tool(name)
                trace.push("tool_call", name=name, arguments=args)
                try:
                    result = self.client.call_tool(name, args)
                    is_error = bool(result.get("isError"))
                    text = extract_text(result)
                except Exception as exc:  # e.g. MCPError -> recorded, loop continues
                    is_error = True
                    text = f"tool error: {exc}"
                span_no += 1
                span_id = f"span-{span_no}"
                trace.push("tool_result", name=name, content=text)
                trace.push(
                    "retrieval",
                    spans=[{"id": span_id, "source": name, "text": text}],
                )
                if is_error:
                    trace.push("error", content=f"tool '{name}' reported an error")
                messages.append(
                    {"role": "tool", "tool_call_id": call_id, "content": text}
                )

        return finish(final=False)
