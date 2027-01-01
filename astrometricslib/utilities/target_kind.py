"""Purpose: Name what a target is in plain words, such as "Planetary nebula".

Description: The name comes from the main type code SIMBAD gives the object,
through `KIND_NAMES`. `target_object_category` sorts the same codes into five
broad kinds; this module names each one more exactly.

SIMBAD's main type is a star cluster or a star for some objects that most
people know as a nebula, such as NGC 7000 (the North America Nebula), M 16 and
NGC 6888 (the Crescent Nebula, where SIMBAD names the star that lights it).
When the offline OpenNGC catalog calls such an object a nebula, its name is
used. An object that OpenNGC lists as a cluster with its nebula is named so,
and so is a cluster with an OpenNGC nebula inside it, such as M 45. A target
with no SIMBAD type yet is named by OpenNGC too.
Only the name changes: the category, which chooses how a picture is stretched,
stays with SIMBAD.
"""

from typing import Any

from astropy import units as u

from astrometricslib.utilities.target_object_category import (
    NEBULA_CODES,
    catalog_object_type,
    target_object_category,
)

__all__ = ["CLUSTER_WITH_NEBULA_TYPE", "KIND_NAMES", "target_kind", "target_kind_code"]

CLUSTER_WITH_NEBULA_TYPE = "Cl+N"
"""How OpenNGC marks a star cluster with its nebula."""

NEBULA_IN_CLUSTER_TYPES = frozenset({"HII", "Neb", "EmN", "RfN", CLUSTER_WITH_NEBULA_TYPE})
"""The OpenNGC types that make the cluster around them one with a nebula.
Planetary nebulae and supernova remnants are left out: one can lie in front of
or behind a cluster by chance."""

KIND_NAMES = {
    # Galaxies.
    "G": "Galaxy",
    "GiC": "Galaxy in a cluster",
    "GiG": "Galaxy in a group",
    "GiP": "Galaxy in a pair",
    "BiC": "Brightest galaxy of a cluster",
    "IG": "Interacting galaxies",
    "PaG": "Pair of galaxies",
    "SBG": "Starburst galaxy",
    "H2G": "Starburst galaxy",
    "LSB": "Faint, spread-out galaxy",
    "EmG": "Emission-line galaxy",
    "bCG": "Blue compact galaxy",
    "rG": "Radio galaxy",
    "SmG": "Dusty, distant galaxy",
    "PoG": "Part of a galaxy",
    "AGN": "Active galaxy",
    "Sy": "Seyfert galaxy",
    "Sy1": "Seyfert galaxy",
    "Sy2": "Seyfert galaxy",
    "SyG": "Seyfert galaxy",
    "LIN": "Active galaxy",
    "mAGN": "Active galaxy",
    "QSO": "Quasar",
    "Bla": "Blazar",
    "BLL": "Blazar",
    "Bz": "Blazar",
    "GrG": "Group of galaxies",
    "CGG": "Compact group of galaxies",
    "ClG": "Cluster of galaxies",
    "SCG": "Supercluster of galaxies",
    "SCl": "Supercluster of galaxies",
    # Nebulae. SIMBAD's "HII" is a cloud of hydrogen that hot stars make glow.
    "PN": "Planetary nebula",
    "HII": "Emission nebula",
    "EmO": "Emission nebula",
    "RNe": "Reflection nebula",
    "GNe": "Nebula",
    "BNe": "Nebula",
    "DNe": "Dark nebula",
    "SNR": "Supernova remnant",
    "ISM": "Interstellar cloud",
    "Cld": "Interstellar cloud",
    "HI": "Hydrogen cloud",
    "MoC": "Molecular cloud",
    "SFR": "Star-forming region",
    "HH": "Herbig-Haro object",
    "glb": "Dark globule",
    "CGb": "Cometary globule",
    "cor": "Dense cloud core",
    "bub": "Interstellar bubble",
    "sh": "Interstellar shell",
    "Cir": "Shell around a star",
    # Star clusters.
    "OpC": "Open cluster",
    "GlC": "Globular cluster",
    "Cl*": "Star cluster",
    "As*": "Association of stars",
    CLUSTER_WITH_NEBULA_TYPE: "Star cluster with nebula",
    # Stars.
    "*": "Star",
    "**": "Double star",
    "*iC": "Star in a cluster",
    "*iN": "Star in a nebula",
    "*in": "Star",
    "*iA": "Star in an association",
    "PM*": "Star",
    "HV*": "High-velocity star",
    "sg*": "Supergiant star",
    "s*r": "Red supergiant star",
    "s*y": "Yellow supergiant star",
    "s*b": "Blue supergiant star",
    "RG*": "Red giant star",
    "AB*": "Asymptotic giant branch star",
    "HB*": "Horizontal branch star",
    "C*": "Carbon star",
    "S*": "S-type star",
    "Em*": "Emission-line star",
    "Be*": "Be star",
    "BS*": "Blue straggler star",
    "Pec*": "Peculiar star",
    "HS*": "Hot subdwarf star",
    "WR*": "Wolf-Rayet star",
    "WD*": "White dwarf",
    "N*": "Neutron star",
    "NS": "Neutron star",
    "Psr": "Pulsar",
    "BH": "Black hole",
    "BD*": "Brown dwarf",
    "LM*": "Low-mass star",
    "MS*": "Main-sequence star",
    "Ma*": "Massive star",
    "CH*": "CH star",
    "OH*": "OH/IR star",
    "pA*": "Post-giant star",
    "Y*O": "Young star",
    "pr*": "Young star",
    "TT*": "T Tauri star",
    "Ae*": "Herbig Ae/Be star",
    "Or*": "Orion variable star",
    "FU*": "FU Orionis star",
    "V*": "Variable star",
    "Irr*": "Irregular variable star",
    "Pu*": "Pulsating variable star",
    "RR*": "RR Lyrae star",
    "Ce*": "Cepheid star",
    "cC*": "Cepheid star",
    "WV*": "Type II Cepheid star",
    "dS*": "Delta Scuti star",
    "SX*": "SX Phoenicis star",
    "bC*": "Beta Cephei star",
    "gD*": "Gamma Doradus star",
    "RV*": "RV Tauri star",
    "LP*": "Long-period variable star",
    "Mi*": "Mira variable star",
    "SR*": "Semiregular variable star",
    "Ro*": "Rotating variable star",
    "a2*": "Alpha2 Canum Venaticorum star",
    "RS*": "RS Canum Venaticorum star",
    "BY*": "BY Draconis star",
    "El*": "Ellipsoidal variable star",
    "RC*": "R Coronae Borealis star",
    "Er*": "Eruptive variable star",
    "Ev*": "Evolved star",
    "Fl*": "Flare star",
    "EB*": "Eclipsing double star",
    "Al*": "Eclipsing double star",
    "bL*": "Eclipsing double star",
    "SB*": "Spectroscopic double star",
    "Sy*": "Symbiotic star",
    "CV*": "Cataclysmic variable star",
    "DQ*": "Cataclysmic variable star",
    "AM*": "Cataclysmic variable star",
    "NL*": "Cataclysmic variable star",
    "DN*": "Dwarf nova",
    "No*": "Nova",
    "XB*": "X-ray double star",
    "LXB": "X-ray double star",
    "HXB": "X-ray double star",
}
"""The plain name of each SIMBAD main type code."""

