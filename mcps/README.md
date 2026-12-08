# `mcps` folder

This folder contains **Model Context Protocol (MCP) Servers** that expose tools, resources, and context to AI models and agents.

Each subfolder inside `mcps/` must correspond to **one specific MCP server** (for example: `database-mcp`, `github-mcp`) and include its own documentation.

- **Main purpose**: to centralize the servers that bridge the gap between AI models and the company's internal systems or data sources.
- **Recommendation**: document the tools and resources exposed by each MCP server.

## Server catalog

- [`healthcore-company-tools/`](./healthcore-company-tools/) — OAuth-protected Streamable HTTP MCP server for real incident create/status/lookup and inventory read operations. It exposes a controlled inventory-write rejection and is the approved LangGraph MCP migration target.

> _Spanish version: [README.es.md](./README.es.md)._
