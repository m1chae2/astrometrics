"""Names and sizes the pictures that go with a finished stack.

Stacking saves a stretched JPEG and a stretched FITS next to each stack (see
`stacking/post_processing/stack_preview.py`), and the image viewer looks for
those files. Both
sides take the name and the JPEG quality from here, so they cannot drift
apart. The module holds no other code, so the viewer and the `Target` model
can import it without loading the Siril driver. It sits in `utilities` so
the model does not import a pipeline; `pipelines/shared/stack_preview_path.py`
re-exports it.
"""

import os

PREVIEW_SUFFIX = "_preview"
"""Added to the stack's file name, before the extension, for its preview."""

PROCESSED_FITS_SUFFIX = "_processed"
"""Added to the stack's file name, before the extension, for its FITS."""

PREVIEW_SETTINGS_SUFFIX = "_preview_settings.json"
"""Added to the stack's file name, in place of ``.fits``, for the small record
of what made its preview."""

BACKGROUND_SKY_MAP_SUFFIX = "_background_sky_map.fits"
"""Added to the stack's file name, in place of ``.fits``, for the small FITS
that holds the 64 by 64 sky map measured while the preview was made."""

COLOR_PREVIEW_SUFFIX = "_color_preview"
"""Added to the stack's file name, before the extension, for the color picture
made from a monochrome stack and a color stack of the same target (see
`stacking/post_processing/color_from_other_stack.py`)."""

COLOR_PREVIEW_FITS_SUFFIX = "_color_preview.fits"
"""Added to the stack's file name, in place of ``.fits``, for the color
picture as a FITS file (three planes, values 0 to 1), so the viewer can zoom
into it and measure stars on it."""

COLOR_PREVIEW_RECORD_SUFFIX = "_color_preview.json"
"""Added to the stack's file name, in place of ``.fits``, for the small record
of how the color picture was made."""

# JPEG quality, in percent, for the saved picture. Tested once, on the M 13
# luminosity stack (3008 x 3008 pixels): 90 gave a 3.3 MB file with the faint
# stars, the cluster core and a small background galaxy all visible. Not tuned
# on other stacks.
PREVIEW_JPEG_QUALITY = 90


def preview_path_for(stacked_path: str) -> str:
    """Name the preview picture of a stack.

    Parameters
    ----------
    stacked_path : `str`
        Path of the stacked FITS file.

    Returns
    -------
    preview_path : `str`
        The same folder and file name, with `PREVIEW_SUFFIX` added and a
        ``.jpg`` extension.
    """
    stem, _ = os.path.splitext(stacked_path)
    return f"{stem}{PREVIEW_SUFFIX}.jpg"


def is_preview_path(path: str) -> bool:
    """Tell whether a picture path names an automatic stack preview.

    Parameters
    ----------
    path : `str`
        Path of a picture file.

    Returns
    -------
    is_preview : `bool`
        `True` if the name ends with `PREVIEW_SUFFIX` and ``.jpg``, as
        `preview_path_for` makes it. A picture a person attached to a target
        by hand does not match.
    """
    stem, extension = os.path.splitext(path)
    return extension.lower() == ".jpg" and stem.endswith(PREVIEW_SUFFIX)


def processed_fits_path_for(stacked_path: str) -> str:
    """Name the stretched FITS picture of a stack.

    The file holds the same picture as the preview JPEG as 32-bit numbers
    between 0 and 1, so the viewer can zoom into it without the JPEG's
    8-bit banding.

    Parameters
    ----------
    stacked_path : `str`
        Path of the stacked FITS file.

    Returns
    -------
    processed_path : `str`
        The same folder and file name, with `PROCESSED_FITS_SUFFIX` added
        and a ``.fits`` extension.
    """
    stem, _ = os.path.splitext(stacked_path)
    return f"{stem}{PROCESSED_FITS_SUFFIX}.fits"


def is_processed_fits_path(path: str) -> bool:
    """Tell whether a path names an automatic stretched FITS picture.

    Parameters
    ----------
    path : `str`
        Path of a file.

    Returns
    -------
    is_processed : `bool`
        `True` if the name ends with `PROCESSED_FITS_SUFFIX` and a FITS
        extension, as `processed_fits_path_for` makes it.
    """
    stem, extension = os.path.splitext(path)
    return extension.lower() in (".fits", ".fit") and stem.endswith(PROCESSED_FITS_SUFFIX)


def preview_settings_path_for(stacked_path: str) -> str:
    """Name the record of what made a stack's preview picture.

    Parameters
    ----------
    stacked_path : `str`
        Path of the stacked FITS file.

    Returns
    -------
    settings_path : `str`
        The same folder and file name, with `PREVIEW_SETTINGS_SUFFIX` in place
        of the extension.
    """
    stem, _ = os.path.splitext(stacked_path)
    return f"{stem}{PREVIEW_SETTINGS_SUFFIX}"


def background_sky_map_path_for(stacked_path: str) -> str:
    """Name the small FITS that holds a stack's binned sky map.

    Parameters
    ----------
    stacked_path : `str`
        Path of the stacked FITS file.

    Returns
    -------
    sky_map_path : `str`
        The same folder and file name, with `BACKGROUND_SKY_MAP_SUFFIX` in
        place of the extension.
    """
    stem, _ = os.path.splitext(stacked_path)
    return f"{stem}{BACKGROUND_SKY_MAP_SUFFIX}"


def color_preview_path_for(stacked_path: str) -> str:
    """Name the color picture of a monochrome stack.

    The picture takes its brightness from the monochrome stack and its color
    from a color stack of the same target. It sits beside the monochrome
    preview and does not replace it.

    Parameters
    ----------
    stacked_path : `str`
        Path of the monochrome stacked FITS file.

    Returns
    -------
    color_preview_path : `str`
        The same folder and file name, with `COLOR_PREVIEW_SUFFIX` added and
        a ``.jpg`` extension.
    """
    stem, _ = os.path.splitext(stacked_path)
    return f"{stem}{COLOR_PREVIEW_SUFFIX}.jpg"


def color_preview_fits_path_for(stacked_path: str) -> str:
    """Name the color picture of a monochrome stack as a FITS file.

    The file holds the same picture as the color JPEG, as three 32-bit
    planes (red, green, blue) between 0 and 1, on the monochrome picture's
    pixel grid.

    Parameters
    ----------
    stacked_path : `str`
        Path of the monochrome stacked FITS file.

    Returns
    -------
    color_fits_path : `str`
        The same folder and file name, with `COLOR_PREVIEW_FITS_SUFFIX` in
        place of the extension.
    """
    stem, _ = os.path.splitext(stacked_path)
    return f"{stem}{COLOR_PREVIEW_FITS_SUFFIX}"


def color_preview_record_path_for(stacked_path: str) -> str:
    """Name the record of how a monochrome stack's color picture was made.

    Parameters
    ----------
    stacked_path : `str`
        Path of the monochrome stacked FITS file.

    Returns
    -------
    record_path : `str`
        The same folder and file name, with `COLOR_PREVIEW_RECORD_SUFFIX` in
        place of the extension.
    """
    stem, _ = os.path.splitext(stacked_path)
    return f"{stem}{COLOR_PREVIEW_RECORD_SUFFIX}"
