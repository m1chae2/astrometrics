---
paths:
  - "backend/**"
  - "mcp_servers/**"
---

# Backend and MCP servers

- `backend/services/` holds the state and the work. It never imports `backend.container` or `backend.routers`.
- `backend/routers/` only registers and serializes (`/api/rpc`, the WebSockets). No logic there. Start-up work is in `backend/startup.py`.
- Everything the apps may use is declared in `backend/public_interface.py`. It also holds `AstrometricsApp`, the one Python client for the backend.
- `mcp_servers/` uses the libraries' public names. Its backend server calls the running app through `AstrometricsApp` and imports only the backend's guard functions. The backend never imports `mcp_servers`.
- Each MCP server offers only the tools in its `tool_manifest.json`, under the one profile `investigator`. After a change, run `.venv/bin/python build/mcp/generate_client_configs.py`.
- To find where a fault sits, call `app_status`. A quick and healthy answer points to the screens. An error or a hang points to the backend. Check calculations with the `astrometricslib-core` and `wayfindinglib-core` tools.
