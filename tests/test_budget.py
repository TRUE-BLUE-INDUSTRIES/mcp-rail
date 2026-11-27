"""Tests for the run-time Budget policy and caps."""

import pytest

from mcp_rail import Budget, BudgetExceeded, ToolNotAllowed


def test_default_allows_any_tool():
    assert Budget().check_tool("anything") is True


def test_denied_tool_raises():
    with pytest.raises(ToolNotAllowed):
        Budget(denied_tools=["danger"]).check_tool("danger")


def test_allowlist_blocks_unlisted():
    b = Budget(allowed_tools=["safe"])
    assert b.check_tool("safe") is True
    with pytest.raises(ToolNotAllowed):
        b.check_tool("other")


def test_denied_overrides_allowlist():
    b = Budget(allowed_tools=["x"], denied_tools=["x"])
    with pytest.raises(ToolNotAllowed):
        b.check_tool("x")


def test_check_structure():
    c = Budget(max_turns=3, max_tokens=100, max_latency_ms=50.0, max_cost_usd=1.0).check()
    assert set(c) == {"turns", "tokens", "latency_ms", "cost_usd"}
    assert c["turns"] == {"measured": 0, "cap": 3}
    assert all("measured" in v and "cap" in v for v in c.values())


def test_record_accumulates():
    b = Budget()
    b.record(turns=1, prompt_tokens=10, completion_tokens=5, latency_ms=2.0, cost_usd=0.1)
    b.record(turns=2, prompt_tokens=1, completion_tokens=1, latency_ms=3.0, cost_usd=0.2)
    assert b.turns == 3
    assert b.tokens == 17
    assert b.latency_ms == 5.0
    assert round(b.cost_usd, 3) == 0.3


def test_tokens_property():
    b = Budget()
    b.record(prompt_tokens=7, completion_tokens=8)
    assert b.tokens == 15


def test_turn_cap_exceeded():
    b = Budget(max_turns=1)
    b.record(turns=1)
    with pytest.raises(BudgetExceeded, match="turn"):
        b.record(turns=1)


def test_token_cap_exceeded():
    b = Budget(max_tokens=10)
    with pytest.raises(BudgetExceeded, match="token"):
        b.record(prompt_tokens=8, completion_tokens=5)


def test_latency_cap_exceeded():
    b = Budget(max_latency_ms=10.0)
    with pytest.raises(BudgetExceeded, match="latency"):
        b.record(latency_ms=11.0)


def test_cost_cap_exceeded():
    b = Budget(max_cost_usd=0.5)
    with pytest.raises(BudgetExceeded, match="cost"):
        b.record(cost_usd=0.6)


def test_unlimited_by_default():
    b = Budget()
    b.record(turns=1000, prompt_tokens=10**6, latency_ms=10**6, cost_usd=10**6)
    assert b.check()["turns"]["cap"] == 0


def test_check_after_record_reflects_measured():
    b = Budget(max_turns=5, max_tokens=100)
    b.record(turns=2, prompt_tokens=40)
    c = b.check()
    assert c["turns"]["measured"] == 2
    assert c["tokens"]["measured"] == 40
