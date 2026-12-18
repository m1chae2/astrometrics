"""Time how long the star list takes on a large made-up star library.

Builds a new library in a temporary folder, fills it with stars that each
have a light curve, and times `Astrometrics.stars.query` (summaries from
indexed columns), a count with ``limit=0``, a sky circle, and `stars.get` of
one whole star. Nothing outside the temporary folder is read or written.
Run it from the checkout to be measured:

    .venv/bin/python build/agent_tools/benchmark_star_query.py --stars 10000

Run it on two checkouts (for example before and after a change) to compare
them. Times change with the load on the machine, so each query runs several
times and the fastest and the middle times are printed.
"""

import argparse
import os
import statistics
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.time import Time
from astropy.timeseries import TimeSeries

from astrometricslib import AppConfiguration, Astrometrics
from astrometricslib.models.light_curve import build_light_curve
from astrometricslib.models.stellar_source import StellarObject


def _light_curve(points: int) -> TimeSeries:
    """Make one star's light curve, as `StellarObject.light_curve`.

    Parameters
    ----------
    points : `int`
        Number of points.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        Times one minute apart and flat brightness columns.
    """
    start = datetime(2026, 1, 1, tzinfo=UTC)
    times = Time([(start + timedelta(minutes=k)).timestamp() for k in range(points)], format="unix").tdb
    ones = np.ones(points)
    return build_light_curve(
        times,
        {
            "time_basis": "BJD_TDB",
            "time_site": "benchmark",
            "saturation_level_adu": 65535.0,
            "nonlinear_level_adu": 60000.0,
        },
        {"exposure_s": [30.0] * points, "nonlinear": [False] * points, "filter": ["L"] * points},
        flux=1000.0 * ones,
        flux_err=10.0 * ones,
        normalized_flux=ones,
        normalized_flux_err=0.01 * ones,
        detrended_flux=ones,
        detrended_flux_err=0.01 * ones,
        airmass=1.1 * ones,
        saturated=np.zeros(points, dtype=bool),
    )


def make_configuration(folder: Path) -> AppConfiguration:
    """Make a settings object whose settings file lies inside the folder.

    The settings file must be the folder's own before the settings object
    exists. Otherwise the object reads the user's real settings file, and the
    update saves this temporary folder's path into it.

    Parameters
    ----------
    folder : `Path`
        The library folder.

    Returns
    -------
    config : `AppConfiguration`
        Settings that name the folder as the image library.
    """
    os.environ["ASTROMETRICS_CONFIG_PATH"] = str(folder / "astrometrics.config.toml")
    os.environ.pop("ASTROMETRICS_CONFIG", None)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(folder)}})
    return config


def build_library(folder: Path, stars: int, points: int) -> Astrometrics:
    """Make a new library in a folder and fill it with stars.

    Parameters
    ----------
    folder : `Path`
        An empty folder for the library.
    stars : `int`
        Number of stars.
    points : `int`
        Light-curve points per star.

    Returns
    -------
    astrometrics : `Astrometrics`
        The library object over the new folder.
    """
    (folder / "targets").mkdir()
    (folder / "frames").mkdir()
    config = make_configuration(folder)
    astrometrics = Astrometrics(config)
    # Star records come only from detections, so the benchmark saves them
    # through the library's private catalog access.
    records = [
        StellarObject(
            id=f"Gaia DR3 {index}",
            name=f"Gaia DR3 {index}",
            sky=SkyCoord((10.0 + index * 1e-4) * u.deg, 20.0 * u.deg),
            light_curve=_light_curve(points),
        )
        for index in range(stars)
    ]
    astrometrics.stars._catalog_access.put(records, "stellar_catalog", {})
    return astrometrics


def time_call(call: Callable[[], object], repeats: int) -> tuple[float, float]:
    """Run a call several times and time it.

    Parameters
    ----------
    call : `Callable`
        The call to time.
    repeats : `int`
        How many times to run it.

    Returns
    -------
    times : `tuple` [`float`, `float`]
        The fastest and the middle time, in seconds.
    """
    seconds = []
    for _ in range(repeats):
        start = time.perf_counter()
        call()
        seconds.append(time.perf_counter() - start)
    return min(seconds), statistics.median(seconds)


def main() -> None:
    """Build the made-up library, time the star list and print the times.

    Raises
    ------
    SystemExit
        If the query does not list every star that was made.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stars", type=int, default=10_000, help="number of stars (default 10000)")
    parser.add_argument("--points", type=int, default=100, help="light-curve points per star (default 100)")
    parser.add_argument("--repeats", type=int, default=5, help="runs of each query (default 5)")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        start = time.perf_counter()
        astrometrics = build_library(Path(folder), args.stars, args.points)
        print(
            f"built {args.stars} stars with {args.points} points each in {time.perf_counter() - start:.1f} s"
        )
        listed = len(astrometrics.stars.query().items)
        if listed != args.stars:
            raise SystemExit(f"expected {args.stars} stars, the query listed {listed}")
        first_id = astrometrics.stars.query(limit=1).items[0].id
        center = SkyCoord(10.0 * u.deg, 10.0 * u.deg)
        runs: dict[str, Callable[[], object]] = {
            "stars.query()": astrometrics.stars.query,
            "stars.query(variable=True, limit=0).total": lambda: (
                astrometrics.stars.query(variable=True, limit=0).total
            ),
            "stars.query(near=..., radius=1 deg)": lambda: astrometrics.stars.query(
                near=center, radius=1.0 * u.deg
            ),
            "stars.get(one star)": lambda: astrometrics.stars.get(first_id),
        }
        for label, call in runs.items():
            fastest, middle = time_call(call, args.repeats)
            print(f"{label}: fastest {fastest:.3f} s, middle {middle:.3f} s")


if __name__ == "__main__":
    main()
