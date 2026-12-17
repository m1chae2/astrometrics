"""Purpose: Verify the spectroscopy run sends no Gaia XP download.

Description: The Gaia XP download is turned off. A star whose XP spectrum is
in the driver's disk cache is still compared with it. A star that is not in
the cache is stored as ``not_checked`` with `REASON_XP_DOWNLOAD_OFF`, and is
not counted as a failed download. A stand-in driver raises if its download
methods are called. No network is used.
"""

from collections.abc import Iterable

import numpy as np

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp import (
    REASON_XP_DOWNLOAD_OFF,
)
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import apply_result
from astrometricslib.pipelines.spectroscopy.test.test_gaia_xp_wiring import (
    _FAKE_IMAGE,
    build_pipeline,
    extraction_result,
)
from astrometricslib.test.synthetic.gaia_xp_spectra import FakeGaiaXpDriver, make_xp_spectrum

CACHED_SOURCE_ID = 1328045433153485824
UNCACHED_SOURCE_ID = CACHED_SOURCE_ID + 1


class NoDownloadDriver(FakeGaiaXpDriver):
    """A fake XP driver with a cache that fails the test on any download."""

    def prefetch_spectra(self, source_ids: Iterable[int]) -> None:
        """Fail: a batch download must never be asked for.

        Parameters
        ----------
        source_ids : `Iterable` [`int`]
            The sources asked for.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError(f"a Gaia XP batch download was requested: {sorted(source_ids)}")

    def sampled_spectrum(self, source_id: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Give a cached spectrum, and fail for a source that is not cached.

        Parameters
        ----------
        source_id : `int`
            The Gaia DR3 source id.

        Returns
        -------
        spectrum : `tuple` or `None`
            The stored arrays.

        Raises
        ------
        AssertionError
            If the source is not in the cache, because that would download.
        """
        if not self.has_cached_spectrum(source_id):
            raise AssertionError(f"a Gaia XP download was requested for {source_id}")
        return super().sampled_spectrum(source_id)


def test_cached_star_is_compared_and_uncached_star_is_not_checked() -> None:
    """A cached star is compared; an uncached one is not checked."""
    driver = NoDownloadDriver({CACHED_SOURCE_ID: make_xp_spectrum("G2V")}, cached_ids={CACHED_SOURCE_ID})
    pipeline = build_pipeline(driver)
    cached_star = StellarObject(id=f"Gaia DR3 {CACHED_SOURCE_ID}")
    uncached_star = StellarObject(id=f"Gaia DR3 {UNCACHED_SOURCE_ID}")

    cached_applied, uncached_applied = (
        apply_result(pipeline, extraction_result("G2V"), _FAKE_IMAGE, star.id, stars={star.id: star})
        for star in (cached_star, uncached_star)
    )

    assert cached_applied.gaia_xp_comparison.status == "compared"
    uncached = uncached_applied.gaia_xp_comparison
    assert uncached.status == "not_checked"
    assert uncached.not_checked_reason == REASON_XP_DOWNLOAD_OFF
    assert uncached.gaia_source_id == UNCACHED_SOURCE_ID
    assert driver.requested_ids == [CACHED_SOURCE_ID]
    assert pipeline.last_run_gaia_xp_download_failed_count == 0
