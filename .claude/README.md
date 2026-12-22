# The .claude folder

This folder sets up Claude Code for this repository. It holds the rules Claude follows, its skills and agents, two hooks (scripts that run by themselves) and its permissions. The [`.agent/` folder](../.agent/README.md) does the same for Gemini.

Follow the rules for working on the code in [`CLAUDE.md`](CLAUDE.md) and [`AGENTS.md`](AGENTS.md). Run every script with the project's virtual environment, for example `.venv/bin/python script.py`.

## Rules for this folder

- **Keep the shared files the same.** `AGENTS.md`, the three skills marked as shared and the two workflows also exist in `.agent/`. When you edit one, make the same edit in the other folder. Tests fail when the copies differ.
- **Do not edit generated files.** A script writes the files marked as generated, and also `.mcp.json`, `mcp_servers.json`, `.gemini/settings.json` and `ui/mcp/src/profileRules.ts`.
- **Read a workflow before you run it.** When a workflow is named, such as `/manage_mcp`, read the whole file first.
- **Do not commit** `worktrees/` or `.cc-writes/`, which Claude Code creates for its own use.

## Files

| Path | What it is |
| --- | --- |
| `CLAUDE.md` | Rules for Claude Code |
| `AGENTS.md` | Rules for any AI assistant. Shared |
| `settings.json` | Permissions and hooks for everyone |
| `settings.local.json` | One developer's own permissions. Git ignores it |
| `launch.json` | How to start the preview of the app's screens and of the documentation site |
| `companion.mcp.json` | The MCP servers for a companion session. Generated |
| `agents/investigator.md` | The companion agent, which can use only MCP tools. Generated |
| `agents/ccb-*.md` | The three reviewers of the change control board |
| `skills/answer-from-docs/` | How to answer questions from the documentation first. Shared |
| `skills/code-documentation-style/` | Style for READMEs outside `documentation/`. Shared |
| `skills/documentation-style/` | Style for `documentation/`, with the full conventions. Shared |
| `skills/change-control-board/` | How to run a change control board review |
| `workflows/manage_mcp.md` | How to stop and start the MCP servers by hand. Shared |
| `workflows/verify.md` | How to check and test each part of the repository. Shared |
| `hooks/guard_destructive.py` | Asks the user before a command that deletes data |
| `hooks/session-start.sh` | Prepares a cloud session |

## MCP servers

MCP (Model Context Protocol) servers give Claude tools for looking things up, measuring, and starting jobs in the app. No tool commands the telescope. A normal session starts all five servers. A companion session leaves out the one that tests the app's screens.

- To start a companion session, run `build/linux/run_ai_companion.sh`.
- After changing a tool list or the rules for offering tools, run `.venv/bin/python build/mcp/generate_client_configs.py`. Add `--check` to compare without writing.
- To read what an assistant reported as missing, run `.venv/bin/python -m mcp_servers.gaps.review list`.

## Change control board

The command `/change-control-board` reviews a plan, a document, a branch or a pull request. An astronomer, a software engineer and a technical architect review it at the same time, without changing anything. Claude then checks their claims against the code, asks the user to make the decisions that are theirs, and records the outcome in the reviewed document.

## Links

- [MCP servers](../mcp_servers/README.md)
- [The .agent folder](../.agent/README.md)
- [Contributing](../CONTRIBUTING.md)
