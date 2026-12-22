"""Purpose: Link each kind of object to the textbook section that explains it.

Description: The library names what a target is in plain words, such as
"Planetary nebula" (`Target.kind`). This module holds the one table that says
which section of the free textbook *Astronomy 2e* (OpenStax) explains each
kind. The backend sends the link with the target, and the Image Viewer shows
it. The Glossary's Sky objects table must use the same links, and a test
checks that. A kind that the book does not explain has no link.
"""

from pydantic import BaseModel

BOOK_ADDRESS = "https://openstax.org/books/astronomy-2e/pages/"
"""Where the sections of the book are on the web."""

POSSIBLE_PREFIX = "Possible "
"""How the library starts the name of a kind that is not confirmed."""

KINDS_BY_SECTION = {
    ("17-3-the-spectra-of-stars-and-brown-dwarfs", "17.3 The Spectra of Stars (and Brown Dwarfs)"): (
        "Brown dwarf",
    ),
    ("18-1-a-stellar-census", "18.1 A Stellar Census"): ("Star", "Low-mass star"),
    ("18-2-measuring-stellar-masses", "18.2 Measuring Stellar Masses"): (
        "Double star",
        "Spectroscopic double star",
    ),
    ("18-3-diameters-of-stars", "18.3 Diameters of Stars"): ("Eclipsing double star",),
    ("18-4-the-h-r-diagram", "18.4 The H–R Diagram"): ("Main-sequence star", "Supergiant star"),
    ("19-3-variable-stars-one-key-to-cosmic-distances", "19.3 Variable Stars: One Key to Cosmic Distances"): (
        "Variable star",
        "Pulsating variable star",
        "Cepheid star",
        "RR Lyrae star",
    ),
    ("20-1-the-interstellar-medium", "20.1 The Interstellar Medium"): ("Interstellar cloud",),
    ("20-2-interstellar-gas", "20.2 Interstellar Gas"): (
        "Nebula",
        "Emission nebula",
        "Hydrogen cloud",
        "Interstellar bubble",
        "Interstellar shell",
    ),
    ("20-3-cosmic-dust", "20.3 Cosmic Dust"): ("Reflection nebula", "Dark nebula"),
    ("21-1-star-formation", "21.1 Star Formation"): (
        "Star-forming region",
        "Molecular cloud",
        "Dense cloud core",
        "Herbig-Haro object",
        "Young star",
        "T Tauri star",
    ),
    (
        "22-1-evolution-from-the-main-sequence-to-red-giants",
        "22.1 Evolution from the Main Sequence to Red Giants",
    ): (
        "Red giant star",
        "Red supergiant star",
    ),
    ("22-2-star-clusters", "22.2 Star Clusters"): (
        "Star cluster",
        "Star cluster with nebula",
        "Open cluster",
        "Globular cluster",
        "Association of stars",
        "Star in a cluster",
    ),
    ("22-4-further-evolution-of-stars", "22.4 Further Evolution of Stars"): ("Planetary nebula",),
    ("22-5-the-evolution-of-more-massive-stars", "22.5 The Evolution of More Massive Stars"): (
        "Massive star",
    ),
    ("23-1-the-death-of-low-mass-stars", "23.1 The Death of Low-Mass Stars"): ("White dwarf",),
    ("23-3-supernova-observations", "23.3 Supernova Observations"): ("Supernova remnant",),
    ("23-4-pulsars-and-the-discovery-of-neutron-stars", "23.4 Pulsars and the Discovery of Neutron Stars"): (
        "Neutron star",
        "Pulsar",
    ),
    ("23-5-the-evolution-of-binary-star-systems", "23.5 The Evolution of Binary Star Systems"): (
        "Nova",
        "Cataclysmic variable star",
        "X-ray double star",
    ),
    ("24-5-black-holes", "24.5 Black Holes"): ("Black hole",),
    ("26-2-types-of-galaxies", "26.2 Types of Galaxies"): (
        "Galaxy",
        "Galaxy in a cluster",
        "Galaxy in a group",
        "Galaxy in a pair",
        "Brightest galaxy of a cluster",
        "Part of a galaxy",
    ),
    ("27-1-quasars", "27.1 Quasars"): ("Quasar",),
    ("28-2-galaxy-mergers-and-active-galactic-nuclei", "28.2 Galaxy Mergers and Active Galactic Nuclei"): (
        "Interacting galaxies",
        "Pair of galaxies",
        "Starburst galaxy",
        "Active galaxy",
        "Seyfert galaxy",
        "Radio galaxy",
        "Blazar",
    ),
    ("28-3-the-distribution-of-galaxies-in-space", "28.3 The Distribution of Galaxies in Space"): (
        "Group of galaxies",
        "Compact group of galaxies",
        "Cluster of galaxies",
        "Supercluster of galaxies",
    ),
}
"""The kinds each section explains, by the section's web name and its title."""

_SECTION_BY_KIND = {kind: section for section, kinds in KINDS_BY_SECTION.items() for kind in kinds}


class KindLink(BaseModel):
    """The textbook section that explains a kind of object."""

    title: str
    url: str


def link_for_kind(kind: str | None) -> KindLink | None:
    """Find the section that explains a kind of object.

    Parameters
    ----------
    kind : `str` or `None`
        The plain name, such as ``"Planetary nebula"``. A possible one, such
        as ``"Possible planetary nebula"``, gets the link of the confirmed
        kind.

    Returns
    -------
    link : `KindLink` or `None`
        The section, or `None` when the book does not explain the kind.
    """
    name = kind or ""
    if name.startswith(POSSIBLE_PREFIX):
        name = name.removeprefix(POSSIBLE_PREFIX)
        name = name[:1].upper() + name[1:]
    section = _SECTION_BY_KIND.get(name)
    return None if section is None else KindLink(title=section[1], url=BOOK_ADDRESS + section[0])
