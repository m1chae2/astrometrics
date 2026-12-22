# Tool inventory

This folder records a decision about every tool that an AI assistant could be given. Some tools only read data. Others change the library, move the telescope or run code. A person reads the code behind each tool and decides whether an assistant may use it.

## How it works

1. The script collects the tools of the two library servers, the backend server and the UI server. It does not call any of them or connect to the telescope.
2. It guesses the class of each tool from its name and description.
3. It adds the decisions from `tool_dispositions.py`, and reports a tool without a decision or a decision without a tool as a problem.
4. It writes a draft and a report for review in the user's cache folder. It also lists permissions in the Claude settings that name a tool that no longer exists.

```bash
.venv/bin/python -m mcp_servers.inventory
.venv/bin/python -m mcp_servers.inventory --write-runtime-manifests
```

The second command also writes the `tool_manifest.json` of each server, the list that the server reads when it starts.

When a library method is added or renamed, add or rename its row in `tool_dispositions.py`. Until then the tool is not offered and a test fails.

## Classes

| Class | Meaning | Offered |
| --- | --- | --- |
| `observe` | Reads data or status | Yes |
| `compute` | Calculates or draws from existing data | Yes |
| `ingest` | Brings data from the telescope into the library | Yes |
| `process` | Runs the app's own processing, as its buttons do | Yes |
| `ui-control` | Changes what the app shows | Yes |
| `develop` | Runs the project's tests and builds | Yes |
| `author` | Saves a new file for the user to review | Yes |
| `change-data` | Changes stored data or settings | No |
| `actuate` | Moves or changes equipment | No |
| `safe-stop` | Stops equipment | No |
| `unrestricted` | Runs any code or any backend call | No |
| `unclassified` | Not yet classified by a person | No |

A tool is offered only when its class allows it and its decision is `keep`. The other decisions are `fix` (needs a change first), `withhold` (never for an assistant), `drop` (not needed) and `undecided`. A tool marked `keep` can also be blocked for a time because of a known problem.

## Files

| File | What it does |
| --- | --- |
| `tool_dispositions.py` | The decision about each tool, with a short reason |
| `tool_inventory.py` | Collects and classifies the tools and writes the lists |
| `__main__.py` | Starts the script |
| `test/` | The tests |

## Links

- [MCP servers](../README.md)
- [Capability gap server](../gaps/README.md)
