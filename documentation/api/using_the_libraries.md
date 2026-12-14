# Using the libraries

Astrometrics offers two Python libraries. The library `astrometricslib` works with images that are already taken: it stacks frames, finds where an image points, and measures brightness and spectra. The library `wayfindinglib` plans observations and controls the telescope. This page explains running the code, targets, images, stacking, plate solving, light curves, spectra, night planning, results and the reference.

## Running the code

Code runs in the Command Console of the desktop app, where the objects `astrometrics` and `wayfinder` already exist. Code also runs in a Python session that uses the project's environment, where the code creates the two objects as shown below. The [Installation](../Installation.md) section explains the environment.

## Targets

A target is one object in the sky, together with its frames. The `Astrometrics` object groups its calls into parts such as `targets`, `stars`, `processing` and `visualization`.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()

page = astrometrics.targets.query(include_empty=True)
print(page.total, [target.name for target in page.items])

target = astrometrics.targets.get("M 13")
```

A query returns a page with the fields `items` and `total`. The call `targets.get` returns `None` when the target does not exist. Create the target first with `astrometrics.targets.create("M 13")`.

## Images

Frames are the files of a target. Add new files to the library, then list them.

```python
astrometrics.targets.frames.add(target, ["/path/to/M_13_Light_001.fits"])
frames = astrometrics.targets.frames.query(target, filter_name="V")
header = astrometrics.targets.frames.get_header(frames.items[0].path)
```

The call `visualization.plot_image` returns a Matplotlib figure, and a notebook shows it in the page.

```python
figure = astrometrics.visualization.plot_image(frames.items[0].path)
```

## Stacking

Stacking combines many frames into one image with less noise. The Stack Frames button in the app makes the same two calls.

```python
result = astrometrics.processing.stacking.run(target)
stack = target.stacks[-1]
astrometrics.processing.enhancement.run(target, stack)
print(result.stacked_path, result.frames_selected)
```

Pass a page from `frames.query` as the `frames` argument to stack only some frames.

## Plate solving

Plate solving finds where on the sky an image points by matching its stars against a star catalog.

```python
solution = astrometrics.processing.astrometry.solve(result.stacked_path)
if solution is not None:
    print(solution.ra_deg, solution.dec_deg, solution.pixel_scale_arcsec)
```

The call returns `None` when the image has too few stars to try a solve. It raises `PlateSolveFailedError` when the star pattern does not match. To solve a whole stack and name its stars, call `astrometrics.processing.astrometry.run(target, stack)`, where `stack` is an entry of `target.stacks`. The analysis calls change the target only in memory, so `astrometrics.targets.update(target)` saves it afterwards. Stacking saves the target itself.

## Brightness and light curves

A light curve is the brightness of one star over time. Photometry needs a stack that has been through astrometry.

```python
stack = target.stacks[-1]
astrometrics.processing.astrometry.run(target, stack)
astrometrics.processing.photometry.run(target, stack)
astrometrics.targets.update(target)

stars = astrometrics.stars.query(target=target, include=["light_curves"])
star = stars.items[0]
figure = astrometrics.visualization.plot_photometry(target, star=star)
```

Without `include=["light_curves"]`, a star carries its summaries but no light curve points. The call `astrometrics.stars.measure_periodicity(star)` searches the light curve for a repeating period.

## Spectra

A spectrum is the light of a star spread by color. Stack the spectroscopy frames first. They are the frames whose filter is Star Analyzer 200, and `filter_name="SPEC"` is the library's short name for it.

```python
spectral_frames = astrometrics.targets.frames.query(target, filter_name="SPEC")
astrometrics.processing.stacking.run(target, frames=spectral_frames)
stack = target.stacks[-1]
astrometrics.processing.astrometry.run(target, stack)
astrometrics.processing.spectroscopy.run(target, stack)
astrometrics.targets.update(target)

spectrum = astrometrics.stars.get_spectrum(star)
figure = astrometrics.visualization.plot_spectroscopy(target)
```

A target with no spectral data is skipped, not reported as an error.

## Night planning and visibility

The `Wayfinder` object holds an `Astrometrics` object as `wayfinder.astrometrics`. Its planning part answers questions about the sky.

```python
from wayfindinglib import Wayfinder

wayfinder = Wayfinder()

report = wayfinder.planning.sky.get_visibility([target], until="2026-12-13T12:00:00")
ranking = wayfinder.planning.sky.get_tonight_advice()
```

Without `until`, the report covers one moment, and each object gets its altitude, azimuth, and rise and set times. With `until`, it covers a span and adds the usable hours of the night. Times are in UTC. The call `get_tonight_advice` ranks the targets by what the next hour of each would add. The calls store nothing. The other parts of `wayfinder` are `control` (the devices), `execution` (running an observing session) and `review` (how past nights went).

## Results

A call that builds an answer returns a result object with named fields. The result classes are private, so they are not imported.

```python
print(solution.rotation_deg, solution.width, solution.height)
```

A pipeline call records a job and returns when the run ends. The function `run_as_background_job` in `astrometricslib.jobs` runs a slow call in a thread instead. The part `astrometrics.jobs` lists past runs and reads the log of one. Errors come from `astrometricslib.exceptions` and `wayfindinglib.exceptions`.

```python
from astrometricslib.exceptions import PlateSolveFailedError

try:
    astrometrics.processing.astrometry.solve("/path/to/image.fits")
except PlateSolveFailedError:
    print("The star pattern did not match.")
```

## Reference

A call that is not listed in the reference is private and can change without notice. The generated reference lists every public name with its arguments: [astrometricslib](astrometricslib.rst) and [wayfindinglib](wayfindinglib.rst). The public modules are, for `astrometricslib`, the package root, `arguments`, `exceptions`, `reports`, `jobs`, `drivers` and `parameters`. For `wayfindinglib` they are the package root, `exceptions`, `reports`, `logs` and `drivers` (the PHD2 client only).

## Summary

- The `Astrometrics` object works with targets, images and the pipelines that process them.
- The `Wayfinder` object plans observations and controls the telescope.
- A call that builds an answer returns a result object, and every pipeline run records a job.
- The generated reference lists the public names.

## Sections

- [Notebook tutorials](../notebooks/index.md)
- [Stacking images tutorial](../tutorials/stacking_images.md)
- [Stacking pipeline](../pipelines/stacking.md)
- [Installation](../Installation.md)
- [Glossary](../Glossary.md)
