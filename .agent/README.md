# The .agent folder

This folder sets up Gemini for this repository. It holds the instructions Gemini reads, the skills and workflows it can follow, and its permissions. The [`.claude/` folder](../.claude/README.md) does the same for Claude Code.

Follow the rules for working on the code in [`AGENTS.md`](AGENTS.md). As the read-only observatory companion, follow [`GEMINI.md`](GEMINI.md). Run every script with the project's virtual environment, for example `.venv/bin/python script.py`.

## Rules for this folder

- **Keep the shared files the same.** `AGENTS.md`, the three skills and the two workflows also exist in `.claude/`. When you edit one, make the same edit in the other folder. Tests fail when the copies differ.
- **Read a workflow before you run it.** When a workflow is named, such as `/manage_mcp`, read the whole file first.
- **Do not edit `.gemini/settings.json`.** A script writes it, and Git ignores it. The script also tells Gemini to read this folder, because Gemini does not look here for `GEMINI.md` on its own.

## Files

| Path | What it is | Shared with `.claude/` |
| --- | --- | --- |
| `GEMINI.md` | Instructions for Gemini as the read-only companion | No |
| `AGENTS.md` | Rules for any AI assistant | Yes |
| `settings.json` | Permissions | No |
| `skills/answer-from-docs/` | How to answer questions from the documentation first | Yes |
| `skills/code-documentation-style/` | Style for READMEs outside `documentation/` | Yes |
| `skills/documentation-style/` | Style for `documentation/`, with the full conventions | Yes |
| `workflows/manage_mcp.md` | How to stop and start the MCP servers by hand | Yes |
| `workflows/verify.md` | How to check and test each part of the repository | Yes |

Git ignores `scheduled_tasks.lock` and `skills/scratch/`, which are local files.

## Links

- [The .claude folder](../.claude/README.md), which explains the MCP servers and the script that writes the settings
- [MCP servers](../mcp_servers/README.md)
