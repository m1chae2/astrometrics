"""Purpose: Read the Bright Star Catalogue from the local disk for star names.

Description: The file is VizieR catalog V/50 (Hoffleit and Warren, "Bright
Star Catalogue, 5th Revised Ed."), file ``catalog.gz``, kept at
``bsc/catalog.gz`` in the catalogs folder. It has one 197-byte row for each of
about 9,100 stars, compressed with gzip. Its layout is the ``ReadMe`` of that
catalog (bytes 1-4 Harvard Revised (HR) number, 5-14 name, 26-31 Henry Draper
(HD) number, 76-90 position for J2000, 103-107 V magnitude, 128-147 spectral
type, 149-160 proper motion in arcseconds per year).

The name field holds a Flamsteed number (bytes 5-7), a Bayer Greek letter
(bytes 8-10), a digit that tells apart Bayer letters that share a letter
(byte 11) and the constellation (bytes 12-14), for example `` 21Alp And``.
This module turns it into names written the way SIMBAD writes them, such as
``* alf And`` and ``* 21 And``, so the library's one ranking of star names
(`catalog_star_identity.familiarity_key`) applies to them unchanged.

The catalog is small, so it is read in full on first use (a fraction of a
second) and searched in memory. A reader never uses the network;
`get_bright_star_catalog` returns `None` when the file is not on the disk.

This catalog gives names and comparison values only. It never gives a star's
own type.
"""

import gzip
import logging
import re
import threading
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from astrometricslib._internal.drivers.local_catalogs.hipparcos_stars import (
    propagate_position,
    separation_arcsec,
)
from astrometricslib._internal.drivers.local_catalogs.sky_index import SkyIndex
from astrometricslib.foundation.paths import catalog_cache_directory

logger = logging.getLogger(__name__)

BRIGHT_STAR_RELATIVE_PATH = "bsc/catalog.gz"
"""Where the file sits inside the catalogs folder."""

BRIGHT_STAR_EPOCH = 2000.0
"""The epoch of the catalog's positions, as a Julian year."""

# The Bayer Greek letters as the catalog writes them (title case, three
# characters at most) and as SIMBAD writes them. SIMBAD spells theta ``tet``
# and xi ``ksi``.
_GREEK_LETTERS = {
    "Alp": "alf",
    "Bet": "bet",
    "Gam": "gam",
    "Del": "del",
    "Eps": "eps",
    "Zet": "zet",
    "Eta": "eta",
    "The": "tet",
    "Iot": "iot",
    "Kap": "kap",
    "Lam": "lam",
    "Mu": "mu",
    "Nu": "nu",
    "Xi": "ksi",
    "Omi": "omi",
    "Pi": "pi",
    "Rho": "rho",
    "Sig": "sig",
    "Tau": "tau",
    "Ups": "ups",
    "Phi": "phi",
    "Chi": "chi",
    "Psi": "psi",
    "Ome": "ome",
}

# The same letters as people write them out.
_LETTER_NAMES = {
    "alpha": "alf", "beta": "bet", "gamma": "gam", "delta": "del", "epsilon": "eps", "zeta": "zet",
    "eta": "eta", "theta": "tet", "iota": "iot", "kappa": "kap", "lambda": "lam", "mu": "mu", "nu": "nu",
    "xi": "ksi", "omicron": "omi", "pi": "pi", "rho": "rho", "sigma": "sig", "tau": "tau", "upsilon": "ups",
    "phi": "phi", "chi": "chi", "psi": "psi", "omega": "ome",
}  # fmt: skip

