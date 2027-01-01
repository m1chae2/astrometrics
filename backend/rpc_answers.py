"""Purpose: The answers that the backend puts together itself.

Description: An RPC method answers in one of two ways.

* It passes on what a library method returned. Its answer is then described by
  that method, with `FromLibrary` in the handler's return type. The libraries
  decide what their results hold, so nothing is written down twice.
* It puts an answer together from several sources. Such an answer is a class
  in this module, or a model beside the service that fills it. Each class is a
  `TypedDict`: the service returns a plain dictionary, and the type checker
  compares its keys with the class.

The code generator writes the TypeScript types from both. The text below a
field is its comment there.
"""

from dataclasses import dataclass
from typing import Annotated, Any, Literal, NotRequired, TypedDict


@dataclass(frozen=True)
class FromLibrary:
    """Say that a value is what a library method returns.

    It stands in an ``Annotated[Any, FromLibrary(...)]`` type. The classes of
    the libraries' results are private, so the backend names the method
    instead of the class.

    Attributes
    ----------
    path : `str`
        The method, such as ``wayfinder.observatory.performance.get``.
    part : `str`
        The dotted name of the part of the result that is meant. ``*`` stands
        for one item of a list. Empty for all of it.
    also : `str`
        The name of a backend model whose fields are added to the value.
    without : `tuple` [`str`]
        Fields of the value that are not sent.
    """

    path: str
    part: str = ""
    also: str = ""
    without: tuple[str, ...] = ()


SkySourceAnswer = Annotated[Any, FromLibrary("wayfinder.planner.catalogs.query_sources", "sources.*")]
"""A star or target placed on the sky map."""

VisibilityAnswer = Annotated[Any, FromLibrary("wayfinder.planner.sky.get_visibility", "objects.*")]
"""Where an object is in the sky, and how its time lies in the night."""


NightAnswer = Annotated[Any, FromLibrary("wayfinder.observatory.performance.get", also="GuidingVerdict")]
"""How the equipment did on one night, and whether the guiding was good."""

NightAlignmentAnswer = Annotated[Any, FromLibrary("wayfinder.observatory.performance.get", "alignments.*")]
"""How the telescope was centered on one target."""

LimitsAnswer = Annotated[Any, FromLibrary("wayfinder.observatory.performance.get_limits")]
"""What the equipment normally manages."""

LiveGuidingAnswer = Annotated[Any, FromLibrary("wayfinder.observatory.get_status", "guiding.live")]
"""The guiding going on now."""

SafetyAnswer = Annotated[Any, FromLibrary("wayfinder.observatory.get_status", "safety")]
"""Who is in control of the equipment."""

HorizonZoneAnswer = Annotated[
    Any, FromLibrary("wayfinder.observatory.equipment.get_settings", "horizon_zones.*")
]
"""A blocked part of the sky, such as a tree line."""

BlinkPairAnswer = Annotated[Any, FromLibrary("astrometrics.visualization.get_blink_partner")]
"""A typical frame, and a star to compare."""

FrameStatusesAnswer = Annotated[
    Any, FromLibrary("astrometrics.targets.frames.get_statuses", also="LiveFrameChecks")
]
"""The state of each frame of a target, and what the live check found."""

StarProfileAnswer = Annotated[Any, FromLibrary("astrometrics.visualization.measure_star")]
"""The measured shape of a star."""

FoundStarsAnswer = Annotated[Any, FromLibrary("astrometrics.visualization.find_stars")]
"""The stars found in a picture."""

SensorNoiseAnswer = Annotated[Any, FromLibrary("astrometrics.calibration.measure_sensor_noise")]
"""The measured gain and read noise of a camera setting."""


# -- System, settings and the app's own state ---------------------------------


class ResourceUse(TypedDict):
    """How much of the computer the app uses."""

    system_ram_usage_percent: float
    vram_status: str


class IndiConnection(TypedDict):
    """Whether the telescope's device server is connected."""

    status: str
    devices: list[str]


class HealthData(TypedDict):
    """What a health check found."""

    resources: ResourceUse
    indi: IndiConnection


class SystemHealthAnswer(TypedDict):
    """The answer of a health check."""

    status: str
    data: HealthData


class CanLocate(TypedDict):
    """Whether this computer can be asked where it is."""

    available: bool
    reason: Literal["offline", "no_service"] | None


