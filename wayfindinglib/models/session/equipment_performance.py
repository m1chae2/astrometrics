"""Purpose: The records of how the equipment did, on a night or an observation.

Description: `ObservationPerformance` says what the equipment did while one
target was photographed: guiding, pointing, tracking, focus temperature and
lost time. `NightPerformance` has the same fields for a whole night, and lists
the night's guiding runs and alignments. Neither says how good a picture is:
that is in the ``quality`` of each frame. A value that was not measured is
`None`.

``observatory.performance`` gives the nights, and `Observation.performance` the
observations. These values are worked out when they are read, from the guide
logs, the Ekos logs, the plate solves and the frames.

`NightHealth` says how the telescope computer and its power did in a night. It
is stored when the logs are copied, because the computer's own records do not
last.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from wayfindinglib.models.session.telemetry import Alignment, PointingModel

__all__ = ["GuidingRun", "HealthEvent", "NightHealth", "NightPerformance", "ObservationPerformance"]

_LABEL_WIDTH = 23
"""How wide the names are when a performance is printed, in characters."""


class ObservationPerformance(BaseModel):
    """How the equipment did during an observation's own exposures."""

    guiding_rms_arcsec: float | None = Field(
        default=None,
        description="Typical guiding error for each axis, without single jumps. Look at this first.",
    )
    guiding_lost_fraction: float | None = Field(
        default=None, description="Share of the guide frames that were lost, from 0 to 1."
    )
    pointing_error_arcsec: float | None = Field(
        default=None,
        description=(
            "How far off the target the first slew ended. For a night, the average of all its plate solves."
        ),
    )
    tracking_drift_arcsec_per_min: float | None = Field(
        default=None, description="How fast the target moved while it was tracked. 0 when no drift shows."
    )
    focus_change_c: float | None = Field(
        default=None, description="Largest change of the focuser temperature since the last focus."
    )
    time_lost_s: float | None = Field(
        default=None,
        description=(
            "Time between its exposures not spent on another observation. For a night, all the time from its "
            "first to its last picture that was not spent on a picture that is kept."
        ),
    )
    notes: list[str] = Field(default_factory=list, description="Remarks, one sentence or two each.")

    def _lines(self) -> list[str]:
        """Write each value on a line, the headline first.

        Returns
        -------
        lines : `list` [`str`]
            The lines.
        """

        def line(label: str, value: float | None, text: str) -> str:
            """Write one value, or say that it was not measured.

            Returns
            -------
            line : `str`
                The name and the value.
            """
            return f"{label:<{_LABEL_WIDTH}}{'not measured' if value is None else text}"

        def number(value: float | None, form: str) -> str:
            """Write a number, or nothing when there is none.

            Returns
            -------
            text : `str`
                The number.
            """
            return "" if value is None else format(value, form)

        rms = self.guiding_rms_arcsec
        lost_minutes = None if self.time_lost_s is None else self.time_lost_s / 60.0
        return [
            line("Guiding error", rms, f"{number(rms, '.2f')} arcsec per axis   (look at this first)"),
            "",
            line(
                "  Guide star lost",
                self.guiding_lost_fraction,
                f"{number(self.guiding_lost_fraction, '.1%')} of the guide frames",
            ),
            line(
                "  Pointing error",
                self.pointing_error_arcsec,
                f"{number(self.pointing_error_arcsec, '.0f')} arcsec",
            ),
            line(
                "  Tracking drift",
                self.tracking_drift_arcsec_per_min,
                f"{number(self.tracking_drift_arcsec_per_min, '.2f')} arcsec per minute",
            ),
            line("  Focus change", self.focus_change_c, f"{number(self.focus_change_c, '.1f')} C"),
            line("  Time lost", lost_minutes, f"{number(lost_minutes, '.0f')} min"),
        ]

    def __str__(self) -> str:
        """Write the values as a short table, then the notes.

        Returns
        -------
        text : `str`
            The table.
        """
        return "\n".join([*self._lines(), *(f"  {note}" for note in self.notes)])


