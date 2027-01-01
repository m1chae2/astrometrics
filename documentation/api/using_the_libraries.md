# Using the libraries

Astrometrics offers two Python libraries. The library `astrometricslib` works with images that are already taken: it stacks frames, finds where an image points, and measures brightness and spectra. The library `wayfindinglib` plans observations and controls the telescope. This page explains installing the libraries, running the code, targets, images, stacking, plate solving, light curves and stars, spectra, night planning, results, the quality of a result, errors and the reference.

## Installing the libraries

The installed app keeps its libraries to itself, so a script needs its own copy of them. The steps are the same on Windows and Linux. Start the app once before the first script, because the app makes the settings file that both use.

1. Install [Git](https://git-scm.com/downloads) and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs Python packages, and it downloads Python 3.15 when the computer does not have it.
2. Make a folder for your scripts and add the libraries to it. The download is large, so the last command can take a few minutes.

   ```bash
   uv init --bare --python 3.15 my-astro-scripts
   cd my-astro-scripts
   uv add "astrometrics @ git+https://github.com/m1chae2/astrometrics"
   ```

3. Save a script in that folder, for example as `first.py`.

   ```python
   from astrometricslib import Astrometrics

   astrometrics = Astrometrics()
   print(astrometrics.targets.query().total)
   ```

4. Run it. It prints the number of targets in your library.

   ```bash
   uv run first.py
   ```

The script reads the same settings and the same image library as the app. To get the newest version of the libraries, run `uv sync --upgrade-package astrometrics`. Update the app at the same time, so that both have the same version.

Two parts are not included. A script cannot connect to the telescope by itself, but it can use the open app for that on a computer whose app controls the telescope (see [Working with the running app](#working-with-the-running-app)). A script also cannot extract spectra by itself. Run spectroscopy in the app, or through `app.astrometrics`.

A computer with the [source installation](../Installation.md#install) needs none of these steps, because its environment already holds the libraries.

## Running the code

Any editor works. In [VS Code](https://code.visualstudio.com/) with its Python and Jupyter extensions, open the folder of your scripts and choose the Python in its `.venv` folder.

- Start a cell with `# %%`. VS Code shows a Run Cell button above it and runs the cell in the Interactive Window, where output and plots appear beside the code. A notebook works the same way.
- In the source installation, keep a script in the `scripts/` folder, which is your own and is not part of the repository. VS Code checks the types there, so a misspelled call is marked as you type.
- In the source installation, type `astroscript` in a new file to insert a starter script. It holds the imports, the object `astrometrics` and the app connection `app`, split into cells. To follow a call into the library, run the debug setup named Debug current script.

`Astrometrics()` prints its progress on its own, so a long call shows what it is doing. Reading and computing work whether or not the desktop app is open. Changing the library or the telescope is different: see [Working with the running app](#working-with-the-running-app).

## Targets

A target is one object in the sky, together with its frames. The `Astrometrics` object groups its calls into parts such as `targets`, `stars`, `processing` and `visualization`.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()

page = astrometrics.targets.query()
print(page.total, [target.id for target in page.items])

target = astrometrics.targets.get("M 13")
```

A query returns a page with the fields `items` and `total`. A page holds at most `limit` items, so `len(page.items)` is the length of the page, and `page.total` is the number of matches in all. When a page is cut short, `page.next_offset` is the `offset` that gives the next page. The call `targets.get` returns `None` when the target does not exist. Create it with `astrometrics.targets.create("M 13")`, which also looks up its place in the sky.

A target holds its name, its place in the sky, what the catalogs say about it, its stacks and its frames. The part `catalog` is `None` when no catalog value is known, and `sky` is `None` when the position is not known.

```python
print(target.name, target.sky, target.kind, target.exposure_s)
if target.catalog is not None:
    print(target.catalog.object_type, target.catalog.major_axis)
```

## Images

Frames are the files of a target. Add new files to the library, then list them. The library measures each new frame, which takes some seconds for each. Adding files changes the library, so it needs the app closed (see [Working with the running app](#working-with-the-running-app)).

```python
astrometrics.targets.frames.add(target, ["/path/to/M_13_Light_001.fits"])
frames = astrometrics.targets.frames.query(target, filter="V")
```

A frame keeps what the camera wrote in `capture`, where the telescope pointed in `pointing`, and what was measured from the image in `quality`. A value the file does not give is `None`. The start time is in UTC.

```python
frame = frames.items[0]
print(frame.capture.started_at, frame.capture.exposure_s, frame.capture.filter)
print(frame.pointing.altitude_deg, frame.quality.star_width_px)
```

The call `visualization.plot_image` returns a Matplotlib figure, and a notebook shows it in the page.

```python
figure = astrometrics.visualization.plot_image(frames.items[0].path)
```

## Stacking

Stacking combines many frames into one image with less noise. The Stack Frames button in the app makes the same two calls. With the app open, use `app.astrometrics` for these calls (see [Working with the running app](#working-with-the-running-app)).

```python
result = astrometrics.processing.stacking.run(target)
astrometrics.processing.enhancement.run(result.stack)
print(result.stack.stacked_image)
print(result.stack.created_at, result.stack.frames_stacked, result.stack.exposure_s)
```

A stack names its equipment only by its observatory configuration, which holds the camera and the telescope.

```python
equipment = astrometrics.equipment.get(result.stack.configuration_id)
print(equipment.camera.name, equipment.telescope.name)
```

The camera also holds what is known about its sensor, in `equipment.camera.profile`: the pixel value at which it saturates, and its gain and read noise for each setting that was measured.

Pass a page from `frames.query` as the `frames` argument to stack only some frames.

## Plate solving

Plate solving finds where on the sky an image points by matching its stars against a star catalog.

```python
solution = astrometrics.processing.astrometry.solve(result.stack.stacked_image)
if solution is not None:
    print(solution.ra_deg, solution.dec_deg, solution.pixel_scale_arcsec)
```

The call returns `None` when the image has too few stars to try a solve. It raises `PlateSolveFailedError` when the star pattern does not match. To solve a whole stack and name its stars, call `astrometrics.processing.astrometry.run(stack)`, where `stack` is an entry of `target.stacks`. Every pipeline run saves its own results, unless you ask it not to (see [Trying a run without saving](#trying-a-run-without-saving)).

## Galaxies and nebulae in a stack

After astrometry has run, a stack lists the galaxies, nebulae and galaxy groups that its picture shows. Each entry has a name, a category, its sky and pixel position, its size and angle, the catalog it came from and, for a group, its members. It also says whether the shape was assumed.

```python
from astrometricslib import Astrometrics

astro = Astrometrics()
target = astro.targets.get("NGC 7331")
for stack in target.stacks:
    for field_object in stack.field_objects:
        print(field_object.category, field_object.name, field_object.major_axis_arcmin)
```

The same object can appear in the stacks of two targets. To match the Planetarium's galaxy count, count each name once across stacks and add the members of each group.

## Brightness and light curves

A light curve is the brightness of one star over time. Photometry needs a stack that has been through astrometry.

```python
stack = astrometrics.processing.stacking.run(target).stack
astrometrics.processing.astrometry.run(stack)
astrometrics.processing.photometry.run(stack)

summary = astrometrics.stars.query(target=target).items[0]
star = astrometrics.stars.get(summary.id)
figure = astrometrics.visualization.plot_photometry(stack, star=star)
```

To draw only the chart of one star, call `astrometrics.visualization.plot_light_curve(star)` or `plot_spectrum(star)`.

A star keeps what the app measured apart from what a catalog says. The parts are `star.sky` (the measured position, an Astropy `SkyCoord` with its date), `star.catalog` (the catalog values, or `None`), `star.light_curve`, `star.photometry`, `star.variability` and `star.spectra`.

```python
print(star.sky.ra.deg, star.sky.dec.deg)
if star.catalog is not None:
    print(star.catalog.spectral_type, star.catalog.mag, star.catalog.band)
print(star.light_curve["time"], star.light_curve["flux"])
for result in star.variability:
    print(result.configuration_id, result.p_value, result.q_value, result.brightness_changes)
```

The light curve is an Astropy `TimeSeries`, a table with one row for each frame. A column such as `flux` carries its unit, and `flux_err` is its 1σ error bar. The magnitude column `mag` is instrumental, not a catalog magnitude. A part with nothing stored is `None`, or an empty list for `spectra` and `variability`. A variability result's `brightness_changes` is `True` when the brightness changes by more than the noise, `False` when it stays steady and `None` when it was not judged. `stars.get` reads every part of a star at once. The photometry run has already searched the light curve for a repeating change.

## Find stars

`astrometrics.stars.query` lists short summaries of the stars that match some filters. A summary holds the id, name, other names, Gaia number, position, catalog magnitude, spectral class, whether the star is variable or an emission-line star, and what data it has. The library picks these out inside its database without loading the whole stars, so a list of thousands of stars comes back quickly. `astrometrics.stars.get` reads the whole star.

```python
import astropy.units as u

in_target = astrometrics.stars.query(target=target)
class_g = astrometrics.stars.query(spectral_class="G")
variable = astrometrics.stars.query(variable=True)
emission = astrometrics.stars.query(emission=True)
h_alpha = astrometrics.stars.query(feature="H-alpha")
nearby = astrometrics.stars.query(near=target.sky, radius=2 * u.deg, magnitude_max=12)
count = astrometrics.stars.query(variable=True, limit=0).total
```

The spectral class is the letter our own best spectrum gave, and the catalog's type is not used. A star is variable when our photometry found a period or a dip in its light, detected or possible. A star is an emission-line star when its own spectrum shows emission lines, as a Be star does; glowing gas such as a nebula does not count. The `feature` filter keeps the stars whose best spectrum shows a spectral line. The line is detected or possible, not just tested. Use `"H-alpha"`, `"H-beta"`, `"H-gamma"`, `"H-delta"`, `"Ca H&K"`, `"Mg b"`, `"Na D"` or `"G band (CH)"`. Any other name raises an error that lists these. A star in two targets is found from both. A limit of 0 returns no summaries and still gives the total, so it counts.

## Spectra

A spectrum is the light of a star spread by color. Stack the spectroscopy frames first. They are the frames whose filter is Star Analyzer 200, and `filter="SPEC"` is the library's short name for it.

```python
spectral_frames = astrometrics.targets.frames.query(target, filter="SPEC")
stack = astrometrics.processing.stacking.run(target, frames=spectral_frames).stack
astrometrics.processing.astrometry.run(stack)
astrometrics.processing.spectroscopy.run(stack)

star = astrometrics.stars.get("Vega")  # use a star in your library
spectrum = star.spectrum
print(spectrum.classification.spectral_type, spectrum.classification.class_probability)
print(spectrum.data.wavelength[:3], spectrum.data.flux[:3])
print(spectrum.features["name", "verdict"])
figure = astrometrics.visualization.plot_spectroscopy(stack)
```

Replace `"Vega"` with a star your library holds, or `stars.get` returns `None`. To find one, call `astrometrics.stars.query(has_spectra=True, limit=1)` and use the `id` of its first summary.

`star.spectrum` is the spectrum of the star with the highest signal-to-noise ratio, and `star.spectra` lists every spectrum. The `data` of a spectrum is a specutils `Spectrum`: `data.wavelength` holds the wavelengths in air, in Å, `data.flux` the relative brightness and `data.uncertainty` the 1σ error bar. The type of the spectrum is the one measured from it, and the catalog type is `star.catalog.spectral_type`. A target with no spectral data is skipped, not reported as an error.

## Night planning and visibility

The `Wayfinder` object holds an `Astrometrics` object as `wayfinder.astrometrics`. Its planning part answers questions about the sky.

```python
from wayfindinglib import Wayfinder

from datetime import datetime, timedelta, timezone

wayfinder = Wayfinder()

until = datetime.now(timezone.utc) + timedelta(hours=8)
report = wayfinder.planner.sky.get_visibility([target], until=until)
```

Without `until`, the report covers one moment, and each object gets its altitude, azimuth, and rise and set times. With `until`, it covers a span and adds the usable hours of the night. Times are in UTC. The `until` argument takes ISO 8601 text, a `datetime` or an Astropy `Time`, and a time with no zone counts as UTC. The call stores nothing.

Each object also says when it is within the altitude limits of the telescope. It must be above the horizon, above any blocked part of the sky, and between the lowest and highest altitude of the telescope. The hour angle limit is not counted. `observable_from` is the next time it comes within these limits, and `observable_until` the next time it leaves them. Both are looked for over the next 24 hours and are times in UTC. `observable_from` is `None` when the object is within the limits now. When both are `None`, it is either within them all day or never: it is within them when `clear` is true and `altitude_deg` is between the telescope's limits.

The other part of `wayfinder` is `observatory`: the devices, how they did on past nights, and carrying out a night's schedule.

The library also suggests what to photograph. `suggest` writes at most one suggested observation for each target, with the exposures to take, the reason, and how much of the noise one more hour removes. The exposures are those up to the target, where one more hour would make faint stars less than 5% clearer, at most 3 hours. The most useful come first with `order_by="gain"`.

```python
suggested = wayfinder.planner.suggest("2026-12-22")
for observation in suggested:
    print(observation.target_id, observation.suggestion.noise_reduction_per_hour)
    print(observation.reason)
```

`suggest` returns the suggested observations, the most an hour gains first. With a night, only targets that are clear that night are suggested, and the ones that fit into it are kept as a suggested schedule, read with `schedules.query(night="2026-12-22", status="suggested")`. To accept, hide or bring back one suggestion, use `observations.update` with the status `"planned"`, `"dismissed"` or `"suggested"`. A hidden one comes back when the stack of its target changes.

To take the first one tonight, start it. This does what Add and Start do in the app: it goes at the end of tonight's schedule, and the schedule starts.

```python
suggested = wayfinder.planner.suggest()
wayfinder.observatory.start(suggested[0])
```

To plan a night yourself, make an observation of each target and put them in the schedule of the night. A target may be in it twice.

```python
from wayfindinglib import ExposureRequest

planner = wayfinder.planner
exposures = [ExposureRequest(frame_type="LIGHT", filter="Luminance", exposure_s=60, count=20)]
first = planner.observations.create(target, exposures)
again = planner.observations.create(target, exposures)
schedule = planner.schedules.create("2026-12-22", [first, again])
```

An observation takes its first picture as soon as the sky is fully dark, and the telescope moves to it before that. Give `timing` and `timing_at` to take its first picture no earlier than a time, or to have it finished by one. The second is an estimate from what the exposures need, and nothing is cut off at that time. `missing_calibration` lists the dark and flat rows that your library lacks for it, ready to be added to its plan.

`planner.schedules.arrange()` puts tonight's schedule in the order that looks through the least air, or builds one from your planned observations and the suggestions.

A night can also hold calibration frames of its own, with no target: dark, flat and bias rows, such as `planner.schedules.update(schedule, calibration=[ExposureRequest(frame_type="DARK", exposure_s=600, count=20)])`. The list replaces the one before it. A flat row names its `filter`. With `exposure_s=None`, a flat's exposure is found against the light on the telescope, and a bias row takes the camera's shortest. Only flat and bias rows may leave it out, and only here: the plan of an observation refuses them. A gain or offset left out is that of your camera's newest light frame. `schedules.get` then says in `calibration_taken` how many frames of each row are taken. Darks and bias frames still missing after the night move on to the next one when `planner.suggest` runs, as it does by itself in the app; flats stay with their night. Read the session status first, or nothing moves: the library must know that no calibration frames are still being taken.

While a session runs, the library refuses to change tonight's schedule or an observation in it, from a script as well as from the app: the telescope already has the plan. Other observations can still be changed. A fixed time that has passed or falls in daylight is refused too, as is a filter that is not set up.

Later the same observations say what was taken. `status` is `"complete"` when every planned frame is there, `reason` says why it is not, `captured` holds the counts and `frames` the frames themselves. `remaining` says what is left: for each row of the plan the frames taken and planned, and the time it still needs by the clock. The time counts the exposures, the waits between them, the downloads and the dithers, but not autofocus or the moves between targets. It is `None` when nothing is left. A plan is fixed once it has pictures; to take more, make another observation. Without a plan, a night that Ekos ran gets an observation when its frames are downloaded.

```python
for observation in planner.observations.query(night="2026-12-22", order_by="time"):
    print(observation.target_id, observation.status, observation.reason)
    print(observation.performance)
```

`performance` says how the equipment did during the observation's own exposures: the guiding error, how far off the first slew ended, the change of the focus temperature and the time lost between exposures. It holds nothing about the pictures; `frame.quality` does. A value that was not measured is `None`. For whole nights, ask the observatory.

```python
for night in wayfinder.observatory.performance.query(limit=5):
    print(night.night, night.guiding_rms_arcsec, night.notes)
limits = wayfinder.observatory.performance.get_limits()
print(limits.guiding_rms_arcsec, limits.refocus_interval_c)  # refocus: degrees C for each filter
```

`query` lists the newest night first, and `get("2026-12-22")` reads one night with its guiding runs and alignments. `get_limits` says what your equipment normally manages, worked out from its past nights. A guiding error above the limit makes stars wider than they should be.

## Results

A call that builds an answer returns a result object with named fields. The result classes are private, so they are not imported. Every pipeline run returns the same kind of result. `outcome` is `"ran"` or `"skipped"`, and `reason` says why a run was skipped. A run that has nothing new to do is skipped, and `force=True` runs it anyway. `stack` is the entry of `target.stacks` the run made or worked on, `notes` holds short remarks and `job` is the record of the run. A run that fails raises an error instead.

Read what a run made from the place that keeps it. The stack holds its file (`stacked_image`), when and from how much it was made (`created_at`, `frames_stacked`, `exposure_s`), its [quality](#quality-of-a-result) (`quality`), its pictures (`pictures`), its named stars (`field_stars`) and the moving objects found with it (`asteroids`). It names its equipment by an id (`configuration_id`); `astrometrics.equipment.get(stack.configuration_id)` gives the camera and the telescope. Stars are in `astrometrics.stars`.

```python
print(solution.rotation_deg, solution.width, solution.height)
result = astrometrics.processing.spectroscopy.run(stack)
print(result.outcome, result.reason)
print(result.stack.job_id)
```

A pipeline call records a job and returns when the run ends. The function `run_as_background_job` in `astrometricslib.jobs` runs a slow call in a thread instead. The part `astrometrics.jobs` lists past runs, reads the log of one and lists the checks it made on its results. A failed check is a warning.

```python
for check in astrometrics.jobs.get_checks(result.job):
    if check.outcome == "failed":
        print(check.name, check.value, check.limit, check.reason)
```

## Quality of a result

A frame, a stack, a light curve and a spectrum each have a `quality`: a small group of numbers that says how good it is. A number that was not measured is `None`. `headline` is the number to look at first, and `print` writes the whole group.

```python
print(result.stack.quality.headline)
print(result.stack.quality)

sharp = [f for f in target.frames if f.quality.star_width_px and f.quality.star_width_px < 3.0]
print(star.photometry.quality.frame_coverage_fraction)
print(star.spectrum.quality.signal_to_noise)
```

In a frame, the headline is `star_width_px`:

| Value | What it tells you |
| --- | --- |
| `star_width_px` | How wide the stars are, in pixels. A frame well above the others is blurred, so check the focus. |
| `star_roundness` | 1 is a round star. A low value means trailed stars, so check the guiding and the wind. |
| `sky_level_adu` | How bright the background is. More than usual means the Moon, twilight or cloud. Compare only frames with the same equipment and exposure. |
| `sky_glow` | The light the sky adds to each pixel, in electrons per second. A higher number is a brighter sky, for example near the Moon. The length of the exposure does not change it. |
| `sensitivity_mag` | The magnitude of a star that gives one electron per second. A higher number means the frame catches fainter stars. Haze or cloud makes it drop. Photometry finds it. |
| `saturated_fraction` | The share of the pixels that are too bright to measure, from 0 to 1. If it is high, use a shorter exposure. |
| `saturated_star_fraction` | The share of the brightest stars that are too bright to measure, from 0 to 1. At most 1000 stars are counted. |
| `drift_px` | How far the stars have moved since the first picture of the session, or since the telescope was last pointed or flipped, in pixels. |
| `verdict` | What the check of a new picture says: `good`, `clouded`, `trailed`, `out_of_focus` or `drifting`. It may change as more pictures of the night arrive, and it excludes nothing. |

The app measures star width and roundness with Siril. A frame last measured by an older version of the app keeps its old values, which are smaller, until its target is stacked or its frames are measured again. Do not compare the two kinds.

In a stack, the headline is `limiting_magnitude`. A stack of spectra has no star width, noise or limiting magnitude, because its spectra have their own quality.

| Value | What it tells you |
| --- | --- |
| `frames_set_aside` | How many frames of the same equipment and filter were set aside when the stack was made. Many means a poor night. |
| `frame_star_width_px` | The usual star width in the frames that went in. Compare it with `star_width_px`. |
| `limiting_magnitude` | The faintest star the stack shows clearly. A larger number is fainter. Add exposure to go deeper. |
| `noise_fraction` | How grainy the background is, as a share of the brightness of some reference stars. Lower is better. Compare only stacks of the same target. |
| `noise_over_predicted` | How much noise the stack has, compared with the noise its frames should give. Near 1 is as expected. Above about 1.4, most of the noise stays however many frames you add: check the flats and darks. |
| `star_width_px` | How sharp the stack is. Much wider than in the frames means the frames did not line up well. |
| `effective_exposure_s` | How much exposure the stack is really worth after poor frames counted for less. Compare it with `stack.exposure_s`. |
| `matched_star_count` | How many stars agreed with the Gaia catalog. Very few means the position is less certain. |
| `position_rms_arcsec` | How far the stars typically sit from their places in the Gaia catalog. It should be well below the width of a star. |

`limiting_magnitude_err` and `noise_fraction_err` are the 1σ error bars.

In a light curve (`star.photometry.quality`), the headline is `frame_coverage_fraction`:

| Value | What it tells you |
| --- | --- |
| `frame_coverage_fraction` | The share of the frames in which the star could be measured, over every night it was seen. A low value means gaps, so trust a period less. |
| `saturated_points_removed` | How many points were left out because the star was too bright. If there are many, use a shorter exposure. |
| `scatter_over_predicted` | How much the brightness jumps about, compared with the expected noise. Well above 1 means the star varies or the night was poor. |

In a spectrum, the headline is `signal_to_noise`. Its `quality` also holds `catalog_comparison`, which sets the measured type and color beside those of the catalog.

| Value | What it tells you |
| --- | --- |
| `saturated_fraction` | The share of the star's direct image that was too bright, from 0 to 1. If it is high, use a shorter exposure. |
| `sky_contaminated_fraction` | How often the light of another star fell beside the spectrum, from 0 to 1. If it is high, rotate the camera. |
| `signal_to_noise` | How clearly the spectrum stands above its noise. Add exposure to raise it. |
| `classification_rms` | How far the best matching reference spectrum is from this one, where 0.08 is 8%. Lower is a better match. |

These numbers carry no verdict. Whether a number passed its limit is one of the checks of the job that made the result.

```python
job = astrometrics.jobs.get(result.stack.job_id)
for check in astrometrics.jobs.get_checks(job):
    print(check.name, check.outcome, check.value, check.limit)
```

A result made before the app kept its jobs has no `job_id`, and its checks cannot be listed.

## Errors

Errors come from `astrometricslib.exceptions` and `wayfindinglib.exceptions`. A call such as `stars.get` returns `None` when there is no such star. A call that changes something raises `NotFoundError` instead, and `ConflictError` when the name is already used.

```python
from astrometricslib.exceptions import ConflictError, PlateSolveFailedError

try:
    astrometrics.processing.astrometry.solve("/path/to/image.fits")
except PlateSolveFailedError:
    print("The star pattern did not match.")

try:
    astrometrics.targets.create("M 13")
except ConflictError:
    print("The library already has M 13.")
```

Learn more: [*Introduction to Python Programming*, 14.4 Handling exceptions](https://openstax.org/books/introduction-python-programming/pages/14-4-handling-exceptions).

## Trying a run without saving

Every pipeline takes the option `save=False`. The run does the same work and returns the same result, but the library stays as it was. This is useful for comparing two choices of frames, and it also works while the desktop app is open.

```python
frames = astrometrics.targets.frames.query(target, filter="L")
trial = astrometrics.processing.stacking.run(target, frames.items[:20], save=False)
solved = astrometrics.processing.astrometry.run(trial.stack, save=False)

print(trial.stack.stacked_image, trial.notes)
print(solved.stack.quality)
```

- The run works on a temporary copy of the library, so it needs free disk space for that copy. A frame that fails a check is left out of the stack, and its file is not moved.
- `result.stack` names the new file, and the files made with it are in the same folder. They are deleted when your program ends, or in a notebook when its session ends. Copy a file you want to keep.
- `result.notes` lists the checks that failed.
- A stack made this way can go into the next pipeline, also with `save=False`. A run that saves refuses it.
- A run always does its work, even when nothing changed since the last one.
- `result.stars` lists the stars the run measured, with their new light curves and spectra. `astrometrics.stars` does not show them, because it reads the library.

```python
measured = astrometrics.processing.photometry.run(solved.stack, save=False)
for star in measured.stars[:5]:
    if star.light_curve is not None:
        print(star.id, len(star.light_curve))
```

`result.stars` is filled after a run that saves too. It is empty for a pipeline that measures no stars, such as stacking, and for a run that was skipped.

## Working with the running app

While the desktop app is open, it is the only program that changes the library or controls the telescope. A script can still read and compute. The class `AstrometricsApp` connects a script to the open app.

```python
from backend.public_interface import AstrometricsApp

app = AstrometricsApp()
if app.is_ready():
    selection = app.get_selection()
    print(selection["view"], selection["target"], selection["star"])
    app.show("Planetarium", target="M 13")
```

`get_selection` gives a dictionary with the open view, the selected target and the selected star. `show` opens a view, and `save_screenshot` and `get_displays` read what the app shows.

The objects `app.astrometrics` and `app.wayfinder` have the same parts and call names as `Astrometrics` and `Wayfinder`, but each call runs inside the app. Use them for changes and telescope control. They take the same arguments and return the same kinds of results as the libraries. A long call, such as a stack, returns when it is done. Only the pictures made by `visualization` cannot come through the app: make those with the library itself.

```python
target = app.astrometrics.targets.get("M 13")
run = app.astrometrics.processing.stacking.run(target)
print(run.outcome, run.stack.frames_stacked)
status = app.wayfinder.observatory.get_status(parts=["mount"])
print(status.mount)
```

A script that changes the library or connects to the telescope on its own, while the app is open, raises `LibraryInUseError`. Its message names the program that holds the library. There are two ways forward: make the same call through `app.astrometrics` or `app.wayfinder`, or close the app and run the script again. To only try a pipeline, use `save=False`. With the app closed, the examples on this page that change the library or control the telescope run as written.

## Reference

A call that is not listed in the reference is private and can change without notice. The generated reference lists every public name with its arguments: [astrometricslib](astrometricslib.rst) and [wayfindinglib](wayfindinglib.rst). The public modules are, for `astrometricslib`, the package root, `arguments`, `exceptions`, `reports`, `jobs`, `drivers` and `parameters`. For `wayfindinglib` they are the package root, `exceptions`, `logs` and `drivers` (the PHD2 client only).

## Summary

- One set of steps installs the libraries on Windows and Linux, in a folder of your own.
- The `Astrometrics` object works with targets, images, stars and the pipelines that process them.
- A star keeps its measured values and its catalog values apart, and its light curve and spectra are Astropy tables and specutils spectra.
- The `Wayfinder` object plans observations and controls the telescope.
- A call that builds an answer returns a result object, and every pipeline run records a job.
- The `quality` of a frame, stack, light curve or spectrum holds plain numbers, and the job holds the checks.
- The generated reference lists the public names.

## Sections

- [Notebook tutorials](../notebooks/index.md)
- [Stacking images tutorial](../tutorials/stacking_images.md)
- [Stacking pipeline](../pipelines/stacking.md)
- [Installation](../Installation.md)
- [Glossary](../Glossary.md)