class Located(TypedDict):
    """Where this computer is, when that was found."""

    found: bool
    latitude: NotRequired[float]
    longitude: NotRequired[float]
    elevation: NotRequired[float]


class StaticMount(TypedDict):
    """A folder the backend serves, and its URL."""

    root: str
    url_prefix: str


class OutsideProgram(TypedDict):
    """A program the app starts, such as Siril, and whether it is there."""

    name: str
    path: str
    is_found: bool
    purpose: str
    download_url: str


class DocumentationTopic(TypedDict):
    """One page of the documentation."""

    id: str
    title: str
    content: str


class WindowPicture(TypedDict):
    """A saved picture of the app's window."""

    path: str
    width: int
    height: int


class HandoffState(TypedDict):
    """The workspace state that follows the user between devices."""

    active_mode: str
    selected_target: str | None
    planning_time: str | None
    """The moment the planning screens work at, in ISO 8601 with a UTC
    offset. Null for Now."""
    coordinates: dict[str, Any]
    telemetry: dict[str, Any]
    origin_device: str
    updated_at: float


class NamedTarget(TypedDict):
    """The selected target."""

    id: str
    name: str


class SelectedStarAnswer(TypedDict):
    """The selected star."""

    id: str | None
    name: str | None
    library_id: str | None
    ra: float | None
    dec: float | None


class SelectedStarOnPicture(SelectedStarAnswer):
    """The selected star, with its place on the picture shown."""

    x: float | None
    """Pixels from 1, on the picture shown."""
    y: float | None


class AppSelectionAnswer(TypedDict):
    """What the user has selected in the app."""

    view: str | None
    target: NamedTarget | None
    star: SelectedStarAnswer | None


class ImageSelection(TypedDict):
    """What is picked in Image Processing."""

    target: str | None
    path: str | None
    kind: Literal["stack", "frame"] | None
    star: SelectedStarOnPicture | None
    set_at: str | None


class ComputerSetup(TypedDict):
    """The step of the telescope computer's setup that needs your password."""

    command: str | None
    """The line to run in a terminal, or null when no step is missing."""
    can_open_terminal: bool
    """Whether the app can open a terminal with it on this computer."""


class PhoneAccess(TypedDict):
    """What a phone needs to connect."""

    key: str | None
    """The phone key in groups of letters, or null when there is none."""
    host_name: str
    address: str | None
    port: int


# -- Observatory --------------------------------------------------------------


class SkylinePlace(TypedDict):
    """A spot of the sky as the skyline scan names it."""

    azimuth_deg: float
    height_deg: float


class SkylineSpot(SkylinePlace):
    """A spot the skyline scan has saved."""

    state: Literal["clear", "thin", "blocked", "not_measured"]
    """``thin`` is sky seen through twigs."""
    doubtful: bool
    """The pictures did not agree well enough to be sure."""


class SkyCell(SkylinePlace):
    """What is known of one patch of sky, around the point it names."""

    state: Literal["clear", "thin", "blocked", "unknown", "below_limit"]
    """``thin`` is sky seen through twigs; ``below_limit`` is sky wholly under
    the telescope's minimum altitude."""
    loss: float | None
    """The share of the light lost, from 0 to 1, or null when not measured."""
    doubtful: bool
    """The scan was not sure, or pictures were taken where it saw blocked."""
    source: Literal["measured", "zone", "below_blocked", "above_clear", "picture", "limit", "none"]
    """What the state comes from."""
    assumed: bool
    """Nobody measured it: a rule or a picture decided the state."""


class SkylineMapAnswer(TypedDict):
    """The sky that trees and houses leave open, and the skyline scan."""

    version: str
    """Changes when the rest does; empty when there is nothing to draw."""
    scanning: bool
    """Whether a scan is writing the map now."""
    azimuth_step_deg: float
    """How wide a spot or cell is."""
    height_step_deg: float
    """How tall a spot or cell is."""
    cells: list[SkyCell]
    """The whole sky above the horizon; empty when there is no skyline."""
    min_altitude_deg: float
    """The lowest altitude the telescope points at; 0 with no limit."""
    spots: list[SkylineSpot]
    """What the newest scan has saved, spot by spot."""
    planned: list[SkylinePlace]
    """Spots a running scan has still to look at."""
    current: SkylinePlace | None
    """The spot a running scan is looking at, or null."""


