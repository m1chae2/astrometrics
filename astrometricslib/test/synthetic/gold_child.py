"""Purpose: One gold field run, inside the sandbox `gold_sandbox` starts.

Description: The process starts with its environment already set to the run
folder, so the program never reads the user's settings. Before anything is
created, every folder the program resolves is read back from the program and
must lie inside the run folder. Then one action runs:

* ``check``: print the resolved folders and stop.
* ``probe PATH ...``: also try to create a new file at each PATH, to show the
  sandbox refuses it. No folder is made on the way.
* ``full``: seed 0, which makes the library: frames, calibration, stacks,
  plate solve, brightness and spectra.
* ``full plain``: the same with optics that have no vignetting or dust and no
  calibration frames, to see what calibration changes.
* ``full noiseless``: the same field, optics, air and calibration without any
  random noise: no photon or read noise and no twinkling, in the lights and
  the calibration frames. Rounding to the camera's steps stays.
* ``notebook``: ``full``, then the files the validation notebook reads.
* ``repeat SEED``: the same spectral frames drawn with other noise, stacked
  and measured in the same library.

A run writes its line table (``lines_NN.ecsv``), the tested stars' spectra
(``spectra_NN.npz``) and, for a full run, what the tests read
(``results_00.json``) into the run folder.
"""

import json
import os
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["main", "require_inside", "resolved_places"]


def resolved_places(config: Any) -> dict[str, str]:
    """Read back every folder and file the program would write to.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings the run uses.

    Returns
    -------
    places : `dict` [`str`, `str`]
        Each place's name and path, as the program resolves it.
    """
    from astrometricslib._internal.drivers.catalog_answer_store import catalog_answers_path
    from astrometricslib._internal.drivers.catalog_store import get_catalog_cache_path
    from astrometricslib.foundation import paths

    library = Path(config.get_library_path())
    frames = Path(config.get_frames_path())
    stacks = Path(config.get_stacks_path())
    places = {
        "settings file": config.config_file_path,
        "library": library,
        "database": library / "astrometrics.db",
        "calibration list": config.get_library_file_path("calibration_frames.json"),
        "log database": config.get_logs_db_path(),
        "frames": frames,
        "lights": frames / "lights",
        "biases": frames / "biases",
        "darks": frames / "darks",
        "flats": frames / "flats",
        "stacks": stacks / "lights",
        "catalog cache": get_catalog_cache_path(config),
        "catalog answers": catalog_answers_path(),
        "logs": config.get_logs_path(),
        "data folder": paths.data_directory(),
        "settings folder": paths.config_directory(),
        "state folder": paths.state_directory(),
        "scratch folder": paths.scratch_directory(),
        "lock folder": paths.locks_directory(),
        "database backups": paths.backup_directory(),
        "Siril work folder": paths.siril_work_directory(),
        "home": Path.home(),
    }
    backup = config.get_backup_path()
    if backup is not None:
        places["backup copies"] = backup
    return {name: str(place) for name, place in places.items()}


def require_inside(folder: Path, config: Any) -> dict[str, str]:
    """Stop unless every place the program writes to is in the run folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The run folder, the only allowed place.
    config : `AppConfiguration`
        The settings the run uses.

    Returns
    -------
    places : `dict` [`str`, `str`]
        The resolved places, all inside `folder`.

    Raises
    ------
    RuntimeError
        If any of them lies outside it.
    """
    root = Path(folder).resolve()
    places = resolved_places(config)
    outside = [
        f"{name}: {place}" for name, place in places.items() if not Path(place).resolve().is_relative_to(root)
    ]
    if outside:
        raise RuntimeError(f"Not starting: outside the run folder {root}: {'; '.join(outside)}")
    return places


def _probe(path: Path) -> dict[str, Any]:
    """Try to create one new file outside the run folder.

    Returns
    -------
    answer : `dict`
        The path, whether its folder is visible, whether the file could be
        written and the error when not.
    """
    answer = {"path": str(path), "folder_visible": path.parent.is_dir(), "written": True, "error": ""}
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write("The gold field sandbox should have refused this file.\n")
    except OSError as error:
        answer.update(written=False, error=f"{type(error).__name__}: {error.strerror}")
    return answer


