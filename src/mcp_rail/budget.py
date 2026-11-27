"""Run-time governance for agent loops: tool policy + resource budgets.

A :class:`Budget` is consulted *during* :meth:`AgentLoop.run`. ``check_tool``
raises :class:`ToolNotAllowed` before a disallowed tool is dispatched;
``record`` accumulates measured turns/tokens/latency/cost and raises
:class:`BudgetExceeded` as soon as any configured cap is crossed. ``check``
returns a measured-vs-cap dict for every dimension.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


class ToolNotAllowed(Exception):
    """Raised when a tool is rejected by the Budget's allow/deny policy."""


class BudgetExceeded(Exception):
    """Raised when a measured resource exceeds its configured cap."""


@dataclass
class Budget:
    """Tool policy and hard resource caps, enforced during a run.

    A cap of ``0`` means "unlimited". ``allowed_tools`` empty means "allow all";
    otherwise it is an allow-list. ``denied_tools`` always wins over the
    allow-list.
    """

    allowed_tools: List[str] = field(default_factory=list)
    denied_tools: List[str] = field(default_factory=list)
    max_turns: int = 0
    max_tokens: int = 0
    max_latency_ms: float = 0.0
    max_cost_usd: float = 0.0

    def __post_init__(self) -> None:
        self.allowed_tools = list(self.allowed_tools or [])
        self.denied_tools = list(self.denied_tools or [])
        # Measured values (not dataclass fields; reset on construction).
        self.turns = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.latency_ms = 0.0
        self.cost_usd = 0.0

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def check_tool(self, name: str) -> bool:
        """Return True if ``name`` is permitted, else raise ToolNotAllowed."""
        if name in self.denied_tools:
            raise ToolNotAllowed(f"tool {name!r} is on the deny-list")
        if self.allowed_tools and name not in self.allowed_tools:
            raise ToolNotAllowed(f"tool {name!r} is not on the allow-list")
        return True

    def record(
        self,
        *,
        turns: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: float = 0.0,
        cost_usd: float = 0.0,
    ) -> Dict[str, Any]:
        """Add measured usage and enforce caps (raises BudgetExceeded)."""
        self.turns += turns
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.latency_ms += latency_ms
        self.cost_usd += cost_usd
        self._enforce()
        return self.check()

    def _enforce(self) -> None:
        if self.max_turns and self.turns > self.max_turns:
            raise BudgetExceeded(
                f"turn budget exceeded: {self.turns} > {self.max_turns}"
            )
        if self.max_tokens and self.tokens > self.max_tokens:
            raise BudgetExceeded(
                f"token budget exceeded: {self.tokens} > {self.max_tokens}"
            )
        if self.max_latency_ms and self.latency_ms > self.max_latency_ms:
            raise BudgetExceeded(
                f"latency budget exceeded: {self.latency_ms:.1f}ms > "
                f"{self.max_latency_ms}ms"
            )
        if self.max_cost_usd and self.cost_usd > self.max_cost_usd:
            raise BudgetExceeded(
                f"cost budget exceeded: ${self.cost_usd:.6f} > "
                f"${self.max_cost_usd:.6f}"
            )

    def check(self) -> Dict[str, Any]:
        """Return measured-vs-cap for every governed dimension."""
        return {
            "turns": {"measured": self.turns, "cap": self.max_turns},
            "tokens": {"measured": self.tokens, "cap": self.max_tokens},
            "latency_ms": {
                "measured": round(self.latency_ms, 3),
                "cap": self.max_latency_ms,
            },
            "cost_usd": {
                "measured": round(self.cost_usd, 6),
                "cap": self.max_cost_usd,
            },
        }
