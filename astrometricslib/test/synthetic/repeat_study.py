r"""Purpose: Repeat the gold field's spectra with new noise, to judge errors.

Description: One run shows one night's noise. To tell a biased measurement
from an unlucky one, and to see whether the pipeline's error bars are honest,
the spectral frames are drawn again with other noise seeds, and each set is
stacked by the real Siril and measured by the real spectroscopy, in the same
throwaway library. The solved Luminance stack is made once and used again,
since the repeats are about the spectra.

Each repeat takes several minutes, so the results are kept as a small table
beside the truth table (`REPEATS_FILE`) and made again by hand::

    python -m astrometricslib.test.synthetic.repeat_study FOLDER \
        --seeds 0-4 --noiseless NOISELESS_FOLDER --publish

FOLDER is a folder under the home folder. Seeds already done there are not
run again, so the command can be given one seed at a time, to leave Siril free
in between. The tested stars' spectra of each seed are kept there too. Every
run happens in the sandbox of `gold_sandbox`, which can write only FOLDER.
This program itself only reads the run's tables and writes the combined one.
"""

import argparse
import hashlib
import json
import platform
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

import numpy as np
from astropy.table import Table, vstack

from astrometricslib.test.synthetic.gold_field import (
    TRUTH_FILE,
    blur_like_camera,
    input_spectrum,
    read_gold_truth,
)
from astrometricslib.test.synthetic.gold_sandbox import run_in_sandbox
from astrometricslib.test.synthetic.stellar_models import telluric_transmission

__all__ = [
    "REPEATS_FILE",
    "class_table",
    "error_bars",
    "noise_comparison",
    "repeat_summary",
    "run_seed",
    "write_study",
]

REPEATS_FILE = TRUTH_FILE.with_name("gold_field_repeats.ecsv")
_COMMAND = "python -m astrometricslib.test.synthetic.repeat_study FOLDER --seeds 0-4 --noiseless N --publish"


def run_seed(folder: Path, seed: int) -> Table:
    """Run one noise seed in the folder's library and give its line table.

    Seed 0 is the full run that makes the library. Every other seed draws the
    spectral frames again, stacks them and measures their spectra.

    Parameters
    ----------
    folder : `pathlib.Path`
        The run folder.
    seed : `int`
        The noise seed.

    Returns
    -------
    lines : `astropy.table.Table`
        `gold_run.line_table` of the run, with its times in the metadata.

    Raises
    ------
    RuntimeError
        If the run failed.
    """
    folder = Path(folder).resolve()
    saved = folder / f"lines_{seed:02d}.ecsv"
    if not saved.is_file():
        action = ["full"] if seed == 0 else ["repeat", str(seed)]
        completed = run_in_sandbox(folder, action)
        if completed.returncode or not saved.is_file():
            raise RuntimeError(f"Seed {seed} failed:\n{completed.stderr[-4000:]}")
    return Table.read(saved, format="ascii.ecsv")


def _commit() -> str:
    """Give the commit the code is checked out at, read from git's files.

    Returns
    -------
    commit : `str`
        The commit's hash, or "unknown" outside a git checkout.
    """
    dot_git = next(
        (folder / ".git" for folder in Path(__file__).resolve().parents if (folder / ".git").exists()), None
    )
    if dot_git is None:
        return "unknown"
    # In a second worktree ".git" is a file that names the real folder.
    git = dot_git if dot_git.is_dir() else Path(dot_git.read_text().split(":", 1)[1].strip())
    if not (git / "HEAD").is_file():
        # The git folder of a second worktree may not be readable from here.
        return "unknown"
    head = (git / "HEAD").read_text().strip()
    if not head.startswith("ref:"):
        return head
    name = head.split()[1]
    common = git / (git / "commondir").read_text().strip() if (git / "commondir").is_file() else git
    if (common / name).is_file():
        return (common / name).read_text().strip()
    packed = (common / "packed-refs").read_text().splitlines()
    return next((line.split()[0] for line in packed if line.endswith(name)), "unknown")


