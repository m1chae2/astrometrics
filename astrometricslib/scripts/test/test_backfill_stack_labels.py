"""Tests for the stack labels backfill.

A stack with a current identification and no labels file gets one that reads
back with the matched stars. A stack whose identification is out of date, one
that already has current labels and one whose stack file is gone are skipped.
"""

import json
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.models.stack_identification import NamedDetection, StackIdentification
from astrometricslib.pipelines.astrometry.processing import stack_identification
from astrometricslib.scripts import backfill_stack_labels as script
from astrometricslib.utilities.stack_labels import AstrometryStackResult, labels_path_for


def _identification(path: str) -> StackIdentification:
    """Build a record with a matched, an unnamed and a catalog-only star.

    Parameters
    ----------
    path : `str`
        The stack.

    Returns
    -------
    identification : `StackIdentification`
        The record, from a run where SIMBAD answered and no tile was missing.
    """
    stars = [
        NamedDetection(
            id="s1", name="Vega", kind="matched", x=10.0, y=20.0, ra_deg=1.0, dec_deg=2.0, library_id="Vega"
        ),
        NamedDetection(
            id="s2", name="Unnamed star", kind="unmatched", x=30.0, y=40.0, ra_deg=1.0, dec_deg=2.0
        ),
        NamedDetection(
            id="s3",
            name="Gaia 3",
            kind="catalog_only",
            x=50.0,
            y=60.0,
            ra_deg=1.0,
            dec_deg=2.0,
            library_id="Gaia DR3 3",
        ),
    ]
    return StackIdentification(
        path=path,
        width=100,
        height=100,
        solution_reused=True,
        stars=stars,
        matched_count=1,
        unmatched_count=1,
        catalog_only_count=1,
        gaia_depth=19.0,
        catalog_only_limit=18.0,
        simbad_used=True,
    )


def _stack_with_identification(folder: Path, name: str) -> str:
    """Write a small stack and its full identification, with no labels file.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder.
    name : `str`
        The stack's name without extension.

    Returns
    -------
    path : `str`
        The stack's path.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [250.0, 36.0]
    wcs.wcs.crpix = [50.0, 50.0]
    wcs.wcs.cdelt = [-1e-3, 1e-3]
    header = wcs.to_header()
    header["PLTSOLVD"] = True
    folder.mkdir(parents=True, exist_ok=True)
    path = str(folder / f"{name}.fits")
    fits.PrimaryHDU(data=np.zeros((100, 100), dtype=np.float32), header=header).writeto(path)
    stack_identification._save(path, _identification(path))
    Path(labels_path_for(path)).unlink()
    return path


def test_backfill_writes_skips_and_reads_back(tmp_path: Path) -> None:
    """Each case gets its outcome; the written file gives the right stars."""
    folder = tmp_path / "lights" / "M 1"
    fresh = _stack_with_identification(folder, "fresh")
    stale = _stack_with_identification(folder, "stale")
    # Changing the stack after the record was saved makes the record stale.
    with open(stale, "ab") as handle:
        handle.write(b"\0" * 2880)
    done = _stack_with_identification(folder, "done")
    stack_identification._save_labels(done, _identification(done))
    gone = _stack_with_identification(folder, "gone")
    Path(gone).unlink()
    done_text = Path(labels_path_for(done)).read_text(encoding="utf-8")

    dry_counts = script.backfill_labels([str(tmp_path)], dry_run=True)
    assert not Path(labels_path_for(fresh)).exists()
    assert dry_counts[script.WOULD_WRITE] == 1

    counts = script.backfill_labels([str(tmp_path)], dry_run=False)

    assert counts == {
        script.WRITTEN: 1,
        script.SKIP_STALE: 1,
        script.SKIP_CURRENT: 1,
        script.SKIP_NO_STACK: 1,
    }
    assert not Path(labels_path_for(stale)).exists()
    assert Path(labels_path_for(done)).read_text(encoding="utf-8") == done_text
    stars = AstrometryStackResult(fresh).field_stars
    assert [(star.name, star.x, star.y, star.star_id) for star in stars] == [("Vega", 10.0, 20.0, "Vega")]
    assert script.backfill_labels([str(tmp_path)], dry_run=False)[script.WRITTEN] == 0


def test_rewrite_writes_a_current_labels_file_again_without_duplicates(tmp_path: Path) -> None:
    """``--rewrite`` replaces a current file; the default leaves it alone."""
    path = _stack_with_identification(tmp_path / "lights" / "M 1", "dirty")
    identification = _identification(path)
    # A second detection of the same star, as an older record holds.
    twin = identification.stars[0].model_copy(update={"id": "s4", "x": 12.0, "y": 22.0})
    identification.stars.append(twin)
    stack_identification._save_labels(path, identification)
    labels_file = Path(labels_path_for(path))
    # Put the duplicate into the file by hand, as an older writer would have.
    text = labels_file.read_text(encoding="utf-8")
    record = json.loads(text)
    record["stars"].append({"name": "Vega", "x": 12.0, "y": 22.0, "star_id": "Vega"})
    labels_file.write_text(json.dumps(record), encoding="utf-8")
    dirty_text = labels_file.read_text(encoding="utf-8")

    assert script.backfill_labels([str(tmp_path)], dry_run=False)[script.SKIP_CURRENT] == 1
    assert labels_file.read_text(encoding="utf-8") == dirty_text

    counts = script.backfill_labels([str(tmp_path)], dry_run=False, rewrite=True)

    assert counts[script.WRITTEN] == 1
    ids = [star.star_id for star in AstrometryStackResult(path).field_stars]
    assert ids == ["Vega"]
    assert script.main(["--folder", str(tmp_path), "--rewrite"]) == 0