class HorizonZonesChange(TypedDict):
    """What a change of the keep-out zones did."""

    zones: list[HorizonZoneAnswer]
    """The zones as saved now."""
    previous: list[HorizonZoneAnswer]
    """The zones before the change."""
    backup: str | None
    """The file that holds the previous zones, or null when there were none."""


class UnaskedStop(TypedDict):
    """A stop of the tracking that nobody asked for."""

    kind: str
    at_unix_ms: int


class TelescopeStatus(TypedDict):
    """What the telescope reports now. The values are texts to show."""

    ra: str
    dec: str
    altitude: str
    azimuth: str
    temperature: NotRequired[str | None]
    humidity: NotRequired[str | None]
    tracking_status: str
    connection_status: str
    track_mode: NotRequired[str | None]
    pier_side: NotRequired[str | None]
    target_name: NotRequired[str | None]
    camera_status: NotRequired[str | None]
    camera_temperature: NotRequired[str | None]
    filter: NotRequired[str | None]
    focuser_position: NotRequired[int | None]
    temperature_change_since_focus_c: NotRequired[float | None]
    """How much the temperature changed since the last autofocus."""
    refocus_limit_c: NotRequired[float | None]
    """The change after which the telescope focuses again."""
    guiding_history: NotRequired[list[Any]]
    guiding_state: NotRequired[str | None]
    guiding_start_refusal: NotRequired[str | None]
    """Why guiding cannot be started now."""
    guiding_rms_total: NotRequired[float | None]
    guiding_limit_arcsec: NotRequired[float | None]
    guiding_level: NotRequired[Literal["good", "high"] | None]
    alignment_active: NotRequired[bool | None]
    alignment_attempts: NotRequired[list[Any]]
    polar_alignment: NotRequired[dict[str, Any] | None]
    frame_copy: NotRequired[dict[str, Any] | None]
    """The frames being copied and measured now."""
    unasked_stop: NotRequired[UnaskedStop | None]
    """A stop of the tracking that nobody asked for."""
    connection_note: NotRequired[str | None]
    """Words to show in place of "Not connected", such as "Connecting"."""
    guiding_note: NotRequired[str | None]
    """Words to show where there is no guiding error."""


class TelescopeSync(TypedDict):
    """Whether a copy of frames from the telescope was started."""

    started: bool
    target_id: str
    reason: NotRequired[str]
    dry_run: NotRequired[bool]
    plan: NotRequired[dict[str, Any]]


class LogSync(TypedDict):
    """What a copy of the telescope's logs brought."""

    status: str
    guide_logs_downloaded: NotRequired[int]
    guiding_samples_ingested: NotRequired[int]
    fits_solves_recorded: NotRequired[int]
    message: NotRequired[str]
    plan: NotRequired[dict[str, Any]]


class CameraNoiseNumber(TypedDict):
    """A gain or a read noise, and where it came from."""

    value: float
    status: str
    kind: str
    source: str


class CameraNoise(TypedDict):
    """The gain and read noise recorded for one camera setting."""

    camera_name: str
    gain: Any
    offset: Any
    binning: str
    temperature_c: float | None
    gain_e_per_adu: CameraNoiseNumber | None
    read_noise: CameraNoiseNumber | None
    status: Literal["measured", "partly_measured", "design_estimate"]


class CameraSensor(TypedDict):
    """A camera's sensor."""

    name: str
    pixel_size_um: float
    sensor_width_px: int
    sensor_height_px: int


class EquipmentCameraProfile(CameraSensor):
    """A configured camera, with what is known about its noise."""

    aliases: list[str]
    """Other spellings of the name, such as the one in its headers."""
    sensor_noise: list[CameraNoise]
    """Empty when none is recorded."""


class TelescopeOptics(TypedDict):
    """A telescope's optics."""

    name: str
    focal_length_mm: float
    focal_ratio: float


class EquipmentConfigurationResult(TypedDict):
    """What the active telescope and camera can see."""

    telescope: TelescopeOptics
    camera: CameraSensor
    plate_scale_arcsec_per_px: float
    fov_width_deg: float
    fov_height_deg: float


class ObservatoryConfigurationChoice(TypedDict):
    """One stored observatory configuration."""

    id: str
    name: str
    camera: str
    telescope: str
    focal_length_mm: int