class GuidingRun(BaseModel):
    """One stretch of guiding, with its error and the guider's settings."""

    id: str = Field(description="The guide log's file name and the run's place in it.")
    started_at: datetime
    ended_at: datetime | None = Field(
        default=None, description="`None` when the log stops before the run ends."
    )
    guiding_rms_arcsec: float | None = Field(
        default=None, description="Typical guiding error for each axis. `None` for a very short run."
    )
    guiding_lost_fraction: float | None = Field(
        default=None, description="Share of the guide frames that were lost, from 0 to 1."
    )
    net_dec_correction_arcsec_per_min: float | None = Field(
        default=None, description="How far the guider moved the mount north each minute, on average."
    )
    altitude_deg: float | None = Field(default=None, description="Altitude when the run began.")
    azimuth_deg: float | None = Field(default=None, description="Azimuth when the run began.")
    declination_deg: float | None = Field(default=None, description="Declination when the run began.")
    pier_side: str | None = Field(default=None, description="``East`` or ``West``.")
    written_by_ekos: bool = Field(description="True for the Ekos guider, false for PHD2.")
    guide_exposure_s: float | None = None
    pixel_scale_arcsec_per_px: float | None = Field(default=None, description="Of the guide camera.")
    focal_length_mm: float | None = Field(default=None, description="Of the guide scope.")
    ra_rate_arcsec_per_s: float | None = Field(
        default=None, description="Calibrated guide speed in right ascension."
    )
    dec_rate_arcsec_per_s: float | None = Field(
        default=None, description="Calibrated guide speed in declination."
    )
    ra_algorithm: str | None = None
    dec_algorithm: str | None = None
    ra_aggressiveness: float | None = Field(
        default=None, description="Share of each error that is corrected, from 0 to 1."
    )
    dec_aggressiveness: float | None = Field(
        default=None, description="Share of each error that is corrected, from 0 to 1."
    )
    ra_hysteresis: float | None = Field(default=None, description="Weight of the previous correction.")
    dec_hysteresis: float | None = Field(default=None, description="Weight of the previous correction.")
    ra_minimum_move_px: float | None = Field(default=None, description="Smallest error that is corrected.")
    dec_minimum_move_px: float | None = Field(default=None, description="Smallest error that is corrected.")
    maximum_ra_duration_ms: float | None = Field(default=None, description="Longest correction pulse.")
    maximum_dec_duration_ms: float | None = Field(default=None, description="Longest correction pulse.")


class HealthEvent(BaseModel):
    """Something that went wrong on the telescope computer during a night."""

    time: datetime = Field(description="When it happened.")
    kind: Literal["low_voltage", "device_lost", "computer_restart", "kstars_restart", "phd2_restart"] = Field(
        description="What happened."
    )
    device: str | None = Field(
        default=None, description="For a lost device, which one, such as ``Guide camera``."
    )


class NightHealth(BaseModel):
    """How the telescope computer and its power did during a night."""

    lowest_voltage_v: float | None = Field(
        default=None, description="Lowest supply voltage the power box read, in volts."
    )
    energy_used_wh: float | None = Field(
        default=None, description="Energy the power box gave out between its first and last reading."
    )
    highest_temperature_c: float | None = Field(
        default=None, description="Highest temperature of the telescope computer's processor."
    )
    events: list[HealthEvent] | None = Field(
        default=None,
        description="What went wrong, oldest first. `None` when the computer's log was not read.",
    )


class NightPerformance(ObservationPerformance):
    """How the equipment did over one observing night.

    It has every field of `ObservationPerformance`, for the whole night. The
    frames counted are those of the default equipment.
    """

    night: str = Field(description="The local date on which the night began, ``YYYY-MM-DD``.")
    configuration_id: str | None = Field(
        default=None,
        description="The equipment that took the frames. `None` when the default equipment took none.",
    )
    target_ids: list[str] = Field(default_factory=list, description="The targets it photographed.")
    guiding_excursions: int | None = Field(
        default=None, description="Guide frames with an error too large to be normal, such as a wrong star."
    )
    polar_alignment_error_arcmin: float | None = Field(
        default=None, description="From the last polar alignment run of the night."
    )
    guiding_runs: list[GuidingRun] = Field(default_factory=list, description="Oldest first.")
    alignments: list[Alignment] = Field(
        default_factory=list, description="How each target was pointed at and tracked."
    )
    pointing_model: PointingModel | None = Field(
        default=None,
        description="How the mount's pointing is off over the sky. `None` with too few plate solves.",
    )
    health: NightHealth | None = Field(
        default=None,
        description="How the telescope computer and its power did. `None` when nothing was read from it.",
    )

    def __str__(self) -> str:
        """Write the night's values as a short table, then the notes.

        Returns
        -------
        text : `str`
            The table.
        """
        polar = self.polar_alignment_error_arcmin
        jumps = "not measured" if self.guiding_excursions is None else str(self.guiding_excursions)
        return "\n".join([
            f"Night of {self.night}",
            *self._lines(),
            f"{'  Guiding jumps':<{_LABEL_WIDTH}}{jumps}",
            f"{'  Polar alignment':<{_LABEL_WIDTH}}"
            + ("not measured" if polar is None else f"{polar:.1f} arcmin off"),
            f"{'  Guiding runs':<{_LABEL_WIDTH}}{len(self.guiding_runs)}",
            f"{'  Targets':<{_LABEL_WIDTH}}{', '.join(self.target_ids) or 'none'}",
            *(f"  {note}" for note in self.notes),
        ])
