"""Purpose: Made-up science library data for the library input tests.

Description: Builds targets with measured light frames on several nights (good
nights and one bright night), and a small stand-in for the science library.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from astropy.coordinates import SkyCoord

from astrometricslib import CaptureSetting, FilterType, FrameRecord, Target
from astrometricslib.models.target import FrameCapture
from wayfindinglib.test.observatory_support import equipment_of

SETTING = CaptureSetting(
    camera="CamA",
    telescope="Scope",
    filter_name=FilterType.L.value,
    exposure_s=60.0,
    gain=100,
    offset=10,
    binning=1,
)
FIRST_NIGHT = datetime(2026, 9, 24, 6, 0, tzinfo=UTC)
REVIEWED = (FIRST_NIGHT + timedelta(days=2)).date().isoformat()
"""The observing night with the bright sky: the last but one of four."""
STAR = ("HD 1", "09h 55m 33s", "+69° 03′ 55″")


def make_target(spec: tuple[str, str, str], nights: int, frames_per_night: int = 4) -> Target:
    """Build a library target with light frames on several nights.

    Every frame was taken with `SETTING`. Its sky glow is 0.5, or 1.0 on the
    third night.

    Returns
    -------
    target : `Target`
        The target.
    """
    target_id, ra, dec = spec
    frames = [
        FrameRecord(
            path=f"/lib/lights/{target_id}/Scope/CamA/n{night}_{index:03d}.fits",
            configuration_id="Scope",
            capture=FrameCapture(
                started_at=FIRST_NIGHT + timedelta(days=night, minutes=2 * index),
                exposure_s=60,
                filter=FilterType.L,
                camera="CamA",
                gain=100,
                offset=10,
                binning=1,
            ),
            quality={"sky_glow": 1.0 if night == 3 else 0.5},
        )
        for night in range(nights)
        for index in range(frames_per_night)
    ]
    return Target(id=target_id, sky=SkyCoord(ra, dec, unit=("hourangle", "deg")), frames=frames)


class FakeLibrary:
    """A stand-in for the science library's ``targets`` and ``equipment``.

    Parameters
    ----------
    targets : `list` [`Target`]
        The library targets. ``reads`` counts how often they are listed.
    config : `Any`
        The settings, which name the library folder.
    """

    def __init__(self, targets: list[Target], config: Any) -> None:
        self.reads = 0
        self.config = config
        self.equipment = equipment_of("Scope")
        self.targets = SimpleNamespace(query=self._list)
        self._targets = targets

    def _list(self, **_: Any) -> SimpleNamespace:
        """List the targets.

        Returns
        -------
        targets : `types.SimpleNamespace`
            Their page.
        """
        self.reads += 1
        return SimpleNamespace(items=tuple(self._targets))