# The constellations as they stand in a star's name ("Zeta Tauri"), with the
# abbreviation each has.
_CONSTELLATIONS = {
    "andromedae": "and",
    "antliae": "ant",
    "apodis": "aps",
    "aquilae": "aql",
    "aquarii": "aqr",
    "arae": "ara",
    "arietis": "ari",
    "aurigae": "aur",
    "bootis": "boo",
    "canis majoris": "cma",
    "canis minoris": "cmi",
    "canum venaticorum": "cvn",
    "caeli": "cae",
    "camelopardalis": "cam",
    "capricorni": "cap",
    "carinae": "car",
    "cassiopeiae": "cas",
    "centauri": "cen",
    "cephei": "cep",
    "ceti": "cet",
    "chamaeleontis": "cha",
    "circini": "cir",
    "cancri": "cnc",
    "columbae": "col",
    "comae berenices": "com",
    "coronae australis": "cra",
    "coronae borealis": "crb",
    "crateris": "crt",
    "crucis": "cru",
    "corvi": "crv",
    "cygni": "cyg",
    "delphini": "del",
    "doradus": "dor",
    "draconis": "dra",
    "equulei": "equ",
    "eridani": "eri",
    "fornacis": "for",
    "geminorum": "gem",
    "gruis": "gru",
    "herculis": "her",
    "horologii": "hor",
    "hydrae": "hya",
    "hydri": "hyi",
    "indi": "ind",
    "leonis minoris": "lmi",
    "lacertae": "lac",
    "leonis": "leo",
    "leporis": "lep",
    "librae": "lib",
    "lupi": "lup",
    "lyncis": "lyn",
    "lyrae": "lyr",
    "mensae": "men",
    "microscopii": "mic",
    "monocerotis": "mon",
    "muscae": "mus",
    "normae": "nor",
    "octantis": "oct",
    "ophiuchi": "oph",
    "orionis": "ori",
    "pavonis": "pav",
    "pegasi": "peg",
    "persei": "per",
    "phoenicis": "phe",
    "pictoris": "pic",
    "piscis austrini": "psa",
    "piscium": "psc",
    "puppis": "pup",
    "pyxidis": "pyx",
    "reticuli": "ret",
    "sculptoris": "scl",
    "scorpii": "sco",
    "scuti": "sct",
    "serpentis": "ser",
    "sextantis": "sex",
    "sagittae": "sge",
    "sagittarii": "sgr",
    "tauri": "tau",
    "telescopii": "tel",
    "trianguli australis": "tra",
    "trianguli": "tri",
    "tucanae": "tuc",
    "ursae majoris": "uma",
    "ursae minoris": "umi",
    "velorum": "vel",
    "virginis": "vir",
    "volantis": "vol",
    "vulpeculae": "vul",
}


def _search_key(name: str) -> str:
    """Write a star's name so that spelling differences do not matter.

    Parameters
    ----------
    name : `str`
        A name such as ``Zeta Tauri``, ``zet Tau``, ``* pi.02 Ori``,
        ``21 And``, ``HD 37202`` or ``HR 1910``.

    Returns
    -------
    key : `str`
        For the first two ``zettau``, for the third ``pi2ori``.
    """
    text = " ".join(name.replace("_", " ").replace("*", " ").replace(".", " ").lower().split())
    for full, short in _CONSTELLATIONS.items():
        if text.endswith(" " + full):
            text = f"{text[: -len(full)]}{short}"
            break
    match = re.fullmatch(r"([a-z]+) ?0*(\d*) ([a-z]{3})", text)
    if match is not None:
        letter = match[1]
        short_letters = {catalog.lower(): simbad for catalog, simbad in _GREEK_LETTERS.items()}
        letter = _LETTER_NAMES.get(letter, short_letters.get(letter, letter))
        text = f"{letter}{match[2]}{match[3]}"
    return text.replace(" ", "")


@dataclass(frozen=True)
class BrightStar:
    """One Bright Star Catalogue star, with its position moved to an epoch.

    Attributes
    ----------
    hr : `int`
        The Harvard Revised (Bright Star) number.
    names : `tuple` [`str`]
        The star's Bayer and Flamsteed names in SIMBAD's style (``* alf And``,
        ``* 21 And``), Bayer first; empty when the star has neither.
    hd : `int` or `None`
        The Henry Draper number.
    ra_deg, dec_deg : `float`
        The position at `epoch`, in degrees.
    epoch : `float`
        The epoch of the position, as a Julian year.
    pm_ra_mas_per_year, pm_dec_mas_per_year : `float`
        The proper motion in milliarcseconds per year (right ascension
        includes the cosine of the declination); 0 when the catalog has none.
    magnitude : `float` or `None`
        The visual magnitude.
    spectral_type : `str`
        The spectral type, empty when none.
    separation_arcsec : `float`
        Distance from the search center, in arcseconds (0 outside a search).
    """

    hr: int
    names: tuple[str, ...]
    hd: int | None
    ra_deg: float
    dec_deg: float
    epoch: float
    pm_ra_mas_per_year: float
    pm_dec_mas_per_year: float
    magnitude: float | None
    spectral_type: str
    separation_arcsec: float = 0.0


