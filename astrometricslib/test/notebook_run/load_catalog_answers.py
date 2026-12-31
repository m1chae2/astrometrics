"""Purpose: TEST-ONLY loader of the stored catalog answers for the M 13 field.

Description: The notebook check runs with no network. What the app would ask
SIMBAD and Gaia about M 13 is kept as one Astropy ECSV table per catalog, with
the source, the query, the download date and the license in the table's
header. This script writes those rows into the catalog cache of the run, the
same files the app fills from its own requests, so the product code reads them
unchanged.

The variable star index (VSX) is not stored, because it states no license. The
app then finds no answer for it, says that VSX could not be reached and goes
on, as it does when the service is down.

The data tables are under their own licenses, not under the project's GPL (see
``catalog_answers/README.md``).

It writes only into a cache folder that is inside the run folder, so it can
never touch the user's own catalog cache. A missing file stops the run:
nothing is ever asked online.

The header's ``answers`` list says which questions a table answers:

* ``sky_tiles``: a region question, stored once for each sky tile of the
  answer's cone ``cone_deg`` (RA, declination and radius). Each tile gets the
  rows inside its circle.
* ``object``: the lookup of one name.
* ``star_tiles``: Gaia stars by sky tile, complete to ``complete_to_g``.

Usage::

    python -m astrometricslib.test.notebook_run.load_catalog_answers \
        <folder of the ECSV files> <run folder>
"""

import sys
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from astrometricslib._internal.drivers.catalog_answer_store import write_stored_answer
from astrometricslib._internal.drivers.catalog_store import record_tile_fetch
from astrometricslib._internal.drivers.gaia_cone_driver import tile_circle
from astrometricslib._internal.drivers.sky_tiles import tile_of_source_id, tiles_for_cone
from astrometricslib.foundation.paths import catalog_cache_directory
from astrometricslib.utilities.gaia_record_ids import gaia_record_id

# The tables, each named after its catalog.
ANSWER_FILES = ("simbad.ecsv", "gaia_dr3_variability.ecsv", "gaia_dr3.ecsv")

# The name the Gaia cache records as the service of these rows.
SERVICE_NAME = "stored test answers"


def read_answer_table(folder: Path, name: str) -> Table:
    """Read one stored table.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the stored answers.
    name : `str`
        One of `ANSWER_FILES`.

    Returns
    -------
    table : `astropy.table.Table`
        The rows, with the header in ``table.meta``.

    Raises
    ------
    FileNotFoundError
        If the file is missing.
    """
    path = folder / name
    if not path.is_file():
        raise FileNotFoundError(f"Stored catalog answers are missing: {path}. The check never asks online.")
    return Table.read(path, format="ascii.ecsv")


def _number(value: float) -> float | None:
    """Give a stored number, or `None` where the table has no value.

    Returns
    -------
    number : `float` or `None`
        `None` for a blank (NaN) cell.
    """
    return None if np.isnan(value) else float(value)


def _write_sky_tiles(table: Table, answer: dict, catalog: str) -> None:
    """Store one region answer for every sky tile of the answer's cone."""
    ra_column, dec_column = answer["position_columns"]
    places = SkyCoord(table[ra_column], table[dec_column], unit=u.deg)
    ra, dec, radius = answer["cone_deg"]
    for tile in tiles_for_cone(ra, dec, radius, answer["level"]):
        tile_ra, tile_dec, tile_radius = tile_circle(answer["level"], tile)
        inside = places.separation(SkyCoord(tile_ra, tile_dec, unit=u.deg)).deg <= tile_radius
        rows = table[answer["columns"]][inside]
        rows.meta.clear()
        write_stored_answer(catalog, f"{answer['variant']}|L{answer['level']}|{tile}", rows, catalog)


def _write_object(table: Table, answer: dict, catalog: str) -> None:
    """Store the answer to the lookup of one name."""
    rows = table[answer["columns"]][np.asarray(table["main_id"]).astype(str) == answer["main_id"]]
    rows.meta.clear()
    write_stored_answer(catalog, f"object|{answer['name']}|{answer['fields']}", rows, catalog)


def _write_star_tiles(table: Table, answer: dict) -> None:
    """Store the Gaia stars of each tile, with their dust where it is known."""
    tiles = tile_of_source_id(np.asarray(table["source_id"]), answer["level"])
    for tile in answer["tiles"]:
        stars = []
        for row in table[tiles == tile]:
            source_id = str(int(row["source_id"]))
            star = (
                source_id,
                float(row["ra"]),
                float(row["dec"]),
                float(row["phot_g_mean_mag"]),
                gaia_record_id(source_id),
                _number(row["pmra"]),
                _number(row["pmdec"]),
            )
            if row["dust_asked"]:
                star += (_number(row["ebpminrp_gspphot"]), _number(row["ag_gspphot"]))
            stars.append(star)
        record_tile_fetch(None, tile, answer["complete_to_g"], stars, SERVICE_NAME)


def load_catalog_answers(folder: Path, run_folder: Path) -> dict[str, int]:
    """Write every stored table into the run's own catalog cache.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the stored answers.
    run_folder : `pathlib.Path`
        The throwaway folder of this run. The catalog cache must be inside it.

    Returns
    -------
    rows : `dict` [`str`, `int`]
        The number of rows read from each file.

    Raises
    ------
    RuntimeError
        If the catalog cache is not inside the run folder.
    """
    cache = Path(catalog_cache_directory()).resolve()
    if not cache.is_relative_to(run_folder.resolve()):
        raise RuntimeError(
            f"The catalog cache {cache} is not inside the run folder {run_folder}. "
            "Set XDG_CACHE_HOME to a folder inside it, so the real cache is never written."
        )
    tables = {name: read_answer_table(folder, name) for name in ANSWER_FILES}
    for table in tables.values():
        catalog = table.meta["catalog"]
        for answer in table.meta["answers"]:
            if answer["kind"] == "sky_tiles":
                _write_sky_tiles(table, answer, catalog)
            elif answer["kind"] == "object":
                _write_object(table, answer, catalog)
            else:
                _write_star_tiles(table, answer)
    return {name: len(table) for name, table in tables.items()}


if __name__ == "__main__":
    loaded = load_catalog_answers(Path(sys.argv[1]), Path(sys.argv[2]))
    summary = ", ".join(f"{name} {rows} rows" for name, rows in loaded.items())
    sys.stdout.write(f"Stored catalog answers loaded: {summary}\n")
