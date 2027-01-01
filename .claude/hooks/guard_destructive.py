#!/usr/bin/env python3
"""Purpose: Ask before Claude Code deletes real data, and refuse forced pushes.

Description: A PreToolUse hook for the Bash tool. It reads the pending
command from stdin and, if it looks like it deletes catalog records, files or
database rows (a ``:delete`` RPC call, SQL DELETE/DROP, ``rm -r`` and the
like), answers "ask" so the person must approve it, even in auto mode. A
forced push would overwrite history on GitHub, so it is refused outright.
Everything else passes through untouched.
"""

import json
import re
import sys

DESTRUCTIVE_PATTERNS = [
    r"api/rpc.*[\"']method[\"']\s*:\s*[\"'][^\"']*(delete|remove|purge|reset|clear)",
    r"\b(delete|drop)\s+(from|table)\b",
    r"\bsqlite3\b.*\b(delete|drop|update)\b",
    r"\brm\s+(-[a-zA-Z]*[rf]|--recursive|--force)",
    r"\bfind\b.*-delete\b",
    r"\bgit\s+(clean|reset\s+--hard|checkout\s+--|restore)\b",
]

# A push with --force (also --force-with-lease), a short option holding f, or a
# "+" in front of the branch. The search ends where the next command begins.
FORCED_PUSH = r"\bgit\b[^|;&\n]*\bpush\b[^|;&\n]*\s(--force|-[a-zA-Z]*f[a-zA-Z]*\b|[\"']?\+)"


def main() -> None:
    """Read the hook input, refuse a forced push and ask about deletions."""
    command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
    if re.search(FORCED_PUSH, command):
        print(
            json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "A forced push rewrites history on GitHub. Push normally.",
                }
            })
        )
        return
    for pattern in DESTRUCTIVE_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE | re.DOTALL):
            print(
                json.dumps({
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": (
                            "This command looks like it deletes real data. Confirm it is what was asked for."
                        ),
                    }
                })
            )
            return


if __name__ == "__main__":
    main()