_STAR_CLUSTER_CANDIDATE_CODE = "C?*"
"""SIMBAD's code of a candidate star cluster, the one with the question mark
inside."""


def _kind_name(code: str) -> str | None:
    """Name one type code.

    Parameters
    ----------
    code : `str`
        The code. A question mark at the end marks a candidate.

    Returns
    -------
    name : `str` or `None`
        The plain name, or `None` for a code that is not in `KIND_NAMES`.
    """
    if code == _STAR_CLUSTER_CANDIDATE_CODE:
        return "Possible star cluster"
    if code in KIND_NAMES:
        return KIND_NAMES[code]
    if not code.endswith("?"):
        return None
    stem = code[:-1]
    # "LP?" is a candidate for the star code "LP*"; the short forms such as
    # "Gl?" and "Op?" stand for "GlC" and "OpC", "Q?" for "QSO".
    for full in (stem, f"{stem}*", f"{stem}C", f"{stem}G", f"{stem}SO", f"{stem}N"):
        if full in KIND_NAMES:
            name = KIND_NAMES[full]
            return f"Possible {name[0].lower() if name[1].islower() else name[0]}{name[1:]}"
    return None


def _holds_nebula(target: Any, openngc: Any) -> bool:
    """Say whether a nebula lies inside a cluster.

    Parameters
    ----------
    target : `Target`
        The cluster. Without a position or a size the answer is `False`.
    openngc : `OpenNgcCatalog`
        The offline catalog.

    Returns
    -------
    holds : `bool`
        `True` when a nebula's center is within half the cluster's size.
    """
    size = target.catalog.major_axis if target.catalog is not None else None
    if target.sky is None or size is None:
        return False
    near = openngc.cone(target.sky.ra.deg, target.sky.dec.deg, float(size.to_value(u.deg)) / 2)
    return any(found.catalog_type in NEBULA_IN_CLUSTER_TYPES for found in near)


def target_kind_code(target: Any) -> str | None:
    """Find the type code that best says what a target is.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    code : `str` or `None`
        SIMBAD's main type code, OpenNGC's where it knows better (see the
        module's description), `CLUSTER_WITH_NEBULA_TYPE`, or `None` when
        neither gave a type. Without the OpenNGC file, SIMBAD's type is used.
    """
    code = catalog_object_type(target)
    if code is None or target_object_category(code) in ("cluster", "star"):
        from astrometricslib._internal.drivers.local_catalogs.openngc_objects import get_openngc_catalog

        openngc = get_openngc_catalog()
        listed = openngc.find(target.id) if openngc is not None else None
        if listed is not None and listed.catalog_type == CLUSTER_WITH_NEBULA_TYPE:
            code = CLUSTER_WITH_NEBULA_TYPE
        elif listed is not None and listed.object_type in NEBULA_CODES:
            code = listed.object_type
        elif listed is not None and code is None:
            code = listed.object_type
        if (
            openngc is not None
            and target_object_category(code) == "cluster"
            and _holds_nebula(target, openngc)
        ):
            code = CLUSTER_WITH_NEBULA_TYPE
    return code


def target_kind(target: Any) -> str | None:
    """Name what a target is in plain words.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    kind : `str` or `None`
        The name, or `None` when `target_kind_code` has no type for it, or
        the type is not in `KIND_NAMES`.
    """
    code = target_kind_code(target)
    return None if code is None else _kind_name(code)
