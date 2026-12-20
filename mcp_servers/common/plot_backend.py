"""Purpose: Make every MCP server draw plots with matplotlib's Agg backend.

Description: The servers only render PNGs, and a tool runs in a worker
thread. An interactive backend such as TkAgg needs the main thread's event
loop, so a figure drawn from a worker thread fails with "main thread is not
in main loop". Agg draws to memory and works in any thread. `server.py`
imports this module, so it runs before any tool code draws a figure.
"""

try:
    import matplotlib

    matplotlib.use("Agg")
except ImportError:  # The gap server runs without the scientific libraries.
    pass
