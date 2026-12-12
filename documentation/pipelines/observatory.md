# Observatory: planning, control and night review

The `wayfindinglib` library plans an observing night, commands the equipment during it, and reviews it afterward. It is not one pipeline but three parts in the order of a night. The reference equipment is a ZWO ASI 533MM Pro camera, an EFW Mini filter wheel, an EAF focuser, a Sky-Watcher Star Adventurer GTI mount and an ASI120MC-S guide camera, run through KStars/Ekos and INDI (the open protocol that lets software talk to astronomy hardware).

## Inputs

- The target library and the frames stored by the science library, `astrometricslib`.
- The equipment records: telescope, cameras with their noise profiles, filters, site and calibration sets.
- Live device state from the INDI server, and guide data from PHD2 (the guiding program) when it can be reached.
- Ekos logs: the analyze log and the KStars text log, which the library reads and never changes.
- Settings, such as the delegation mode (monitor or controller) and each capability's state.

## Stages

The three parts share one set of typed models (`wayfindinglib/models/`) and one data store (`wayfindinglib/data_access/`). The work itself lives in task modules under `wayfindinglib/tasks/`, and the pure calculations live in `wayfindinglib/analytics/`.

### Planning

Planning decides what to image and when (`wayfindinglib/tasks/planning_tasks/`).

1. **Targets and catalogs.** A name is resolved to a target through the science library, which asks SIMBAD (an online astronomical database). A fresh stored answer is used without a network call. When the service cannot be reached, the last stored answer is used with a warning that gives its age.
2. **Visibility.** The library computes altitude, azimuth, transit time and the time a target sets, at one moment or across the night. Horizon zones and a minimum altitude can exclude stretches of sky.
3. **Observation packages.** A package is the plan for one target: exposure rows (frame type, filter, exposure time, count, delay), a dither setting and a framing (field center, camera rotation and mosaic panels). A package is Suggested, Planned or Complete. It is complete when enough judged frames match every light row. One counting rule decides which captured frames match, so completeness, queue progress and later suggestions agree.
4. **Observation sessions.** A session is one night's ordered queue of packages, with a checklist. Each entry starts at the soonest time or at a fixed time. Packages and sessions carry a revision, and the library refuses an edit made from an old copy.
5. **Suggestions and depth goals.** The library suggests packages from two sources: a quality rule that asks for more frames, and the ranking described under Review. A dismissed suggestion stays hidden until the evidence behind it changes.

### Control

Control commands and reads the devices (`wayfindinglib/tasks/control_tasks/`, with the queue runner in `wayfindinglib/tasks/execution_tasks/`).

1. **Safety and delegation.** In monitor mode the library only watches, which is the default while Ekos runs the night. In controller mode it may command each capability that is eligible. Every device action is checked against this policy first.
2. **Mount.** Slewing, parking, tracking and manual moves. A centering slew solves short frames by plate solving (matching the stars in an image to a catalog) and corrects the pointing until the target is on the mark. The exposure for these frames comes from the equipment: the shortest one at which enough catalog stars should be detected.
3. **Camera, filter wheel and focuser.** A capture run takes exposures, turns the wheel, and dithers (shifts the pointing slightly) between frames when asked. It can be stopped, which keeps the frames already taken. Focus models relate focuser position to temperature.
4. **Guiding.** The library reads PHD2 guide steps while PHD2 can be reached. Only when PHD2 cannot be reached does it estimate guiding from the pulses sent to the mount, and it labels the estimate. It can also run its own guide loop.
5. **Running a queue.** The runner picks the next entry whose time has come, slews, captures and saves the session. It handles a meridian flip, a lost guide star and device faults, then reconciles the finished session with the frames actually captured.
6. **Downloading frames.** Frames and logs are copied from the telescope computer into the library, by hand or automatically after each exposure.

### Review

Review judges how the night went and what to do next (`wayfindinglib/session_analysis/`, `wayfindinglib/analytics/` and `wayfindinglib/analytics/result_quality/`). Nothing it produces is stored, because a stored verdict would go stale when the equipment or a limit changed.

1. **Session analysis.** Guiding, capture and sky analyses each follow three steps: pre-processing asks whether the data is good, processing measures what it shows, and post-processing writes statements. Guiding looks at error per axis, lost frames and excursions. Capture looks at completeness, clipping and star quality. Sky looks for parts of the sky that are measurably worse. A live status call applies the same ideas to the night in progress.
2. **Equipment limits.** Limits come from the equipment, its star width and its earlier nights, never from typed constants. A night is judged only against earlier nights, so a bad night cannot raise its own limit. A limit with too little data gives no verdict.
3. **Result quality rules.** Each rule reads stored measurements, compares them with a limit and returns a statement with its evidence, its limits and a confidence. A warning covers frames already taken, a recommendation covers the next action, and a limit note states what the equipment cannot do. Missing data is reported as not enough data, never as a pass.
4. **Efficiency and noise forecast.** The library splits the loss of each frame among causes such as cloud, sky brightness and altitude. It forecasts how a stack's noise falls as frames are added, and it flags a fixed pattern, such as a flat-field residual, as the point where more frames stop helping.
5. **Ranking for tonight.** For each target above the horizon, the library predicts the fall in stack noise from one more hour, using the sky model, the Moon and the real overhead of downloads, dithers and focus runs. Imaging, photometry and spectroscopy have separate lists. A target with no measured frames is marked new and is not ranked.

## Outputs

- `ObservationPackage` and `ObservationSession`: the plans, with their revisions and queue progress (frames requested and captured, and a run state).
- Visibility reports, `TonightRanking` and depth goal status from planning.
- Status objects from control (mount, imaging, guiding, safety, equipment) and `CaptureResult` from a capture run.
- `NightQuality`, `GuidingSessionAnalysis`, `CaptureSessionAnalysis`, `SkyAnalysis`, `LiveSessionStatus` and `TargetDatasetReport` from review. Each holds statements of type `TargetStatement`.
- Equipment measurements: the mount's unguided error, the guiding spectrum, the pointing model and the focus-temperature slope.

## Quality checks

The app compares each measurement with a limit built from the equipment, and shows the finding, the measurements behind it and the limit. Each statement carries a label: Measured, Partly measured or Design estimate (shown as Tentative in the app). The status of each limit is listed on the [parameters](../api/parameters.md) page. The concept is described on [quality checks](../introduction/judging_quality.md).

## Running it

In the desktop app, the Observatory Manager holds the Session night menu, the Targets panel, Telescope Control, Manual Guide, Guiding Trends and the Calibration Library. The Observation Manager holds the Observation Packages library, the package editor, the Execution Queue and Visible Targets. Safe Mode (monitor mode) is on until Allow Telescope Commands is ticked in Settings. Stellar Analysis shows quality statements for a star. See the [user manual](../user_interface/user_guides/User_Manual.md) and the [observatory control guide](../user_interface/user_guides/Observatory_Control_and_Automation_Guide.md).

In Python:

```python
from wayfindinglib import Wayfinder

wayfinder = Wayfinder()
target = wayfinder.astrometrics.targets.resolve("M 81").target
report = wayfinder.planning.sky.get_visibility([target], include=["meridian"])
advice = wayfinder.planning.sky.get_tonight_advice()
night = wayfinder.review.guiding.get_night("2026-10-02")
```

## Related pages

- [Quality checks](../introduction/judging_quality.md)
- [Observatory control guide](../user_interface/user_guides/Observatory_Control_and_Automation_Guide.md)
- [Parameters](../api/parameters.md)
- [Stacking](stacking.md)