class ObservatoryConfigurationChoices(TypedDict):
    """The stored observatory configurations."""

    default_id: str | None
    configurations: list[ObservatoryConfigurationChoice]


class SafetyModeResult(TypedDict):
    """Which capabilities changed hands, and why others did not."""

    applied: dict[str, str]
    rejected: dict[str, str]


class SourceCommands(TypedDict):
    """What the app may command on a simulator."""

    allowed: list[str]
    off: dict[str, str]
    error: str | None


class SimulatorSetup(TypedDict):
    """How far the setup of the simulator is."""

    state: Literal["unavailable", "offered", "running", "restart", "failed", "done"]
    """``unavailable``: this start of the app has no setup to run. ``restart``:
    Windows must restart, and the setup must then be started again."""
    text: str
    """The step that runs with an estimate in percent, or why it failed."""


class ObservatorySourceState(TypedDict):
    """Which telescope the backend runs with, real or simulated."""

    source: str
    chosen: str
    """The saved choice. It differs from `source` until the restart."""
    label: str
    """The text of the status chip, or an empty text for the real telescope."""
    restart_pending: bool
    starting: bool
    step: str
    ready: bool
    running: bool
    error: str | None
    missing_programs: list[str]
    notes: list[str]
    available: bool
    unavailable_reason: str
    library_copy: dict[str, Any]
    failed: bool
    reason: str
    commands: SourceCommands | None
    setup: SimulatorSetup
    launch: dict[str, Any] | None


class SourceChange(TypedDict):
    """The answer to a change of the observatory source."""

    restarting: bool
    source: str


class ObserverLocation(TypedDict):
    """Where the observatory is."""

    latitude: float
    longitude: float
    elevation: float


# -- Jobs that bring in, stack and analyze frames -----------------------------


class StartedJob(TypedDict):
    """The id of a job that was started."""

    job_id: str


class IngestionProgress(TypedDict):
    """How far a copy of frames is."""

    status: str
    progress: str
    logs: list[str]


class RemoteFolders(TypedDict):
    """The target folders on the telescope computer."""

    folders: list[str]
    reachable: bool


class RemoteFolderCount(TypedDict):
    """How many files a folder on the telescope computer holds."""

    file_count: int
    resolved_folder: str
    reachable: bool


class RemoteFiles(TypedDict):
    """The files of a folder on the telescope computer."""

    files: list[str]
    resolved_folder: str
    reachable: bool


class StackingStart(TypedDict):
    """The answer to a request to stack."""

    status: Literal["started", "already_running"]
    job_id: str
    expected_output: str
    log_file: str
    spectra_job_id: NotRequired[str]
    """The job of the spectra, when the Luminance is stacked first in
    ``job_id``."""


class CancelProcessingResult(TypedDict):
    """The answer to a request to stop a stacking job."""

    status: Literal["cancelled", "other_process", "none"]
    message: str | None
    """Why the job was not stopped; null when it was."""


class IsProcessing(TypedDict):
    """Whether a target is being stacked."""

    processing: bool


class AnalysisStart(TypedDict):
    """The answer to a request to analyze."""

    status: Literal["started", "already_running"]
    job_id: str
    log_file: str | None
    stages: list[str] | None
    configuration: NotRequired[str]


class AnalysisProgress(TypedDict):
    """How far an analysis is."""

    current: int
    total: int


class AnalysisResult(TypedDict):
    """The newest analysis of a target, or how it is going."""

    status: str
    job_id: NotRequired[str]
    progress: NotRequired[AnalysisProgress]
    error: NotRequired[str | None]
    target_id: NotRequired[str]
    message: NotRequired[str]
    stages_run: NotRequired[list[str]]
    stages_skipped: NotRequired[dict[str, str]]
    """The stages left out, each with why."""


class CancelAnalysisResult(TypedDict):
    """The answer to a request to stop an analysis."""

    cancelled: bool
    own_process: bool
    reason: str | None
    """Why the job was not stopped; null when it was."""


class NamingStart(TypedDict):
    """The answer to a request to name the stars of a stack."""

    status: Literal["started", "already_running"]
    job_id: str


# -- Targets and stars --------------------------------------------------------


