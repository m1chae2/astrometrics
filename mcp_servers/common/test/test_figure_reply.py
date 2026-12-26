"""Tests that a plot tool's figure is sent back as a picture.

A figure sent as text reads ``Figure(1600x900)``. These tests register a
tool that returns a matplotlib figure and check the reply is a PNG image
plus a short description, and that the figure is closed afterwards.
"""

import asyncio
import base64

import matplotlib.pyplot as plt

from mcp_servers.common.tool_registry import ToolRegistry

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def test_a_figure_comes_back_as_a_png_and_is_closed() -> None:
    """The reply holds an image block and the figure is released."""
    registry = ToolRegistry()

    @registry.register("make_plot", "Draw a plot.", {"type": "object", "properties": {}, "required": []})
    def make_plot() -> object:
        """Draw a small plot.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            A figure with one titled panel.
        """
        figure, axis = plt.subplots(figsize=(4, 3))
        axis.plot([1, 2, 3], [3, 1, 2])
        axis.set_title("Light curve")
        return figure

    before = len(plt.get_fignums())
    reply = asyncio.run(registry.execute("make_plot", {}))
    kinds = [block.type for block in reply]
    assert kinds == ["image", "text"]
    assert base64.b64decode(reply[0].data).startswith(PNG_SIGNATURE)
    assert "Light curve" in reply[1].text
    assert len(plt.get_fignums()) == before


def test_importing_the_server_schedule_selects_the_agg_backend() -> None:
    """A fresh process that imports the shared package uses Agg, not Tk."""
    import os
    import subprocess  # ruff: ignore[suspicious-subprocess-import]
    import sys

    environment = {key: value for key, value in os.environ.items() if key != "MPLBACKEND"}
    environment["DISPLAY"] = ":99"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import mcp_servers.common.server, matplotlib; print(matplotlib.get_backend())",
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip().lower() == "agg"


def test_a_figure_is_drawn_from_a_worker_thread() -> None:
    """The picture is made when the tool runs off the main thread."""
    import threading

    from mcp_servers.common.tool_registry import _figure_as_image

    figure, axis = plt.subplots(figsize=(3, 2))
    axis.plot([1, 2], [1, 2])
    replies: list[object] = []
    thread = threading.Thread(target=lambda: replies.append(_figure_as_image(figure)))
    thread.start()
    thread.join()
    assert replies
    assert base64.b64decode(replies[0][0].data).startswith(PNG_SIGNATURE)