def _provenance(seeds: Sequence[int], siril: str) -> dict:
    """Say what made the table: seeds, code and tool versions.

    Returns
    -------
    meta : `dict`
        The table's header. ``generator_sha256`` identifies the generator's
        files and the truth table, also before they are committed.
    """
    source = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted([*source.glob("*.py"), TRUTH_FILE]):
        digest.update(path.read_bytes())
    packages = ("numpy", "astropy", "scipy", "photutils", "specutils")
    return {
        "command": _COMMAND,
        "seeds": [int(seed) for seed in seeds],
        "commit": _commit(),
        "generator_sha256": digest.hexdigest(),
        "siril": siril,
        "python": platform.python_version(),
        "packages": {name: version(name) for name in packages},
    }


def repeat_summary(lines: Table) -> Table:
    """Give the bias and the pull of each measurement over all the repeats.

    The pull is the error divided by the error bar claimed for it. Honest
    error bars give a mean pull near 0 and a width near 1. With ``n`` values
    the mean pull is uncertain by about ``1 / sqrt(n)`` and the width by about
    ``1 / sqrt(2 n)``. Lines of the same star share its trail and its
    neighbors, so these are the smallest the uncertainties can be.

    Parameters
    ----------
    lines : `astropy.table.Table`
        Rows of `gold_run.line_table` from several seeds.

    Returns
    -------
    summary : `astropy.table.Table`
        One row for each measurement (the separate fit, or the pipeline's
        line table), line and group of stars: the number of values, the bias
        (mean of measured minus put in) and its error, the scatter, the
        median error bar claimed, and the mean and width of the pull.
    """
    rows = []
    groups = (("A stars", ("a_planck", "a_star")), ("emission star", ("emission",)))
    for method, label in (("fit", "separate fit"), ("app", "pipeline's line table")):
        for line in ("H-alpha", "H-beta", "H-gamma"):
            for group, roles in groups:
                use = np.isin(lines["role"], roles) & (lines["line"] == line)
                use &= np.isfinite(lines[f"{method}_w"]) & (lines[f"{method}_w_err"] > 0)
                if use.sum() < 3:
                    continue
                # The separate fit knows the made shape; the pipeline's table
                # is compared with what it gives on a picture without noise.
                reference = "put_w" if method == "fit" else "exact_w"
                error = np.asarray(lines[f"{method}_w"][use] - lines[reference][use])
                claimed = np.asarray(lines[f"{method}_w_err"][use])
                pull = error / claimed
                count = int(use.sum())
                spread = float(np.std(error, ddof=1))
                rows.append((
                    label,
                    line,
                    group,
                    count,
                    float(np.mean(error)),
                    spread / np.sqrt(count),
                    spread,
                    float(np.median(claimed)),
                    float(np.mean(pull)),
                    float(np.std(pull, ddof=1)),
                ))
    names = ("method", "line", "stars", "n", "bias_a", "bias_err_a", "scatter_a", "claimed_a", "pull_mean")
    return Table(rows=rows, names=(*names, "pull_width"))


def _seed_list(text: str) -> list[int]:
    """Read "3" or "0-10" or "1,4,7" as a list of seeds.

    Returns
    -------
    seeds : `list` [`int`]
        The seeds.
    """
    seeds: list[int] = []
    for part in text.split(","):
        first, _, last = part.partition("-")
        seeds += range(int(first), int(last or first) + 1)
    return seeds


