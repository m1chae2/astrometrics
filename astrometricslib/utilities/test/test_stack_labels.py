"""Tests for the labels file kept beside a stack and `Target.results`.

The file must be read only while its stamp matches the stack, building the
field must read nothing, and a header pointing guess must never count as a
plate solution.
"""

import json
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS
from pydantic import ValidationError

from astrometricslib.foundation.errors import MovedError
from astrometricslib.models.stack_identification import NamedDetection as StackStar
from astrometricslib.models.stack_identification import StackIdentification
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.astrometry.processing import stack_identification
from astrometricslib.pipelines.shared.stack_sidecar import file_stamp
from astrometricslib.utilities import stack_labels


def _identification(path: str, *, simbad_used: bool = True, tiles_missing: int = 0) -> StackIdentification:
    """Build a saved result: a matched, an unmatched, a catalog-only star.

    Parameters
    ----------
    path : `str`
        The stack.
    simbad_used : `bool`, optional
        Whether SIMBAD answered.
    tiles_missing : `int`, optional
        The Gaia tiles missing.

    Returns
    -------
    identification : `StackIdentification`
        The result.
    """

    def star(number: int, kind: str, library_id: str | None) -> StackStar:
        """Build one star.

        Returns
        -------
        star : `NamedDetection`
            The star.
        """
        return StackStar(
            id=f"s{number}",
            name=f"Name {number}",
            kind=kind,
            x=10.0 * number,
            y=20.0 * number,
            ra_deg=1.0,
            dec_deg=2.0,
            library_id=library_id,
        )

    return StackIdentification(
        path=path,
        width=100,
        height=100,
        solution_reused=True,
        stars=[
            star(1, "matched", "Gaia DR3 1"),
            star(2, "unmatched", None),
            star(3, "catalog_only", "Gaia DR3 3"),
        ],
        matched_count=1,
        unmatched_count=1,
        catalog_only_count=1,
        gaia_depth=19.0,
        catalog_only_limit=18.0,
        gaia_tiles_missing=tiles_missing,
        simbad_used=simbad_used,
    )


