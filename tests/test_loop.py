"""Tests for the AgentLoop tool-calling loop (real threaded http.server)."""

import pytest

from examples.mock_model import final_response, tool_call_response
from mcp_rail import AgentLoop, Budget, BudgetExceeded, ModelError, ToolNotAllowed


# --- responders ---------------------------------------------------------
def str_args_responder(messages, idx, state):
    if idx == 0:
        # arguments delivered as a JSON *string*
        return tool_call_response("calculator", '{"expression": "2+2"}')
    return final_response("The result is 4.", citations=["span-1"])


def dict_args_responder(messages, idx, state):
    if idx == 0:
        # arguments delivered as an already-decoded *dict*
        return {
            "model": "mock-model",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {
                                    "name": "calculator",
                                    "arguments": {"expression": "3*3"},
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 5},
        }
    return final_response("The result is 9.", citations=["span-1"])


def always_tool(messages, idx, state):
    return tool_call_response("calculator", {"expression": "1+1"})


def final_immediately(messages, idx, state):
    return final_response("All done.", citations=[])


def error_responder(messages, idx, state):
    return {"error": {"message": "boom", "type": "server_error"}}


def _loop(srv, client, **kw):
    return AgentLoop(srv.endpoint, "mock-model", client, timeout=10.0, **kw)


# --- endpoint normalization ---------------------------------------------
def test_build_url_v1():
    assert AgentLoop._build_url("http://h:1/v1") == "http://h:1/v1/chat/completions"


def test_build_url_full():
    url = "http://h:1/v1/chat/completions"
    assert AgentLoop._build_url(url) == url


def test_build_url_base():
    assert AgentLoop._build_url("http://h:1") == "http://h:1/v1/chat/completions"


# --- loop behaviour ------------------------------------------------------
def test_multi_turn_trace_step_types(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt")
    assert {
        "user",
        "tool_call",
        "tool_result",
        "retrieval",
        "assistant",
        "usage",
    } <= set(tr.by_type())


def test_str_arguments_parsed(model_server_factory, make_client):
    srv = model_server_factory(str_args_responder)
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt")
    calls = [s for s in tr.steps if s.type == "tool_call"]
    assert calls and calls[0].arguments == {"expression": "2+2"}


def test_dict_arguments_parsed(model_server_factory, make_client):
    srv = model_server_factory(dict_args_responder)
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt")
    calls = [s for s in tr.steps if s.type == "tool_call"]
    assert calls and calls[0].arguments == {"expression": "3*3"}


def test_final_answer_has_citations(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt")
    assistant = [s for s in tr.steps if s.type == "assistant"]
    assert assistant and assistant[0].citations == ["span-1"]


def test_assistant_content_nonempty(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt")
    assert any(s.type == "assistant" and s.content for s in tr.steps)


def test_usage_step_populated(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt")
    usage = [s for s in tr.steps if s.type == "usage"]
    assert usage and usage[0].prompt_tokens > 0


def test_system_prompt_in_first_request(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    _loop(srv, c, system_prompt="be brief").run("prompt")
    first = srv.state["requests"][0]["messages"]
    assert first[0] == {"role": "system", "content": "be brief"}
    assert first[1]["role"] == "user"


def test_second_request_includes_tool_message(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    _loop(srv, c).run("prompt")
    second = srv.state["requests"][1]["messages"]
    assert any(m.get("role") == "tool" for m in second)


def test_api_key_sent_but_not_logged(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    tr = _loop(srv, c, api_key="S3CR3T-XYZ").run("prompt")
    assert srv.state["headers"][0]["Authorization"] == "Bearer S3CR3T-XYZ"
    assert "S3CR3T-XYZ" not in tr.to_jsonl()


def test_no_api_key_no_auth_header(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    _loop(srv, c).run("prompt")
    assert srv.state["headers"][0]["Authorization"] == ""


def test_model_error_on_bad_status(model_server_factory, make_client):
    srv = model_server_factory(error_responder)
    c = make_client()
    c.initialize()
    with pytest.raises(ModelError):
        _loop(srv, c).run("prompt")


def test_max_turns_hard_cap_emits_error(model_server_factory, make_client):
    srv = model_server_factory(always_tool)
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt", max_turns=3)
    assert "error" in tr.by_type()
    assert "assistant" not in tr.by_type()


def test_immediate_final_no_tool_calls(model_server_factory, make_client):
    srv = model_server_factory(final_immediately)
    c = make_client()
    c.initialize()
    tr = _loop(srv, c).run("prompt")
    assert "tool_call" not in tr.by_type()
    assert "assistant" in tr.by_type()


def test_budget_denied_tool_raises(model_server_factory, make_client):
    srv = model_server_factory()
    c = make_client()
    c.initialize()
    budget = Budget(denied_tools=["search_specs"])
    with pytest.raises(ToolNotAllowed):
        _loop(srv, c).run("prompt", budget=budget)


def test_budget_turn_cap_raises(model_server_factory, make_client):
    srv = model_server_factory(always_tool)
    c = make_client()
    c.initialize()
    budget = Budget(max_turns=1)
    with pytest.raises(BudgetExceeded):
        _loop(srv, c).run("prompt", budget=budget, max_turns=3)