def _nearest(grid: np.ndarray, wavelength: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Take another run's sample nearest each wavelength of a grid.

    Reading between samples would smooth the noise and hide scatter.

    Returns
    -------
    values : `numpy.ndarray`
        One per grid point, blank when no sample lies within half a step.
    """
    index = np.clip(np.searchsorted(wavelength, grid), 1, wavelength.size - 1)
    index = np.where(
        np.abs(wavelength[index - 1] - grid) < np.abs(wavelength[index] - grid), index - 1, index
    )
    return np.where(np.abs(wavelength[index] - grid) <= 6.0, values[index], np.nan)


_BANDS = (("blue", 4200.0, 5200.0), ("middle", 5200.0, 6300.0), ("red", 6300.0, 7400.0))


def error_bars(folder: Path, seeds: Sequence[int]) -> Table:
    """Compare each judged star's stated errors with the scatter of the runs.

    Parameters
    ----------
    folder : `pathlib.Path`
        The run folder with ``spectra_NN.npz`` of each seed.
    seeds : `~collections.abc.Sequence` [`int`]
        The runs.

    Returns
    -------
    table : `astropy.table.Table`
        Per star, the stated error over the real scatter in each part of the
        spectrum: 1 is right, below 1 the error is too small.
    """
    truth = read_gold_truth()
    data = [np.load(folder / f"spectra_{seed:02d}.npz") for seed in seeds]
    rows = []
    for row in truth[
        np.isin(truth["role"], ["a_planck", "a_star", "emission", "g_star", "k_star", "variable"])
    ]:
        key = str(row["source_id"])
        if not all(f"{key}_flux" in run.files for run in data):
            continue
        grid = data[0][f"{key}_wavelength"]
        flux, error = [], []
        for run in data:
            w, f, e = (np.asarray(run[f"{key}_{name}"], float) for name in ("wavelength", "flux", "error"))
            flux.append(_nearest(grid, w, f))
            error.append(_nearest(grid, w, e))
        flux, error = np.array(flux), np.array(error)
        # What is common to a whole spectrum, its brightness, is taken out.
        usable = np.all(np.isfinite(flux) & np.isfinite(error), axis=0)
        middle = usable & (grid > 5000) & (grid < 6000)
        scale = np.median(flux[:, middle] / np.mean(flux[:, middle], axis=0), axis=1)[:, np.newaxis]
        flux, error = flux / scale, error / scale
        values = [str(row["role"]), int(row["source_id"])]
        for _, low, high in _BANDS:
            part = usable & (grid >= low) & (grid < high) & np.all(error > 0, axis=0)
            scatter = np.mean(np.var(flux[:, part], axis=0, ddof=1))
            values.append(float(np.sqrt(np.mean(error[:, part] ** 2) / scatter)))
        rows.append(values)
    return Table(rows=rows, names=("role", "source_id", *(name for name, _, _ in _BANDS)))


def noise_comparison(noisy: Path, noiseless: Path) -> Table:
    """Compare a noisy run with the noiseless one, star by star.

    Parameters
    ----------
    noisy, noiseless : `pathlib.Path`
        The two run folders, each with ``results_00.json``.

    Returns
    -------
    table : `astropy.table.Table`
        Per star, the classes, the noiseless spectrum's distance from the
        blurred input, and the mean and spread of the noisy minus noiseless
        difference over the stated error.
    """
    truth = read_gold_truth()
    runs = [
        json.loads((folder / "results_00.json").read_text(encoding="utf-8")) for folder in (noisy, noiseless)
    ]
    rows = []
    for row in truth[
        np.isin(truth["role"], ["a_planck", "a_star", "emission", "g_star", "k_star", "variable"])
    ]:
        spectra = []
        for run in runs:
            star = {saved["id"]: saved for saved in run["stars"]}[
                run["tested"][f"{row['role']} {row['source_id']}"]
            ]
            spectrum = star["spectrum"]
            w, f, e = (np.asarray(spectrum[name], float) for name in ("wavelength", "flux", "error"))
            f = np.where(np.asarray(spectrum["mask"]), np.nan, f) if spectrum["mask"] is not None else f
            level = np.nanmean(f[(w > 5450) & (w < 5550)])
            spectra.append((
                w,
                f / level,
                e / level,
                spectrum["classification"].get("spectral_type") or "none",
            ))
        (w1, f1, e1, class_noisy), (w0, f0, _, class_noiseless) = spectra
        noisy_on_grid = _nearest(w0, w1, f1)
        stated = _nearest(w0, w1, e1)
        put = blur_like_camera(w0, input_spectrum(row, w0) * telluric_transmission(w0))
        put = put / np.mean(put[(w0 > 5450) & (w0 < 5550)])
        use = (w0 > 4200) & (w0 < 7800) & np.isfinite(noisy_on_grid) & np.isfinite(f0) & (stated > 0)
        pull = (noisy_on_grid[use] - f0[use]) / stated[use]
        method = float(np.sqrt(np.mean((f0[use] - put[use]) ** 2)))
        rows.append((
            str(row["role"]),
            int(row["source_id"]),
            class_noiseless,
            class_noisy,
            method,
            float(pull.mean()),
            float(pull.std()),
        ))
    names = ("role", "source_id", "class_noiseless", "class_noisy", "method_rms", "pull_mean", "pull_std")
    return Table(rows=rows, names=names)


_LETTERS = "OBAFGKM"


def _letter(temperature_k: float) -> str:
    """Give the class letter of a temperature.

    Returns
    -------
    letter : `str`
        One of O B A F G K M, by the usual boundaries.
    """
    bounds = (("O", 30000), ("B", 10000), ("A", 7500), ("F", 6000), ("G", 5200), ("K", 3700))
    return next((letter for letter, low in bounds if temperature_k >= low), "M")


def class_table(folder: Path) -> Table:
    """List every classified star of a run beside its made-up class.

    Parameters
    ----------
    folder : `pathlib.Path`
        A run folder with ``results_00.json``.

    Returns
    -------
    table : `astropy.table.Table`
        Per classified star of the truth table: its brightness, the letter
        of its temperature, how its light was made, the type found, and how
        many letters apart.
    """
    truth = {int(row["source_id"]): row for row in read_gold_truth()}
    run = json.loads((folder / "results_00.json").read_text(encoding="utf-8"))
    rows = []
    for star in run["stars"]:
        found = ((star.get("spectrum") or {}).get("classification") or {}).get("spectral_type") or ""
        if not star["id"].startswith("Gaia") or not found or found[0] not in _LETTERS:
            continue
        source_id = int(star["id"].split()[-1])
        if source_id not in truth:
            continue
        row = truth[source_id]
        true = _letter(float(row["temperature_k"]))
        off = abs(_LETTERS.index(found[0]) - _LETTERS.index(true))
        rows.append((source_id, float(row["g_mag"]), str(row["continuum"]), true, found, off))
    names = ("source_id", "g_mag", "continuum", "true_letter", "found_type", "letters_off")
    return Table(rows=rows, names=names)


def write_study(folder: Path, seeds: Sequence[int], noiseless: Path, out: Path) -> None:
    """Write the study tables from runs already made.

    Parameters
    ----------
    folder : `pathlib.Path`
        The run folder of the noisy runs.
    seeds : `~collections.abc.Sequence` [`int`]
        Its runs.
    noiseless : `pathlib.Path`
        The noiseless run's folder.
    out : `pathlib.Path`
        Where to write.
    """
    tables = [Table.read(folder / f"lines_{seed:02d}.ecsv", format="ascii.ecsv") for seed in seeds]
    meta = _provenance(list(seeds), tables[-1].meta.get("siril", "unknown"))
    lines = vstack(tables, metadata_conflicts="silent", join_type="outer")
    for name, table in (
        (REPEATS_FILE.name, lines),
        ("gold_field_errorbars.ecsv", error_bars(folder, seeds)),
        ("gold_field_noise.ecsv", noise_comparison(folder, noiseless)),
        ("gold_field_classes.ecsv", class_table(folder)),
    ):
        table.meta = meta
        table.write(out / name, format="ascii.ecsv", overwrite=True)


def main() -> None:
    """Run the seeds asked for and write the study tables."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("folder", type=Path, help="a run folder under the home folder")
    parser.add_argument("--seeds", type=_seed_list, default=_seed_list("0-4"))
    parser.add_argument("--noiseless", type=Path, help="the folder of a noiseless run, for the comparison")
    parser.add_argument("--publish", action="store_true", help="write the tables beside the truth table")
    arguments = parser.parse_args()
    for seed in arguments.seeds:
        lines = run_seed(arguments.folder, seed)
        sys.stdout.write(f"seed {seed}: {len(lines)} rows, seconds {lines.meta.get('seconds')}\n")
        sys.stdout.flush()
    out = TRUTH_FILE.parent if arguments.publish else arguments.folder
    if arguments.noiseless is not None:
        write_study(arguments.folder, list(arguments.seeds), arguments.noiseless, out)
    tables = [
        Table.read(arguments.folder / f"lines_{seed:02d}.ecsv", format="ascii.ecsv")
        for seed in arguments.seeds
    ]
    combined = vstack(tables, metadata_conflicts="silent", join_type="outer")
    sys.stdout.write("\n".join(repeat_summary(combined).pformat(max_width=200, max_lines=-1)) + "\n")


if __name__ == "__main__":
    main()
