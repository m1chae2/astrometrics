# UI MCP server

This folder holds the `astrometrics-ui` server. It lets an AI assistant check the code of the app's screens. MCP (Model Context Protocol) is a standard way to give an AI program a list of tools that it can call.

The server has four tools: they run the tests, check the types, try the build, and look for accessibility problems. Each tool runs a fixed command, so the assistant cannot send a command of its own.

After changing a file in `src/`, run `npm run build` in this folder. The assistant's settings start the compiled copy in `dist/`.

## Files

| File | What it does |
| --- | --- |
| `src/index.ts` | Starts the server and lists its tools |
| `src/tools.ts` | Runs the four checks |
| `src/profile.ts` | Decides which tools are offered. A tool without a reviewed entry is not offered |
| `src/profileRules.ts` | The rules, copied from the Python servers by a script. Do not edit it by hand |
| `tool_manifest.json` | The reviewed list of tools, written by a script. Do not edit it by hand |
| `tests/` | The tests |

## Links

- [MCP servers](../../mcp_servers/README.md), which explain the rules and the scripts
- [Tool inventory](../../mcp_servers/inventory/README.md)
