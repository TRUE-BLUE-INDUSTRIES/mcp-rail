"""Tests for the stdio JSON-RPC MCP client."""

import sys

import pytest

from mcp_rail import MCPClient, MCPError, extract_text


# --- framing / handshake (probe server) ---------------------------------
def test_jsonrpc_framing_is_2_0(probe):
    c = probe["client"]
    c.initialize()
    c.list_tools()
    c.call_tool("echo", {})
    msgs = probe["messages"]()
    assert msgs, "probe server should have logged the requests"
    assert all(m.get("jsonrpc") == "2.0" for m in msgs)


def test_request_ids_are_incremental(probe):
    c = probe["client"]
    c.initialize()
    c.list_tools()
    c.call_tool("echo", {})
    ids = [m["id"] for m in probe["messages"]() if "id" in m]
    assert ids == [1, 2, 3]


def test_initialized_notification_has_no_id(probe):
    c = probe["client"]
    c.initialize()
    # A follow-up request guarantees the probe has read (and logged) the
    # notification line before we inspect the log.
    c.list_tools()
    notes = [
        m for m in probe["messages"]() if m.get("method") == "notifications/initialized"
    ]
    assert len(notes) == 1
    assert "id" not in notes[0]
    assert notes[0]["jsonrpc"] == "2.0"


def test_initialize_params(probe):
    c = probe["client"]
    c.initialize()
    init = next(m for m in probe["messages"]() if m.get("method") == "initialize")
    assert init["params"]["protocolVersion"]
    assert init["params"]["clientInfo"]["name"] == "mcp-rail"
    assert "capabilities" in init["params"]


def test_tools_list_and_call_params(probe):
    c = probe["client"]
    c.initialize()
    c.list_tools()
    c.call_tool("echo", {"x": 1})
    msgs = probe["messages"]()
    call = next(m for m in msgs if m.get("method") == "tools/call")
    assert call["params"] == {"name": "echo", "arguments": {"x": 1}}


# --- spec server behaviour ----------------------------------------------
def test_initialize_returns_server_info(make_client):
    c = make_client()
    result = c.initialize()
    assert result["serverInfo"]["name"] == "spec-server"
    assert result["capabilities"]["tools"]["listChanged"] is False


def test_list_tools_returns_three_tools(make_client):
    c = make_client()
    c.initialize()
    names = [t["name"] for t in c.list_tools()]
    assert names == ["search_specs", "get_document", "calculator"]


def test_tools_have_input_schema(make_client):
    c = make_client()
    c.initialize()
    for t in c.list_tools():
        assert t["inputSchema"]["type"] == "object"


def test_call_tool_search_specs(make_client):
    c = make_client()
    c.initialize()
    result = c.call_tool("search_specs", {"query": "fire rating"})
    text = extract_text(result)
    assert "matches" in text
    assert "Gypsum Board" in text


def test_call_tool_get_document(make_client):
    c = make_client()
    c.initialize()
    text = extract_text(c.call_tool("get_document", {"doc_id": "092900"}))
    assert "type X board" in text


def test_call_tool_calculator(make_client):
    c = make_client()
    c.initialize()
    text = extract_text(c.call_tool("calculator", {"expression": "2+3*4"}))
    assert '"result": 14' in text


def test_extract_text_from_result():
    assert extract_text(
        {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}
    ) == "a\nb"
    assert '"a": 1' in extract_text({"structuredContent": {"a": 1}})


# --- errors / timeouts / shutdown ---------------------------------------
def test_error_response_raises_mcperror(probe):
    with pytest.raises(MCPError) as ei:
        probe["client"].request("fail")
    assert "deliberate failure" in str(ei.value)


def test_timeout_raises_mcperror(probe):
    with pytest.raises(MCPError, match="timeout"):
        probe["client"].request("hang", timeout=0.3)


def test_unknown_method_raises_mcperror(make_client):
    c = make_client()
    with pytest.raises(MCPError, match="method not found"):
        c.request("does_not_exist")


def test_close_terminates_server(make_client):
    c = make_client()
    c.start()
    proc = c._proc
    assert proc is not None and proc.poll() is None
    c.close()
    assert proc.poll() is not None


def test_close_is_idempotent(make_client):
    c = make_client()
    c.initialize()
    c.close()
    c.close()  # must not raise


def test_context_manager_closes(spec_server_path):
    with MCPClient.from_script(spec_server_path) as c:
        c.initialize()
        assert len(c.list_tools()) == 3
    assert c._proc is None