def _make_stack(tmp_path: Path, *, plate_solved: bool = True) -> str:
    """Write a small FITS stack with a sky map in its header.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder.
    plate_solved : `bool`, optional
        Whether the header marks the sky map as a plate solution.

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
    header["STACKCNT"] = 5
    if plate_solved:
        header["PLTSOLVD"] = True
    path = tmp_path / "target_stacked.fits"
    fits.PrimaryHDU(data=np.zeros((100, 100), dtype=np.float32), header=header).writeto(path)
    return str(path)


def test_the_labels_hold_only_matched_stars_and_the_run_facts(tmp_path: Path) -> None:
    """Only matched stars are written, each as name, x, y and star_id."""
    stack = _make_stack(tmp_path)
    stack_identification._save_labels(stack, _identification(stack))

    record = json.loads(Path(stack_labels.labels_path_for(stack)).read_text())

    assert record["stars"] == [{"name": "Name 1", "x": 10.0, "y": 20.0, "star_id": "Gaia DR3 1"}]
    assert record["stack_path"] == stack
    assert record["stack_stamp"] == file_stamp(stack)
    assert record["complete"] is True
    assert {"pipeline_version", "identification_version", "job_id", "version"} <= set(record)


def test_the_stamp_is_the_one_the_sidecar_helpers_use(tmp_path: Path) -> None:
    """The light reader and `stack_sidecar.file_stamp` agree on the stamp."""
    stack = _make_stack(tmp_path)

    assert stack_labels.stack_stamp(stack) == file_stamp(stack)
    assert stack_labels.stack_stamp(str(tmp_path / "missing.fits")) is None


def test_the_stars_are_read_only_while_the_stack_is_unchanged(tmp_path: Path) -> None:
    """A restack leaves the old labels unread."""
    stack = _make_stack(tmp_path)
    stack_identification._save_labels(stack, _identification(stack))
    assert [star.name for star in stack_labels.read_field_stars(stack)] == ["Name 1"]

    with open(stack, "ab") as handle:
        handle.write(b"x")

    assert stack_labels.read_field_stars(stack) == []


def test_an_identified_star_is_frozen() -> None:
    """The small star model cannot be changed after it is made."""
    star = stack_labels.FieldStar(name="Vega", x=1.0, y=2.0, star_id="HD 172167")

    with pytest.raises(ValidationError):
        star.x = 5.0


@pytest.mark.parametrize(
    ("simbad_used", "tiles_missing", "expected"),
    [(True, 0, True), (False, 0, False), (True, 2, False)],
)
def test_the_labels_are_current_only_when_complete(
    tmp_path: Path, simbad_used: bool, tiles_missing: int, expected: bool
) -> None:
    """A run with SIMBAD offline or Gaia tiles missing is never current."""
    stack = _make_stack(tmp_path)
    stack_identification._save_labels(
        stack, _identification(stack, simbad_used=simbad_used, tiles_missing=tiles_missing)
    )

    assert stack_identification.labels_are_current(stack) is expected


def test_labels_of_another_version_are_not_current(tmp_path: Path) -> None:
    """A change of pipeline or identification version counts as a change."""
    stack = _make_stack(tmp_path)
    stack_identification._save_labels(stack, _identification(stack))
    labels_path = Path(stack_labels.labels_path_for(stack))
    record = json.loads(labels_path.read_text())

    for key, value in (("pipeline_version", "0.0.1"), ("identification_version", 99)):
        changed = {**record, key: value}
        labels_path.write_text(json.dumps(changed))
        assert stack_identification.labels_are_current(stack) is False


def test_building_the_field_reads_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The mapping is keyed like the stacks; nothing is read."""
    target = Target(id="Test")
    target.stacking.stacks_by_configuration = {
        "A@300mm": StackConfigurationResult(
            configurationKey="A@300mm", stackedImage=str(tmp_path / "a.fits")
        ),
        "B@800mm": StackConfigurationResult(
            configurationKey="B@800mm", stackedImage=str(tmp_path / "b.fits")
        ),
    }

    def fail(*_args: object, **_keywords: object) -> None:
        """Fail if a file is read.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("a file was read")

    monkeypatch.setattr(stack_labels.json, "load", fail)
    monkeypatch.setattr(stack_labels, "read_stack_wcs", fail)

    stacks = target.results.astrometry.stacks

    assert list(stacks) == ["A@300mm", "B@800mm"]
    assert stacks["A@300mm"].stack_path == str(tmp_path / "a.fits")


def test_an_entry_reads_its_stars_and_solution_when_asked(tmp_path: Path) -> None:
    """`stars` and `wcs` come from the files, fresh on every read."""
    stack = _make_stack(tmp_path)
    target = Target(id="Test")
    target.stacking.stacks_by_configuration = {
        "A@300mm": StackConfigurationResult(configurationKey="A@300mm", stackedImage=stack)
    }
    entry = target.results.astrometry.stacks["A@300mm"]
    assert entry.field_stars == []

    stack_identification._save_labels(stack, _identification(stack))

    assert [(star.name, star.x, star.y, star.star_id) for star in entry.field_stars] == [
        ("Name 1", 10.0, 20.0, "Gaia DR3 1")
    ]
    assert entry.wcs is not None
    assert entry.wcs.has_celestial
    assert "results" not in target.__dict__


def test_a_pointing_guess_in_the_header_is_not_a_plate_solution(tmp_path: Path) -> None:
    """A header sky map without the plate-solved mark gives no `wcs`."""
    stack = _make_stack(tmp_path, plate_solved=False)

    assert stack_labels.read_stack_wcs(stack) is None
    assert stack_labels.read_stack_wcs(str(tmp_path / "missing.fits")) is None


def test_results_is_a_property_outside_the_stored_record() -> None:
    """The field is in no dump and no field list."""
    target = Target(id="Test")

    assert "results" not in Target.model_fields
    assert isinstance(Target.__dict__["results"], property)
    assert "results" not in target.model_dump()


def test_an_old_record_with_number_of_stars_still_loads() -> None:
    """The removed key is ignored when a stored record is read."""
    target = Target.model_validate({"id": "Test", "numberOfStars": 12})

    assert target.id == "Test"
    assert "numberOfStars" not in target.model_dump(by_alias=True)


def test_the_old_star_count_name_says_where_it_went() -> None:
    """Reading `number_of_stars` says what replaced it."""
    target = Target(id="Test")

    with pytest.raises(MovedError, match=r"results\.astrometry\.stacks"):
        _ = target.number_of_stars
