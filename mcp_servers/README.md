# MCP servers

This folder holds the servers that let an AI assistant use Astrometrics. MCP (Model Context Protocol) is a standard way to give an AI program a list of tools that it can call. The assistant can look things up, calculate and measure, and can start the same processing jobs as the app's own buttons. It cannot command the telescope, change settings or delete data.

## The servers

| Server | Folder | What it offers |
| --- | --- | --- |
| `astrometricslib-core` | `astrometrics_core/` | Targets, stars, frames, stacks, calibration frames, quality checks and charts |
| `wayfindinglib-core` | [`wayfinding_core/`](wayfinding_core/README.md) | Planning, how the equipment did on past nights, and the files on the telescope computer |
| `astrometrics-backend` | [`backend/`](backend/README.md) | The running app: its status, its view, its jobs and the live equipment |
| `astrometrics-gaps` | [`gaps/`](gaps/README.md) | Reports of what the tools cannot do |
| `astrometrics-ui` | [`ui/mcp/`](../ui/mcp/README.md) | Checks of the code of the app's screens |

An AI program normally starts the servers itself. To start one by hand, name its folder: `.venv/bin/python -m mcp_servers.gaps`. The servers need the optional `mcp` packages, which `build/linux/setup_venv.sh` installs.

## How a tool call works

1. **The tools are found.** A library server reads the public methods of its library and offers each one as a tool.
2. **The rules are applied.** Each server has a reviewed list, `tool_manifest.json`. A tool that is not on the list, or is not marked to keep, is not offered. A new library method therefore stays hidden until a person reviews it. Methods that delete are never offered.
3. **The request is prepared.** The assistant sends plain text and numbers. The server checks them and turns a name, such as M 13, into the target it stands for.
4. **The work is done.** A quick call answers at once. A slow one becomes a job, and the assistant asks for its result later.
5. **The reply is fitted.** A reply that is too long is shortened, with a note that says what was left out.

Work that writes to the library, such as stacking, runs in the app as the app's own job. The app must be running for these tools. A slow lookup runs in the server instead, so the app lists its job but cannot stop it.

## Changing the tools

Do not edit `tool_manifest.json` by hand. Record the decision in the [tool inventory](inventory/README.md), and then write the lists and the settings of the AI programs:

```bash
.venv/bin/python -m mcp_servers.inventory --write-runtime-manifests
.venv/bin/python build/mcp/generate_client_configs.py
```

## Shared code

The servers use only the public names of the two libraries.

| Path | What it does |
| --- | --- |
| `common/profile.py` | The rules for which tools are offered |
| `common/reflection.py`, `common/tool_registry.py` | Turn library methods into tools and run them |
| `common/resolvers.py`, `common/input_models.py`, `common/frame_choice_form.py` | Turn a request into targets, settings and frames |
| `common/reply_budget.py`, `common/field_selection.py` | Keep replies short |
| `common/app_job_tools.py` | Names the tools that must run through the app |
| `common/tool_errors.py` | Turns a failure into a clear reply |
| `common/server.py`, `common/plot_backend.py` | The loop every Python server runs, and drawing without a window |
| `devtools/` | A check that the library's data can be sent as text |
| `inventory/` | The decision about every tool |

## Links

- [Overview](../documentation/introduction/overview.md)
- [Using the libraries](../documentation/api/using_the_libraries.md)
- [The .claude folder](../.claude/README.md), which explains how Claude Code starts the servers