def _float_or_none(text: str) -> float | None:
    """Convert a field to a number, or give `None` when it is blank.

    Parameters
    ----------
    text : `str`
        The field text.

    Returns
    -------
    number : `float` or `None`
        The number.
    """
    try:
        return float(text)
    except ValueError:
        return None


def _int_or_none(text: str) -> int | None:
    """Convert a field to a whole number, or give `None` when it is blank.

    Parameters
    ----------
    text : `str`
        The field text.

    Returns
    -------
    number : `int` or `None`
        The number.
    """
    try:
        return int(text)
    except ValueError:
        return None


def simbad_names(field: str) -> tuple[str, ...]:
    """Turn the catalog's name field into SIMBAD-style names.

    Parameters
    ----------
    field : `str`
        The 10 characters of bytes 5-14, such as `` 21Alp And`` or
        ``  3    Lyr``.

    Returns
    -------
    names : `tuple` [`str`]
        ``* alf And`` for the Bayer name (with the digit as two digits when
        the letter is shared, ``* alf01 Cap``), then ``* 21 And`` for the
        Flamsteed name. A part the field lacks, or a Bayer abbreviation that
        is not a Greek letter, is left out.
    """
    text = field.ljust(10)
    flamsteed = text[0:3].strip()
    bayer = text[3:6].strip().capitalize()
    component = text[6:7].strip()
    constellation = text[7:10].strip().capitalize()
    if not constellation:
        return ()
    names = []
    if bayer in _GREEK_LETTERS:
        digits = f"{int(component):02d}" if component.isdigit() else ""
        names.append(f"* {_GREEK_LETTERS[bayer]}{digits} {constellation}")
    if flamsteed.isdigit():
        names.append(f"* {int(flamsteed)} {constellation}")
    return tuple(names)


def _position(line: str) -> tuple[float, float] | None:
    """Read the J2000 position of one row.

    Parameters
    ----------
    line : `str`
        One row of the file.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        Right ascension and declination in degrees, or `None` when the fields
        are blank (a star removed from the catalog).
    """
    try:
        hours = int(line[75:77])
        minutes = int(line[77:79])
        seconds = float(line[79:83])
        degrees = int(line[84:86])
        arcminutes = int(line[86:88])
        arcseconds = int(line[88:90])
    except ValueError:
        return None
    ra = (hours + minutes / 60.0 + seconds / 3600.0) * 15.0
    dec = degrees + arcminutes / 60.0 + arcseconds / 3600.0
    return ra, -dec if line[83:84] == "-" else dec


def parse_bright_stars(text: str) -> list[BrightStar]:
    """Read the rows of the Bright Star Catalogue file.

    Parameters
    ----------
    text : `str`
        The whole file. Rows with no J2000 position are skipped.

    Returns
    -------
    stars : `list` [`BrightStar`]
        One record per star with a position, positions at J2000.
    """
    stars = []
    for line in text.splitlines():
        hr = _int_or_none(line[0:4])
        position = _position(line) if hr is not None else None
        if hr is None or position is None:
            continue
        pm_ra = _float_or_none(line[148:154])
        pm_dec = _float_or_none(line[154:160])
        stars.append(
            BrightStar(
                hr=hr,
                names=simbad_names(line[4:14]),
                hd=_int_or_none(line[25:31]),
                ra_deg=position[0],
                dec_deg=position[1],
                epoch=BRIGHT_STAR_EPOCH,
                pm_ra_mas_per_year=1000.0 * (pm_ra or 0.0),
                pm_dec_mas_per_year=1000.0 * (pm_dec or 0.0),
                magnitude=_float_or_none(line[102:107]),
                spectral_type=line[127:147].strip(),
            )
        )
    return stars


