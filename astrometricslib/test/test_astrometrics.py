"""Purpose: Unit tests for Astrometrics API High-Level Interface.

Description: Verifies overall Target access and creation via the high-level
Astrometrics high-level interface.
"""

from pathlib import Path

import pytest

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.target import StackConfigurationResult
from astrometricslib.pipelines.tasks import analyze_target


def test_astrometrics_target_access(tmp_path: Path) -> None:
    """Verify the interface retrieves targets created through the API.

    Targets created via `TargetCatalog.create` must show up again on a
    subsequent `TargetCatalog.list` call.
    """
    # Setup mock config
    config = AppConfiguration()
    library_path = tmp_path / "library"
    library_path.mkdir()
    (library_path / "targets").mkdir()
    original_path = config.get_value("Image Library", "path", fallback="./library")
    config.update_config({"Image Library": {"path": str(library_path)}})

    try:
        astrometrics = Astrometrics(config=config)

        # Verify initial state
        assert len(astrometrics.targets.query(include_empty=True).items) == 0

        astrometrics.targets.create("Vega")

        targets = astrometrics.targets.query(include_empty=True).items
        assert len(targets) == 1
        assert targets[0].id == "Vega"
    finally:
        config.update_config({"Image Library": {"path": original_path}})


def test_astrometrics_keeps_no_copy_of_the_star_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `Astrometrics` neither loads nor holds the whole star catalog.

    Two real production incidents came from this. `Astrometrics.__init__`
    once loaded the entire local catalog eagerly (about 270,000 stars,
    550MB of stored JSON), which ran memory-capped batch workers out of
    memory. Later a lazy `stellar_objects` property kept one permanent
    full copy (about 2.8 GB) beside the ones other code loaded, and the
    backend was killed for running out of memory. The database is the one
    copy of the catalog now, reached through `astrometrics.stars`.
    """
    config = AppConfiguration()
    library_path = tmp_path / "library"
    library_path.mkdir()
    (library_path / "targets").mkdir()
    original_path = config.get_value("Image Library", "path", fallback="./library")
    config.update_config({"Image Library": {"path": str(library_path)}})

    try:
        dataset_types_read: list[str] = []
        original_get = CatalogAccess.get

        def _counting_get(self, dataset_type, selector):  # ruff: ignore[missing-return-type-private-function, missing-type-function-argument]
            dataset_types_read.append(dataset_type)
            return original_get(self, dataset_type, selector)

        monkeypatch.setattr(CatalogAccess, "get", _counting_get)

        astrometrics = Astrometrics(config=config)

        assert "stellar_catalog" not in dataset_types_read
        assert not hasattr(astrometrics, "stellar_objects")
    finally:
        config.update_config({"Image Library": {"path": original_path}})


def test_astrometry_pulls_solved_coordinates_when_unpopulated(tmp_path: Path) -> None:
    """Verifies target RA/Dec are backfilled from the WCS center when unset.

    If the target's RA and Dec are unpopulated or zero, they should be
    updated from the WCS center during astrometry analysis.
    """
    from unittest.mock import MagicMock, patch

    config = AppConfiguration()
    library_path = tmp_path / "library"
    library_path.mkdir()
    (library_path / "targets").mkdir()
    original_path = config.get_value("Image Library", "path", fallback="./library")
    config.update_config({"Image Library": {"path": str(library_path)}})

    try:
        astrometrics = Astrometrics(config=config)
        target = astrometrics.targets.create("TestTarget")
        # Ensure coordinates are unpopulated
        target.ra = "0h 0m 0s"
        target.dec = "0° 0′ 0′′"
        target.stacks.append(StackConfigurationResult(configuration_key="main", stacked_image="dummy.fits"))
        # The stack's detections are written against a stack of the library.
        from astrometricslib._internal.drivers.catalog_access import CatalogAccess

        catalog_access = CatalogAccess(config)
        catalog_access.put([target], "target_catalog", {})

        # Mock AstrometryPipeline
        mock_pipeline_class = MagicMock()
        mock_pipeline_inst = MagicMock()
        mock_pipeline_class.return_value = mock_pipeline_inst

        mock_context = MagicMock()
        mock_wcs = MagicMock()
        # Mock crval: RA=180.0 deg, Dec=-45.0 deg
        mock_wcs.wcs.crval = [180.0, -45.0]
        mock_context.wcs = mock_wcs
        mock_context.stellar_objects = []
        mock_pipeline_inst.process.return_value = mock_context

        with patch(
            "astrometricslib.pipelines.astrometry.pipeline.AstrometryPipeline",
            mock_pipeline_class,
        ):
            # `pipeline_type`, not `type`. `type` is not a parameter of
            # analyze_target, so it used to fall into **kwargs and get
            # forwarded all the way down into AstrometryPipeline.process().
            # It only looked fine because that class is mocked here, so the
            # bogus argument landed on a MagicMock that accepts anything.
            analyze_target(target, pipeline_type="astrometry", catalog_access=catalog_access)

        # Verify that coordinates were pulled from WCS
        # 180 deg RA -> 12h, -45 deg Dec -> -45d
        assert "12" in target.ra
        assert "-45" in target.dec
    finally:
        config.update_config({"Image Library": {"path": original_path}})


def test_plot_fits_star_field_handles_none_image_data() -> None:
    """Verify plot_fits_star_field handles None image_data gracefully."""
    import matplotlib.pyplot as plt

    from astrometricslib.visualization import plot_fits_star_field

    ax = plot_fits_star_field(image_data=None, stellar_objects=[])
    assert ax is not None
    plt.close(ax.figure)
