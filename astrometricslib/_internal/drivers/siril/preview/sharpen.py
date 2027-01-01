"""Purpose: Siril's star shape and Richardson-Lucy sharpening of a preview.

Description: The stack preview sharpens the bright parts of a nebula or a
galaxy (the stacking pipeline's ``preview_sharpen``). Siril does the two
steps of it that this module writes:

* `build_star_shape_script`: find the stars of a linear picture
  (``findstar``) and save their common shape, the point spread function
  (``makepsf stars``), in `STAR_SHAPE_NAME`.
* `build_deconvolution_script`: Richardson-Lucy deconvolution (``rl``) with
  that shape, once for each number of steps asked for.

``rl`` is run in its multiplicative form (``-mul``). Its default gradient
steps changed nothing on the M 1 stack (2026-12-31).

The scripts are run with `core.script_run.run_siril_script`, and what the
first one prints is read with `core.output_parsing.parse_star_shape`.
"""

# The Siril version that has the ``makepsf`` and ``rl`` commands.
MINIMUM_SIRIL_VERSION = "1.2.0"

# The file the star shape is saved in, in the folder Siril runs in.
STAR_SHAPE_NAME = "psf.fits"


def build_star_shape_script(source_file_name: str) -> list[str]:
    """Write the Siril commands that save a picture's star shape.

    Parameters
    ----------
    source_file_name : `str`
        File name of the linear single-channel picture, with its stars,
        relative to the folder Siril is started in.

    Returns
    -------
    commands : `list` [`str`]
        The script, one command per entry. ``-sym`` makes the shape round.
    """
    return [
        f"requires {MINIMUM_SIRIL_VERSION}",
        f'load "{source_file_name}"',
        "findstar",
        f"makepsf stars -sym -savepsf={STAR_SHAPE_NAME}",
        "close",
    ]


def build_deconvolution_script(source_file_name: str, outputs: list[tuple[int, str]]) -> list[str]:
    """Write the Siril commands that sharpen a picture with its star shape.

    Parameters
    ----------
    source_file_name : `str`
        File name of the linear picture, relative to the folder Siril is
        started in. `STAR_SHAPE_NAME` must be in that folder.
    outputs : `list` [`tuple` [`int`, `str`]]
        For each result: the number of Richardson-Lucy steps, and the file
        name to save it under, without the ``.fits`` extension (Siril adds
        it). Each result starts again from the source picture.

    Returns
    -------
    commands : `list` [`str`]
        The script, one command per entry.
    """
    commands = [f"requires {MINIMUM_SIRIL_VERSION}"]
    for steps, output_stem in outputs:
        commands += [
            f'load "{source_file_name}"',
            f"rl -loadpsf={STAR_SHAPE_NAME} -iters={steps} -mul",
            f'save "{output_stem}"',
        ]
    commands.append("close")
    return commands