class BrightStarCatalog:
    """The Bright Star Catalogue, searched by position.

    Parameters
    ----------
    stars : `list` [`BrightStar`]
        The rows of the file, positions at J2000.
    """

    def __init__(self, stars: list[BrightStar]) -> None:
        """Index the positions."""
        self.stars = stars
        self.ra = np.array([star.ra_deg for star in stars], dtype=np.float64)
        self.dec = np.array([star.dec_deg for star in stars], dtype=np.float64)
        self.pm_ra = np.array([star.pm_ra_mas_per_year for star in stars], dtype=np.float64)
        self.pm_dec = np.array([star.pm_dec_mas_per_year for star in stars], dtype=np.float64)
        self.index = SkyIndex.build(self.ra, self.dec)
        total_motion = np.hypot(self.pm_ra, self.pm_dec) if len(stars) else np.zeros(1)
        self.max_proper_motion_arcsec_per_year = float(total_motion.max()) / 1000.0
        self._by_name: dict[str, BrightStar] = {}
        # The brighter one keeps a name that two stars share.
        for star in sorted(stars, key=lambda item: 99.0 if item.magnitude is None else item.magnitude):
            numbers = [f"HR {star.hr}"] + ([] if star.hd is None else [f"HD {star.hd}"])
            for name in (*star.names, *numbers):
                self._by_name.setdefault(_search_key(name), star)
                # "Pi Orionis" alone means the brightest of its numbered stars.
                bare = re.sub(r"^([a-z]+)\d+([a-z]{3})$", r"\1\2", _search_key(name))
                self._by_name.setdefault(bare, star)

    def find(self, name: str) -> BrightStar | None:
        """Find a star by its Bayer, Flamsteed, HR or HD name.

        Parameters
        ----------
        name : `str`
            The name, such as ``Zeta Tauri``, ``zet Tau`` or ``HD 37202``.
            Capital letters and spaces do not matter.

        Returns
        -------
        star : `BrightStar` or `None`
            The star, or `None` when the catalog does not have the name.
        """
        return self._by_name.get(_search_key(name))

    def cone(
        self, ra_deg: float, dec_deg: float, radius_arcsec: float, epoch: float = BRIGHT_STAR_EPOCH
    ) -> list[BrightStar]:
        """Find the stars within a radius of a position at an epoch.

        Parameters
        ----------
        ra_deg : `float`
            Right ascension of the center, in degrees.
        dec_deg : `float`
            Declination of the center, in degrees.
        radius_arcsec : `float`
            Search radius in arcseconds.
        epoch : `float`, optional
            The epoch of the center, as a Julian year. Every star is moved
            from J2000 to this epoch by its proper motion. Default: 2000.0.

        Returns
        -------
        stars : `list` [`BrightStar`]
            The stars, nearest first, with positions at `epoch`.
        """
        years = epoch - BRIGHT_STAR_EPOCH
        reach = radius_arcsec + self.max_proper_motion_arcsec_per_year * abs(years)
        rows, _ = self.index.cone(ra_deg, dec_deg, reach)
        if len(rows) == 0:
            return []
        moved_ra, moved_dec = propagate_position(
            self.ra[rows], self.dec[rows], self.pm_ra[rows], self.pm_dec[rows], years
        )
        distances = separation_arcsec(moved_ra, moved_dec, ra_deg, dec_deg)
        inside = np.flatnonzero(distances <= radius_arcsec)
        nearest_first = inside[np.argsort(distances[inside], kind="stable")]
        found = []
        for position in nearest_first:
            star = self.stars[int(rows[position])]
            found.append(
                replace(
                    star,
                    ra_deg=float(moved_ra[position]),
                    dec_deg=float(moved_dec[position]),
                    epoch=epoch,
                    separation_arcsec=float(distances[position]),
                )
            )
        return found


_loaded: dict[tuple[str, int, int], BrightStarCatalog] = {}
_load_lock = threading.Lock()


def get_bright_star_catalog(folder: str | Path | None = None) -> BrightStarCatalog | None:
    """Give the Bright Star Catalogue, reading the file once per process.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`, optional
        The catalogs folder. Default: the app's catalogs folder.

    Returns
    -------
    catalog : `BrightStarCatalog` or `None`
        The catalog, or `None` when the file is not on the disk or cannot be
        read. A missing file is a status, not an error.
    """
    path = Path(folder if folder is not None else catalog_cache_directory()) / BRIGHT_STAR_RELATIVE_PATH
    try:
        stat = path.stat()
        with gzip.open(path, "rt", encoding="latin-1") as stream:
            text = stream.read()
    except OSError, EOFError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _load_lock:
        if key not in _loaded:
            _loaded[key] = BrightStarCatalog(parse_bright_stars(text))
        return _loaded[key]
