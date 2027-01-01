"""Purpose: Numbered, centered tables and figures for the validation notebook.

Description: A notebook shows the last value of a cell. These helpers give
back a small object that draws itself centered, a table with its number and
caption above it, or the current figure with nothing printed.
"""

import base64
import io

import matplotlib.pyplot as plt


class CenteredTable:
    """A table with its number and caption above it, centered."""

    def __init__(self, number: int, caption: str, header: list[str], rows: list[list[str]]) -> None:
        """Keep the table's parts.

        Parameters
        ----------
        number : `int`
            The table's number in the notebook.
        caption : `str`
            What the table shows.
        header : `list` [`str`]
            The column names, markdown text.
        rows : `list` [`list` [`str`]]
            The cells, markdown text.
        """
        lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        lines += ["| " + " | ".join(row) + " |" for row in rows]
        title = f"**Table {number}.** {caption}"
        self.text = "\n".join(['<div align="center">', "", title, "", *lines, "", "</div>"])

    def _repr_markdown_(self) -> str:
        """Give the table as the notebook shows it.

        Returns
        -------
        markdown : `str`
            The centered table.
        """
        return self.text


class CenteredFigure:
    """A drawn figure, centered."""

    def __init__(self) -> None:
        """Take the current figure and close it."""
        buffer = io.BytesIO()
        plt.gcf().savefig(buffer, format="png", bbox_inches="tight", dpi=72)
        plt.close()
        self.png = buffer.getvalue()

    def _repr_html_(self) -> str:
        """Give the figure centered, for the web page.

        Returns
        -------
        html : `str`
            The figure.
        """
        image = base64.b64encode(self.png).decode()
        return f'<div align="center"><img src="data:image/png;base64,{image}"></div>'

    def _repr_png_(self) -> bytes:
        """Give the figure as a picture, for a PDF.

        Returns
        -------
        png : `bytes`
            The picture.
        """
        return self.png


def show_table(number: int, caption: str, header: list[str], rows: list[list[str]]) -> CenteredTable:
    """Make a numbered, centered table.

    Parameters
    ----------
    number : `int`
        The table's number.
    caption : `str`
        What it shows.
    header : `list` [`str`]
        The column names.
    rows : `list` [`list` [`str`]]
        The cells.

    Returns
    -------
    table : `CenteredTable`
        Shown when it is the last value of a cell.
    """
    return CenteredTable(number, caption, header, rows)


def show_centered() -> CenteredFigure:
    """Give the current figure centered, in place of ``plt.show()``.

    Returns
    -------
    figure : `CenteredFigure`
        Shown when it is the last value of a cell.
    """
    return CenteredFigure()
