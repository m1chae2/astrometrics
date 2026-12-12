# Using the libraries

Astrometrics offers two Python libraries. The library `astrometricslib` works with images that are already taken: it stacks frames, solves where an image points, and measures brightness and spectra. The library `wayfindinglib` plans observations and controls the telescope, and it uses `astrometricslib` for every image calculation. Code runs in the Command Console of the desktop app, where the objects `astrometrics` and `wayfinder` already exist. Code also runs in a Python session that uses the project's environment, where the two objects are created as shown below. A call that is not listed in the [reference](#reference) is private and can change without notice.

## Targets

A target is one object in the sky, together with its frames. The `Astrometrics` object groups its calls into parts such as `targets`, `stars`, `processing` and `visualization`.

```python
from astrometricslib import Astrometrics, get_configuration

astrometrics = Astrometrics(get_configuration())

page = astrometrics.targets.query(include_empty=True)
print(page.total, [target.name for target in page.items])

target = astrometrics.targets.get("M 13")
```

A query returns a page with the fields `items` and `total`. The call `targets.get` returns `None` when the target does not exist. Create the target first with `astrometrics.targets.create("M 13")`.

:::{admonition} Same task elsewhere
:class: seealso

- In the app: [Getting started](../Getting_Started.md) and the [window guide](../user_interface/manual/window.md).
- Worked example: the [targets and images notebook](../notebooks/astrometrics/user_guide/01_targets_and_images.ipynb).
- How it works: [Stored data](../introduction/stored_data.md).
:::

## Images

Frames are the files of a target. Add new files to the library, then list them.

```python
astrometrics.targets.frames.add(target, ["/path/to/M_13_Light_001.fits"])
frames = astrometrics.targets.frames.query(target, filter_name="V")
header = astrometrics.targets.frames.get_header(frames.items[0].path)
```

The call `visualization.render` draws an image as PNG bytes with the app's stretch. The call `visualization.plot_image` returns a Matplotlib figure, and a notebook shows it in the page.

```python
figure = astrometrics.visualization.plot_image(frames.items[0].path)
```

:::{admonition} Same task elsewhere
:class: seealso

- In the app: [Getting started](../Getting_Started.md) and the [window guide](../user_interface/manual/window.md).
- Worked example: the [targets and images notebook](../notebooks/astrometrics/user_guide/01_targets_and_images.ipynb).
- How it works: [Stored data](../introduction/stored_data.md).
:::

## Stacking

Stacking combines many frames into one image with less noise. The Stack button in the app makes two calls, which are the same two calls shown here.

```python
result = astrometrics.processing.stacking.run(target)
astrometrics.processing.enhancement.run(target)
print(result.stacked_path, result.frames_selected)
```

Pass a page from `frames.query` as the second argument to stack only some frames.

:::{admonition} Same task elsewhere
:class: seealso

- In the app: the [Stacking images](../tutorials/stacking_images.md) tutorial and the [Image Processing](../user_interface/manual/image_processing.md) controls.
- Worked example: the [stacking notebook](../notebooks/astrometrics/user_guide/02_stacking.ipynb).
- How it works: the [Stacking pipeline](../pipelines/stacking.md).
:::

## Plate solving

Plate solving finds where on the sky an image points by matching its stars against a star catalog.

```python
solution = astrometrics.processing.astrometry.solve(result.stacked_path)
if solution is not None:
    print(solution.ra_deg, solution.dec_deg, solution.pixel_scale_arcsec)
```

The call returns `None` when the image has too few stars to try a solve. It raises `PlateSolveFailedError` when the star pattern does not match. To solve a whole stack and name its stars, call `astrometrics.processing.astrometry.run(target, stack)`, where `stack` is an entry of `target.stacks`.

:::{admonition} Same task elsewhere
:class: seealso

- In the app: the [Identifying stars](../tutorials/identifying_stars.md) tutorial and the [Image Processing](../user_interface/manual/image_processing.md) controls.
- Worked example: the [star identification notebook](../notebooks/astrometrics/user_guide/03_star_identification.ipynb).
- How it works: the [Astrometry pipeline](../pipelines/astrometry.md).
:::

## Brightness and light curves

A light curve is the brightness of one star over time. Photometry needs a stack that has been through astrometry.

```python
stack = target.stacks[0]
astrometrics.processing.astrometry.run(target, stack)
astrometrics.processing.photometry.run(target, stack)
astrometrics.targets.update(target)

star = astrometrics.stars.get("some star id", include=["light_curves"])
figure = astrometrics.visualization.plot_photometry(target, star=star)
```