class SunPlace(TypedDict):
    """Where the Sun stands against the stars at one moment."""

    at_unix_ms: int
    ra_deg: float
    """Right ascension as a catalog gives a star's (J2000), in degrees."""
    dec_deg: float


class ListedTarget(TypedDict):
    """A target's id and the files of its stacks."""

    id: str
    stacks: list[str]


class RestoredFrames(TypedDict):
    """The frames that were put back into their target."""

    restored: list[str]


class TargetCameraSummary(TypedDict):
    """A configured camera, and how many targets have light frames from it."""

    name: str
    target_count: int


class TargetCameraFrames(TypedDict):
    """A target's light frames from one camera."""

    frame_count: int
    last_frame_time: float | None


class TargetCameras(TypedDict):
    """The cameras that took a target's light frames."""

    last_frame_time: float | None
    cameras: dict[str, TargetCameraFrames]


class TargetCameraIndex(TypedDict):
    """What the target list filters and sorts on."""

    cameras: list[TargetCameraSummary]
    targets: dict[str, TargetCameras]


class HeaderCard(TypedDict):
    """One card of a FITS header."""

    key: str
    value: str
    comment: str


class FrameHeaderAnswer(TypedDict):
    """A frame's header, and the turn that shows the frame like the stack."""

    entries: list[HeaderCard]
    display_turn: int
    """The quarter turn (0, 90, 180 or 270 degrees, clockwise)."""


class PlacedTarget(TypedDict):
    """A target on the sky map, with the shape to draw."""

    id: str
    ra: float
    dec: float
    name: str
    common_name: str
    type: str
    stacked_image: NotRequired[str | None]
    major_axis_arcmin: NotRequired[float | None]
    """The object's length, from the catalog of its shape."""
    minor_axis_arcmin: NotRequired[float | None]
    """The object's width. Missing for an object to draw as a circle."""
    position_angle_deg: NotRequired[float | None]
    """The direction of the major axis, from north toward east."""


class DeepCatalogStatus(TypedDict):
    """How much of the downloaded deep-star catalog is installed."""

    installed: bool
    complete: bool
    star_count: int
    pixels_downloaded: int
    pixels_total: int | None
    healpix_level: int | None
    magnitude_limit: float | None
    size_megabytes: float
    install_command: str
    """The command that downloads the catalog."""


class StackSkyPicture(TypedDict):
    """A target's stack picture, and where it lies on the sky."""

    target_id: str
    picture_path: str
    picture_version: str
    """Changes when the picture file is made again."""
    width: int
    height: int
    grid_size: int
    """Points along each side of the grid, edges included."""
    grid: list[tuple[float, float]]


class AddedFrame(TypedDict):
    """The frame that was added to a target."""

    status: str
    frame: Any


class SentPicture(TypedDict):
    """How a picture was sent to the phone."""

    path: str
    method: str
    device: NotRequired[str]


class StarData(TypedDict):
    """How many stars a target has, and what data they have."""

    has_spectra: bool
    has_photometry: bool
    star_count: int


class OverlayStars(TypedDict):
    """The stars to draw on an image."""

    stars: list[Annotated[Any, FromLibrary("astrometrics.visualization.get_star_overlay", "stars.*")]]
    reason: str | None
    """Why there are none."""


class CatalogSourcesResult(TypedDict):
    """The stars that online catalogs know in a region."""

    sources: list[SkySourceAnswer]
    stars_truncated: bool
    failed_catalogs: list[str]
    """The catalogs that could not answer; empty when all did."""


class ConstellationLineSegment(TypedDict):
    """One line of a constellation's figure, in degrees."""

    constellation: str
    ra1: float
    dec1: float
    ra2: float
    dec2: float


class PlanetariumCounts(TypedDict):
    """The numbers on the Planetarium's chips."""

    measured: int
    """Stars with photometry or a spectrum."""
    variable: int
    """Stars whose period or dip search found something."""
    emission: int
    """Emission-line stars."""
    detected_stars: int
    """Distinct stars the image stacks detected."""
    galaxies: int
    """Distinct galaxies the image stacks show."""
    classes: dict[str, int]
    """Stars of each measured class, by its letter."""
    lines: dict[str, int]
    """Stars that show each spectral line, by the line's name."""


