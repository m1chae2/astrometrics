"""Purpose: What `observatory.get_status` answers.

Description: `ObservatoryStatus` has one field for each part of the
observatory: the night in progress, the mount, the imaging camera, the
guider, the safety rules, the equipment and the observatory computer, and
the raw values of every device. A part that was not asked for is `None`.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import Camera, GuideScope, Telescope
from wayfindinglib.models.equipment_and_site.enclosure import Enclosure, EnclosureState
from wayfindinglib.models.equipment_and_site.focus_model import FocusModel
from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
from wayfindinglib.models.policy.commissioning import CommissioningRun
from wayfindinglib.models.policy.delegation import DelegationPolicy
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyRuleSet
from wayfindinglib.models.session.live_session_status import LiveSessionStatus
from wayfindinglib.models.session.night_session import NightSessionState
from wayfindinglib.models.session.telemetry import (
    GuidingSpectrumAnalysis,
    LiveGuidingStatus,
    PolarAlignmentStatus,
)


class MountControlStatus(BaseModel):
    """The mount's position, tracking and connection, read now.

    Right ascension and declination
    are ICRS (J2000), like catalog stars and plate solutions: the mount's
    own current-epoch (JNow) reading is converted. A position or angle the
    mount does not know yet is `None`. Text for display is made by the
    client. The names in quotes are the keys of the reply on the wire.
    """

    model_config = ConfigDict(populate_by_name=True, frozen=True)

    ra_deg: float | None = Field(default=None, alias="raDeg", description="Right ascension in degrees.")
    dec_deg: float | None = Field(default=None, alias="decDeg", description="Declination in degrees.")
    altitude_deg: float | None = Field(
        default=None, alias="altitudeDeg", description="Altitude above the horizon in degrees."
    )
    azimuth_deg: float | None = Field(default=None, alias="azimuthDeg", description="Azimuth in degrees.")
    temperature: str = Field(default="-", description="Ambient temperature the equipment reports, or a dash.")
    humidity: str = Field(default="-", description="Ambient humidity the equipment reports, or a dash.")
    tracking_status: str = Field(
        alias="trackingStatus",
        description=(
            'Such as "Tracking", "Slewing", "Idle", "Parking", "Parked" or "Parked elsewhere": the mount '
            "says it is parked, but its motors stand away from the park position. A mount whose position "
            'cannot be checked (no motor step counts) reads "Parked" when it says so.'
        ),
    )
    connection_status: str = Field(default="Disconnected", alias="connectionStatus")
    target_name: str | None = Field(
        default=None, alias="targetName", description="The target the mount reports."
    )
    pier_side: str | None = Field(
        default=None, alias="pierSide", description="``EAST`` or ``WEST``, or `None` if not reported."
    )
    track_mode: str | None = Field(
        default=None, alias="trackMode", description="The tracking rate, such as ``SIDEREAL``."
    )
    polar_alignment: PolarAlignmentStatus | None = Field(
        default=None,
        alias="polarAlignment",
        description="The polar alignment being measured now, or else the last one stored.",
    )
    last_alignment_at: datetime | None = Field(
        default=None,
        alias="lastAlignmentAt",
        description="When the newest stored alignment was made, by this app or by another program.",
    )


class ImagingStatus(BaseModel):
    """The main camera, filter wheel and focuser, and the saved focus model."""

    model_config = ConfigDict(populate_by_name=True)

    filter_names: list[str] | None = Field(
        default=None,
        description="Filter wheel slot names, in order; those last read when the wheel cannot be read.",
    )
    current_filter: str | None = Field(default=None, description="The filter in the beam now.")
    focuser_position: int | None = Field(default=None, description="Focuser position in steps.")
    temperature_change_since_focus_c: float | None = Field(
        default=None,
        description=(
            "The focuser temperature now minus the one at the last autofocus that worked, in degrees "
            "Celsius. `None` when unknown."
        ),
    )
    camera_temperature: str | None = Field(
        default=None, description='The sensor temperature, such as "-10.0°C", or a dash if unknown.'
    )
    camera_status: str | None = Field(default=None, description='What the camera is doing, such as "Idle".')
    focus_model: FocusModel | None = Field(
        default=None, description="Saved focus model for the active telescope and camera."
    )
    capture_running: bool | None = Field(
        default=None, description="Whether a capture run this app started is going now."
    )


class GuidingStatus(BaseModel):
    """The saved guider models for the active equipment, and live guiding."""

    model_config = ConfigDict(populate_by_name=True)

    calibration: GuiderCalibration | None = Field(
        default=None, description="Saved guider calibration for the active telescope and camera."
    )
    spectrum_analysis: GuidingSpectrumAnalysis | None = Field(
        default=None, description="Saved periodic error and backlash model of the active mount."
    )
    plate_scale_arcsec_per_px: float | None = Field(
        default=None, description="Guide camera plate scale in arcseconds per pixel."
    )
    live: LiveGuidingStatus | None = Field(
        default=None, description="The guiding going on now, with its RMS error and newest samples."
    )


class SafetyStatus(BaseModel):
    """The weather verdict, the enclosure and who may command the hardware."""

    model_config = ConfigDict(populate_by_name=True)

    rule_set: SafetyRuleSet | None = Field(default=None, description="Saved safety rules.")
    assessment: SafetyAssessment | None = Field(
        default=None, description="Verdict from a fresh weather reading."
    )
    enclosure: Enclosure | None = Field(default=None, description="The configured enclosure.")
    enclosure_state: EnclosureState | None = Field(
        default=None, description="The enclosure's live motion state."
    )
    delegation_policy: DelegationPolicy | None = Field(
        default=None, description="Which capabilities this app may command."
    )


class EquipmentStatus(BaseModel):
    """The equipment profile, the site and the device connections."""

    model_config = ConfigDict(populate_by_name=True)

    telescope: Telescope | None = Field(default=None, description="The active telescope.")
    camera: Camera | None = Field(default=None, description="The active main camera.")
    guide_scope: GuideScope | None = Field(default=None, description="The active guide scope.")
    guide_camera: Camera | None = Field(default=None, description="The active guide camera.")
    camera_profiles: list[dict[str, Any]] | None = Field(
        default=None, description="Every camera profile in the configuration."
    )
    configuration: dict[str, Any] | None = Field(
        default=None, description="The active telescope and camera pairing with its field of view."
    )
    observer_location: dict[str, float] | None = Field(
        default=None, description="Latitude, longitude and elevation of the observatory."
    )
    commissioning_runs: list[CommissioningRun] | None = Field(
        default=None, description="Every recorded commissioning drill."
    )
    indi_devices: list[str] | None = Field(default=None, description="Connected INDI device names.")


class RemoteStatus(BaseModel):
    """Whether the observatory computer can be reached."""

    model_config = ConfigDict(frozen=True)

    reachable: bool = Field(description="Whether the computer answers.")
    reason: str = Field(default="", description="Why it cannot be reached. Empty when it can.")
    clock_difference_s: float | None = Field(
        default=None,
        description="The telescope computer's clock minus this computer's, in seconds. `None` when it "
        "cannot be read. That computer says its time to the whole second.",
    )


class ObservatoryStatus(BaseModel):
    """What is happening now. A part not asked for is `None`."""

    model_config = ConfigDict(populate_by_name=True)

    run: LiveSessionStatus | None = Field(
        default=None,
        description="The night in progress, from the newest log copied here. `None` without a log.",
    )
    mount: MountControlStatus | None = Field(default=None, description="Position, tracking and alignment.")
    imaging: ImagingStatus | None = Field(default=None, description="Main camera, filter wheel and focuser.")
    guiding: GuidingStatus | None = Field(default=None, description="The guiding now and the saved models.")
    safety: SafetyStatus | None = Field(default=None, description="Who may command, and the weather verdict.")
    equipment: EquipmentStatus | None = Field(default=None, description="The equipment in use and the site.")
    remote: RemoteStatus | None = Field(default=None, description="Whether the observatory computer answers.")
    session: NightSessionState | None = Field(
        default=None, description="The night that the telescope runs by itself."
    )
    device_properties: dict[str, dict[str, Any]] | None = Field(
        default=None, description="Device name to every raw INDI value of it. Only when asked for by name."
    )