Without `include=["light_curves"]`, a star carries its summaries but no light curve points. The call `astrometrics.stars.measure_periodicity(star)` searches the light curve for a repeating period.

:::{admonition} Same task elsewhere
:class: seealso

- In the app: the [Measuring a variable star](../tutorials/measuring_a_variable_star.md) tutorial and the [Astronomy Manager](../user_interface/manual/astronomy_manager.md) controls.
- Worked example: the [light curve notebook](../notebooks/astrometrics/user_guide/04_variable_star_light_curve.ipynb).
- How it works: the [Photometry pipeline](../pipelines/photometry.md).
:::

## Spectra

A spectrum is the light of a star spread by color. Stack spectroscopy frames first, which are chosen with `filter_name="SPEC"`.

```python
spectral_frames = astrometrics.targets.frames.query(target, filter_name="SPEC")
spectral = astrometrics.processing.stacking.run(target, spectral_frames)
spectral_stack = spectral.stacked_path
astrometrics.processing.astrometry.run(target, spectral_stack)
astrometrics.processing.spectroscopy.run(target, spectral_stack)

spectrum = astrometrics.stars.get_spectrum(star)
figure = astrometrics.visualization.plot_spectroscopy(target)
```

A target with no spectral data is skipped, not reported as an error.

:::{admonition} Same task elsewhere
:class: seealso

- In the app: the [Recording a spectrum](../tutorials/recording_a_spectrum.md) tutorial and the [Astronomy Manager](../user_interface/manual/astronomy_manager.md) controls.
- Worked example: the [spectrum notebook](../notebooks/astrometrics/user_guide/05_spectrum.ipynb).
- How it works: the [Spectroscopy pipeline](../pipelines/spectroscopy.md).
:::

## Night planning and visibility

The `Wayfinder` object holds an `Astrometrics` object as `wayfinder.astrometrics`. Its planning part answers questions about the sky.

```python
from wayfindinglib import Wayfinder

wayfinder = Wayfinder()

report = wayfinder.planning.sky.get_visibility([target], until="2026-12-13T12:00:00")
ranking = wayfinder.planning.sky.get_tonight_advice()
```

Without `until`, the report covers one moment, and each object gets its altitude, azimuth, and rise and set times. With `until`, it covers a span and adds the usable hours of the night. Times are in UTC. The call `get_tonight_advice` ranks the targets by what the next hour of each would add. Nothing is stored. The other parts of `wayfinder` are `control` (the devices), `execution` (running a session) and `review` (how past nights went).

:::{admonition} Same task elsewhere
:class: seealso

- In the app: the [Capture sequence planning](../user_interface/user_guides/Observatory_Control_and_Automation_Guide.md#capture-sequence-planning) guide and the [Observation Manager](../user_interface/manual/observation_manager.md) controls.
- Worked example: the [night planning notebook](../notebooks/wayfinding/planning/night_planning.ipynb).
- How it works: [Planning, control and night review](../observatory/planning_control_review.md).
:::

## Results

A call that builds an answer returns a result object with named fields. Read the fields by name. The result classes are private, so they are not imported.

```python
print(result.stacked_path, result.frames_selected, result.quality_summary)
print(solution.rotation_deg, solution.width, solution.height)
```

Every pipeline run records a job, and reads record none. A call waits until it ends. The part `astrometrics.jobs` lists jobs and reads the log of one. The module `astrometricslib.jobs` also offers `run_as_background_job`, which runs a slow call in a thread. Errors come from `astrometricslib.exceptions` and `wayfindinglib.exceptions`.

```python
from astrometricslib.exceptions import PlateSolveFailedError

try:
    astrometrics.processing.astrometry.solve("/path/to/image.fits")
except PlateSolveFailedError:
    print("The star pattern did not match.")
```

## Reference

The generated reference lists every public name with its arguments: [astrometricslib](astrometricslib.rst) and [wayfindinglib](wayfindinglib.rst). The public modules are, for `astrometricslib`, the package root, `arguments`, `exceptions`, `reports`, `jobs`, `drivers` and `parameters`. For `wayfindinglib` they are the package root, `exceptions`, `reports`, `logs` and `drivers` (the PHD2 client only).

## Related pages

- [Tutorial notebooks](../notebooks/index.md)
- [Stacking](../pipelines/stacking.md)
- [Installation](../Installation.md)