class DetectedFieldObject(TypedDict):
    """A galaxy, nebula or group that image stacks show."""

    name: str
    simbad_id: str
    kind: Literal["galaxy", "nebula", "group"]
    """The members of a group are named, not listed as objects of their own."""
    ra: float
    dec: float
    major_axis_arcmin: float
    minor_axis_arcmin: float
    position_angle_deg: float | None
    """Degrees east of north, or null when it could not be found."""
    shape_assumed: bool
    """True when the catalog gave no shape, so the outline is a circle."""
    members: list[str]
    seen_in: list[str]
    """The ids of the targets whose image stacks show the object."""


class FrameGroup(TypedDict):
    """Light frames with the same settings, and their calibration."""

    filter: str
    gain: Any
    offset: Any
    exposure_s: float
    count: int
    darks: str
    camera: str | None
    focal_length_mm: float | None
    dark_match: dict[str, Any]
    flat_match: dict[str, Any]
    bias_match: dict[str, Any]
    binning: str | None


class StackWithoutObjects(TypedDict):
    """A stack made before the search for objects existed."""

    target_id: str
    stack: str


class DetectedFieldObjectsAnswer(TypedDict):
    """Everything the image stacks show besides stars."""

    objects: list[DetectedFieldObject]
    galaxy_count: int
    group_count: int
    nebula_count: int
    stacks_without_objects: list[StackWithoutObjects]


class FilteredStarRow(TypedDict):
    """A star that matches the filter chips."""

    id: str
    name: str
    ra: float | None
    dec: float | None
    magnitude: float | None
    has_catalog_magnitude: NotRequired[bool]
    """True when `magnitude` is a real catalog magnitude."""
    spectral_type: str
    """The class letter our own spectrum gave, empty when none."""
    has_spectra: bool
    has_photometry: bool
    target_ids: NotRequired[list[str]]
    class_probability: float | None
    """How likely the measured class is right (0 to 1), or null."""
    emission: NotRequired[bool]


class FilteredStarsAnswer(TypedDict):
    """One page of the stars that match the filter chips."""

    stars: list[FilteredStarRow]
    total: int


class AstrometryOverlayStar(TypedDict):
    """A star on a stack, with its name."""

    id: str
    name: str
    x: float
    """Pixels from 1, on the stack's processed picture."""
    y: float
    match_kind: NotRequired[Literal["matched", "unmatched", "catalog_only"]]
    is_catalog_identified: NotRequired[bool]
    ra_deg: NotRequired[float | None]
    dec_deg: NotRequired[float | None]
    g_mag: NotRequired[float | None]
    gaia_source_id: NotRequired[str | None]
    name_source: NotRequired[str | None]
    library_id: NotRequired[str | None]
    has_photometry: NotRequired[bool]
    has_spectroscopy: NotRequired[bool]
    reference_width: float
    reference_height: float
    radius_px: NotRequired[float | None]


class AstrometryOverlayObject(TypedDict):
    """A galaxy, nebula or group drawn on a stack."""

    name: str
    simbad_id: str
    kind: str
    x: float
    """Pixels from 1, on the stack's processed picture."""
    y: float
    major_axis_px: float
    minor_axis_px: float
    angle_deg: float
    """The major axis in the picture, in degrees from +x toward +y."""
    ra_deg: float
    dec_deg: float
    major_axis_arcmin: float
    minor_axis_arcmin: float
    shape_assumed: bool
    members: list[str]
    reference_width: float
    reference_height: float


class StackIdentificationResult(TypedDict):
    """The names found on a stack."""

    stars: list[AstrometryOverlayStar]
    named_count: int
    photometry_count: int
    spectroscopy_count: NotRequired[int]
    objects: NotRequired[list[AstrometryOverlayObject]]
    no_plate_solution: NotRequired[bool]
    """True when the stack has no real plate solution."""
    notes: NotRequired[list[str]]


class StackIdentificationState(TypedDict):
    """The star names of a stack, and whether a job is making them."""

    running: bool
    job_id: str | None
    progress: float | None
    """Share done, 0 to 1, while running."""
    message: str | None
    error: str | None
    identification: StackIdentificationResult | None


class MappedPosition(TypedDict):
    """Where a pixel of one image is on another."""

    x: float | None
    y: float | None
    method: str
    note: str


__all__ = [
    name
    for name, value in list(globals().items())
    if isinstance(value, type) and value.__module__ == __name__
]
