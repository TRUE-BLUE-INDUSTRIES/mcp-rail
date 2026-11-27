"""Trace dataclasses matching the tracegate JSONL format.

One JSON object per line. Valid step types::

    user, retrieval, tool_call, tool_result, assistant, usage, meta, error

Optional step fields: ``content``, ``name``, ``arguments``, ``spans``
(a list of ``{"id", "source", "text"}`` dicts), ``citations`` (a list of span
ids), ``prompt_tokens``, ``completion_tokens``, ``latency_ms``, ``cost_usd``.

``Step.to_dict()`` omits any field that is empty / at its default, keeping
traces compact and unambiguous. ``Trace.load`` treats its argument strictly as
a filesystem path; raw JSONL text must go to ``Trace.from_jsonl`` instead (we
deliberately never stat/is_file arbitrary input, because a large JSONL string
would raise ENAMETOOLONG on POSIX).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

STEP_TYPES = frozenset(
    {
        "user",
        "retrieval",
        "tool_call",
        "tool_result",
        "assistant",
        "usage",
        "meta",
        "error",
    }
)


@dataclass
class Step:
    """A single tracegate step."""

    type: str = ""
    content: str = ""
    name: str = ""
    arguments: Dict[str, Any] = field(default_factory=dict)
    spans: List[Dict[str, Any]] = field(default_factory=list)
    citations: List[str] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON-ready dict, omitting empty/default fields."""
        out: Dict[str, Any] = {"type": self.type}
        if self.content:
            out["content"] = self.content
        if self.name:
            out["name"] = self.name
        if self.arguments:
            out["arguments"] = self.arguments
        if self.spans:
            out["spans"] = self.spans
        if self.citations:
            out["citations"] = self.citations
        if self.prompt_tokens:
            out["prompt_tokens"] = self.prompt_tokens
        if self.completion_tokens:
            out["completion_tokens"] = self.completion_tokens
        if self.latency_ms:
            out["latency_ms"] = self.latency_ms
        if self.cost_usd:
            out["cost_usd"] = self.cost_usd
        return out

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Step":
        return cls(
            type=str(d.get("type", "") or ""),
            content=str(d.get("content", "") or ""),
            name=str(d.get("name", "") or ""),
            arguments=dict(d.get("arguments") or {}),
            spans=list(d.get("spans") or []),
            citations=list(d.get("citations") or []),
            prompt_tokens=int(d.get("prompt_tokens", 0) or 0),
            completion_tokens=int(d.get("completion_tokens", 0) or 0),
            latency_ms=float(d.get("latency_ms", 0) or 0),
            cost_usd=float(d.get("cost_usd", 0) or 0),
        )


@dataclass
class Trace:
    """An ordered list of :class:`Step` objects."""

    steps: List[Step] = field(default_factory=list)

    def push(self, type: str, **kwargs: Any) -> Step:
        """Append a step built from ``type`` + keyword fields and return it."""
        step = Step(type=type, **kwargs)
        self.steps.append(step)
        return step

    def add(self, step: Any) -> Step:
        """Append a :class:`Step` or a step dict and return the Step."""
        if isinstance(step, dict):
            step = Step.from_dict(step)
        self.steps.append(step)
        return step

    def __len__(self) -> int:
        return len(self.steps)

    def by_type(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for s in self.steps:
            counts[s.type] = counts.get(s.type, 0) + 1
        return counts

    def to_jsonl(self) -> str:
        """Serialize to tracegate JSONL (one object per line, trailing newline)."""
        lines = [json.dumps(s.to_dict(), ensure_ascii=False) for s in self.steps]
        return "\n".join(lines) + ("\n" if lines else "")

    @classmethod
    def from_jsonl(cls, text: str) -> "Trace":
        """Parse tracegate JSONL *text* (this never touches the filesystem)."""
        if isinstance(text, bytes):
            text = text.decode("utf-8")
        steps: List[Step] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            steps.append(Step.from_dict(json.loads(line)))
        return cls(steps=steps)

    def save(self, path: Any) -> Path:
        """Write this trace to ``path``, creating parent directories."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.to_jsonl(), encoding="utf-8")
        return p

    @classmethod
    def load(cls, path: Any) -> "Trace":
        """Read a trace from a filesystem ``path``."""
        text = Path(path).read_text(encoding="utf-8")
        return cls.from_jsonl(text)

    def validate(self) -> List[str]:
        """Return a list of format problems (empty list == valid)."""
        errors: List[str] = []
        span_ids = set()
        for i, s in enumerate(self.steps):
            if s.type not in STEP_TYPES:
                errors.append(f"step {i}: unknown type {s.type!r}")
            for sp in s.spans:
                if not isinstance(sp, dict) or not sp.get("id"):
                    errors.append(f"step {i}: span missing 'id'")
                else:
                    span_ids.add(sp.get("id"))
                if not isinstance(sp, dict) or not sp.get("text"):
                    errors.append(f"step {i}: span missing 'text'")
        for i, s in enumerate(self.steps):
            for c in s.citations:
                if c not in span_ids:
                    errors.append(f"step {i}: citation {c!r} has no matching span")
        return errors
