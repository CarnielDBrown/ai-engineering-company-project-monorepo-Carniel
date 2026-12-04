"""Regression checks for the LangGraph to MCP migration."""

from pathlib import Path


def test_agent_graph_has_no_direct_external_tool_import():
    source = Path("services/api/agent_graph.py").read_text(encoding="utf-8")

    assert "agent_tools" not in source
    assert "lookup_ticket" not in source or "call_mcp_tool" in source
    assert "mcp_client" in source
    assert "call_mcp_tool" in source


def test_mcp_client_configures_streamable_http_and_bearer(monkeypatch):
    import sys

    sys.path.insert(0, "mcps/healthcore-company-tools")
    import mcp_client

    monkeypatch.setenv("HEALTHCORE_MCP_URL", "https://example.example/mcp")
    monkeypatch.setenv("MCP_ACCESS_TOKEN", "test-token")

    config = mcp_client._mcp_config()

    assert config["healthcore"]["transport"] == "streamable_http"
    assert config["healthcore"]["url"] == "https://example.example/mcp"
    assert config["healthcore"]["headers"]["Authorization"] == "Bearer test-token"
