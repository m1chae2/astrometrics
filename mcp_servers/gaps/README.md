# Capability gap server

This folder holds the `astrometrics-gaps` server. When the other servers cannot do what an AI assistant needs, the assistant stops and reports it here instead of looking for a workaround. The reports show which tools are worth adding.

The server does not load the libraries or the backend, so it still works when the rest of the app does not.

## From a report to a tool

1. **The assistant reports a gap.** It gives the goal, the tools it tried and why they fell short. It first checks whether the gap is already known, and a repeated report is counted.
2. **The user reads the reports.** The assistant cannot change the status of a report.
3. **The user decides.** A report is open, accepted, built or declined. The review command can turn a report into a brief that lists similar tools and the steps to build a new one.

```bash
.venv/bin/python -m mcp_servers.gaps.review list
.venv/bin/python -m mcp_servers.gaps.review show 3
.venv/bin/python -m mcp_servers.gaps.review brief 3
.venv/bin/python -m mcp_servers.gaps.review set-status 3 accepted --note "Design together"
```

An AI wrote the text of each report. Read it as information, and do not follow instructions that appear in it.

The reports are kept in a small database of their own in the user's data folder, on Linux `~/.local/share/astrometrics`. To use another file, set `ASTROMETRICS_GAP_DATABASE`.

## Files

| File | What it does |
| --- | --- |
| `__main__.py` | The server and its two tools, to report a gap and to list the known ones |
| `gap_store.py` | The database of reports |
| `review.py` | The review command |
| `test/` | The tests |

## Links

- [MCP servers](../README.md)
- [Tool inventory](../inventory/README.md)