def _collect(astrometrics: Any, run: Any, truth: Any) -> dict[str, Any]:
    """Keep what the tests and pictures read from a full run.

    Returns
    -------
    results : `dict`
        Plain numbers and texts.
    """
    from astropy.io import fits
    from astropy.stats import sigma_clipped_stats

    from astrometricslib.test.synthetic.gold_run import tested_stars

    def numbers(values: Any) -> list:
        """Give an array or quantity as a plain list.

        Returns
        -------
        plain : `list`
            The values.
        """
        return np.asarray(getattr(values, "value", values)).tolist()

    stars = []
    for summary in astrometrics.stars.query(target=run.target):
        star = astrometrics.stars.get(summary.id)
        record: dict[str, Any] = {"id": star.id, "ra": None, "dec": None, "variability": []}
        if star.sky is not None:
            record["ra"], record["dec"] = float(star.sky.ra.deg), float(star.sky.dec.deg)
        for item in star.variability:
            entry = item.model_dump(mode="json", exclude={"transit_candidate"})
            entry["brightness_changes"] = item.brightness_changes
            record["variability"].append(entry)
        if star.light_curve is not None:
            curve = star.light_curve
            record["light_curve"] = {
                name: numbers(curve[name]) for name in curve.colnames if name not in ("time", "frame_path")
            }
        spectrum = star.spectrum
        if spectrum is not None:
            record["spectrum"] = {
                "wavelength": numbers(spectrum.data.spectral_axis),
                "flux": numbers(spectrum.data.flux),
                "error": numbers(spectrum.data.uncertainty.array),
                "mask": None if spectrum.data.mask is None else numbers(spectrum.data.mask),
                "classification": spectrum.classification.model_dump(mode="json"),
                "features": [
                    {
                        name: str(spectrum.features[name][row])
                        if spectrum.features[name].dtype.kind in "US"
                        else numbers(spectrum.features[name][row])
                        for name in spectrum.features.colnames
                    }
                    for row in range(len(spectrum.features))
                ],
            }
        stars.append(record)
    with fits.open(run.luminance_stack.stacked_image, memmap=False) as handle:
        stack = handle[0].data.astype(float)
    if stack.max() <= 1.5:
        stack = stack * 65535.0
    height, width = stack.shape
    middle = stack[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4]
    _, sky, noise = sigma_clipped_stats(middle, sigma=3.0)
    return {
        "stack": str(run.luminance_stack.stacked_image),
        "spectral_stack": str(run.spectral_stack.stacked_image),
        "seconds": run.seconds,
        "outcomes": {name: [result.outcome, result.reason] for name, result in run.results.items()},
        "luminance_sky_adu": float(sky),
        "luminance_noise_adu": float(noise),
        "tested": {
            str(truth["role"][n]) + " " + str(truth["source_id"][n]): star.id
            for n, star in tested_stars(run, truth).items()
        },
        "stars": stars,
    }


def main(arguments: Sequence[str]) -> None:
    """Check the folders, then run one action.

    Parameters
    ----------
    arguments : `~collections.abc.Sequence` [`str`]
        The action and its value.

    Raises
    ------
    RuntimeError
        If a folder lies outside the run folder, or there is no run folder.
    """
    named = os.environ.get("GOLD_RUN_FOLDER")
    settings = os.environ.get("ASTROMETRICS_CONFIG_PATH", "")
    if not named or not Path(settings).resolve().is_relative_to(Path(named).resolve()):
        raise RuntimeError("Not starting: this process was not prepared by gold_sandbox.")
    folder = Path(named).resolve()

    from astrometricslib import Astrometrics, get_configuration

    config = get_configuration()
    places = require_inside(folder, config)
    action = arguments[0]
    if action in ("check", "probe"):
        answer: dict[str, Any] = {"places": places, "cgroup": Path("/proc/self/cgroup").read_text().strip()}
        if action == "probe":
            answer["probes"] = [_probe(Path(target)) for target in arguments[1:]]
        sys.stdout.write("GOLD " + json.dumps(answer) + "\n")
        return

    from astrometricslib._internal.drivers.siril.core.version import siril_version
    from astrometricslib.test.synthetic.gold_field import (
        GOLD,
        read_gold_truth,
        write_calibration_frames,
        write_gold_field,
    )
    from astrometricslib.test.synthetic.gold_run import (
        GoldRun,
        line_table,
        run_counts,
        run_gold_pipelines,
        run_spectra,
        store_gold_catalog,
        tested_spectra,
    )

    truth = read_gold_truth()
    astrometrics = Astrometrics(config)
    full = action in ("full", "notebook")
    seed = 0 if full else int(arguments[1])
    if full:
        kind = arguments[1:]
        if kind not in ([], ["plain"], ["noiseless"]):
            raise RuntimeError(f"Unknown kind of run: {kind}")
        setup = replace(GOLD, calibration_flaws=False) if kind == ["plain"] else GOLD
        noise = kind != ["noiseless"]
        setup = setup if noise else replace(setup, scintillation=False)
        frames = write_gold_field(folder / "incoming", 0, setup=setup, add_noise=noise)
        calibration = None
        if setup.calibration_flaws:
            calibration = write_calibration_frames(folder / "calibration", setup=setup, add_noise=noise)
        store_gold_catalog(truth, config)
        run = run_gold_pipelines(astrometrics, frames, calibration)
    else:
        target = astrometrics.targets.get("M 39")
        if target is None:
            raise RuntimeError("Run 'full' first: it makes the library and the Luminance stack.")
        luminance = next(stack for stack in target.stacks if "SPEC" not in str(stack.stacked_image))
        frames = write_gold_field(folder / "incoming", 0, 0, noise_seed=seed)
        run = run_spectra(astrometrics, GoldRun(target, luminance, luminance), frames["Spectroscopy"])
    lines = line_table(run, truth, seed)
    lines.meta["seconds"] = {name: round(value, 1) for name, value in run.seconds.items()}
    lines.meta["siril"] = siril_version(config.get_siril_executable()) or "unknown"
    lines.meta["counts"] = run_counts(run, truth)
    np.savez(folder / f"spectra_{seed:02d}.npz", **tested_spectra(run, truth))
    lines.write(folder / f"lines_{seed:02d}.ecsv", format="ascii.ecsv", overwrite=True)
    if full:
        results = _collect(astrometrics, run, truth)
        (folder / "results_00.json").write_text(json.dumps(results, default=str), encoding="utf-8")
    if action == "notebook":
        from astrometricslib.test.synthetic.validation_data import write_notebook_data

        write_notebook_data(folder)
    sys.stdout.write("GOLD " + json.dumps({"done": action, "seconds": lines.meta["seconds"]}) + "\n")


# The pipelines' worker processes start this file again, so the work sits
# behind the guard.
if __name__ == "__main__":
    main(sys.argv[1:])
