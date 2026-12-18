"""Purpose: Keep the backend MCP tools from deleting real data.

Description: The backend MCP server can send RPC methods. One could delete
catalog records, so an AI client could get around the missing delete tools.
This module spots the obvious RPC names that do that and refuses them. It is
a guard against mistakes, not a security sandbox: a determined caller can
always find another way, which is why the app also keeps a copy of each
deleted record (see ``backend/services/data/deletion_archive.py``).
"""

DESTRUCTIVE_WORD_PREFIXES = ("delete", "remove", "purge", "drop", "rmtree", "unlink", "rmdir", "truncate")
"""RPC action names that start with one of these are refused."""


def destructive_rpc_reason(method: str) -> str | None:
    """Say why an RPC method name is refused, or `None` if it is fine.

    Parameters
    ----------
    method : `str`
        The JSON-RPC method name, such as ``"target:delete"``.

    Returns
    -------
    reason : `str` or `None`
        A message for the client, or `None` when the method may be called.
    """
    action = method.split(":")[-1].lower()
    if action.startswith(DESTRUCTIVE_WORD_PREFIXES):
        return (
            f"RPC method {method!r} deletes data and cannot be called through the MCP. Delete it in the app."
        )
    return None
