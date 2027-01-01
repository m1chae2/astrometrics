"""Purpose: Group catalog spectral types into the classes the app shows.

Description: The spectral classes of the Astronomy Manager's class browser,
and the letter a catalog type belongs to.
"""

SPECTRAL_CLASS_LABELS: dict[str, str] = {
    "O": "Blue supergiants",
    "B": "Blue giants",
    "A": "White stars",
    "F": "Yellow-white stars",
    "G": "Yellow dwarfs",
    "K": "Orange dwarfs",
    "M": "Red dwarfs",
    "C": "Carbon stars",
    "W": "Wolf-Rayet stars",
}
"""The spectral classes the class browser shows, and short descriptions."""

SPECTRAL_CLASS_ALIASES: dict[str, str] = {"R": "C", "N": "C"}
"""R and N are older names for carbon stars, which are now class C."""


def spectral_class_letter(spectral_type: str) -> str:
    """Reduce a catalog spectral type to its class letter.

    Parameters
    ----------
    spectral_type : `str`
        A type such as ``"G2V"``.

    Returns
    -------
    letter : `str`
        The class letter ("R" and "N" become "C"), or an empty string when
        the type is empty, "Unknown", or not a class the browser shows.
    """
    trimmed = (spectral_type or "").strip()
    if not trimmed or trimmed.lower() == "unknown":
        return ""
    letter = trimmed[0].upper()
    if not letter.isalpha():
        return ""
    letter = SPECTRAL_CLASS_ALIASES.get(letter, letter)
    return letter if letter in SPECTRAL_CLASS_LABELS else ""
