"""Functions to read image settings and figure out what kind of picture it is.

This file only contains the logic for reading the header data.
The actual file reading happens elsewhere.
"""

import re

from astrometricslib.foundation.enums import FilterType


def get_filter_type(header: dict) -> FilterType:
    """Read the image data to figure out which filter was used.

    Looks at the text in the 'FILTER' section of the image data and tries
    to match it to a known filter type (like Red, Green, Blue, or H-Alpha).

    Parameters
    ----------
    header : `dict`
        The image metadata.

    Returns
    -------
    filter_type : `FilterType`
        The matching filter, or `FilterType.NONE` if it doesn't match anything.
    """
    filter_str = str(header.get("FILTER", "")).upper()

    mapping = {
        "SPECTROSCOPY": FilterType.SPEC,
        "SPEC": FilterType.SPEC,
        "H-ALPHA": FilterType.Ha,
        "HA": FilterType.Ha,
        "OIII": FilterType.OIII,
        "SII": FilterType.SII,
        "LUMINANCE": FilterType.L,
        "RED": FilterType.R,
        "GREEN": FilterType.G,
        "BLUE": FilterType.B,
        "L": FilterType.L,
        "R": FilterType.R,
        "G": FilterType.G,
        "B": FilterType.B,
        "NONE": FilterType.NONE,
    }

    # The whole name first, so that "H_Alpha" is not taken for "L". A color has
    # two spellings in `FilterType`; the short one wins, as on a frame record.
    exact = {member.value.upper(): member for member in FilterType}
    exact.update(mapping)
    exact.update({
        "H_ALPHA": FilterType.Ha,
        "HALPHA": FilterType.Ha,
        "LUM": FilterType.L,
        # Clear glass or an empty slot is no filter. Luminance is a filter of
        # its own, which blocks infrared and ultraviolet light.
        "CLEAR": FilterType.NONE,
    })
    if filter_str.strip() in exact:
        return exact[filter_str.strip()]

    # Sort by length descending to match most specific terms first
    sorted_keys = sorted(mapping.keys(), key=len, reverse=True)
    for key in sorted_keys:
        # A one-letter name counts only as a word of its own: "LPR" is no "L".
        found = re.search(rf"(?<![A-Z]){key}(?![A-Z])", filter_str) if len(key) == 1 else key in filter_str
        if found:
            return mapping[key]

    return FilterType.NONE
