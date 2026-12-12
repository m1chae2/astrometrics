# Stacking

The stacking pipeline turns the light frames of one target into one calibrated, aligned image with less noise, and then makes a stretched preview picture of it. It runs when the user clicks Stack Frames or when a script calls `processing.stacking.run`. A target has one stack for each camera, optic and filter, and one more for spectral frames. Imaging and spectral frames are never stacked together.

## Inputs

- The target's light frames: the frame records and the FITS files they point to. A stack takes frames from one camera and one optic only. Frames from two cameras, or from one camera behind two optics, are refused with the count of each group.
- The calibration library: dark, bias and flat frames, filed by camera, gain, offset, binning and, for darks, temperature and exposure length.
- Earlier results: the stored measurements of each frame and the record saved beside the previous stack.
- Settings in `[Processing.Siril]`, and Siril, the external program that builds the masters and stacks the frames.

## Stages

Siril does the pixel work. The library decides which frames and which calibration frames go in, and it judges the result.

1. **Dark, bias and flat matching** (`astrometricslib/pipelines/stacking/pre_processing/`). A dark frame records the signal that heat adds over an exposure. A bias frame records the fixed electronic offset of every pixel. A flat frame records how sensitive each pixel is, which shows vignetting (dark corners) and dust shadows. The pipeline sorts the lights into exposure groups and picks the darks, bias frames and flats from the calibration library for each group. A dark must match the lights in gain, offset, binning and temperature, and a flat must match the filter. When no frame fits exactly, the nearest frames are used where that is safe, and a mismatch in binning applies nothing of that kind. Each substitution is flagged.
2. **Calibration checks**. A dark that holds a straight track from one edge to the other (a satellite or aircraft) is left out of the master. Frames of a flat set that are clipped at full scale are left out as well. The flat set is measured for count, brightness and noise. When the master flat would be noisier than its limit, a narrow Gaussian blur is added to the flat as a fallback, except for color sensors.
3. **Master frames and calibration**. Siril combines the bias, dark and flat frames into master frames. The master dark is a median, so one cosmic-ray track cannot reach it. Each light is then calibrated: the master bias and dark are subtracted, and the result is divided by the master flat.
4. **Frame checks** (`astrometricslib/pipelines/stacking/pre_processing/`, shared measurements in `astrometricslib/pipelines/shared/`). A gain check keeps the most common camera gain. A cloud and target alignment check compares each frame with the other frames of its session and moves frames with few stars, trailed or wide stars, a patchy sky together with weak stars, or a pointing off the field into an `_excluded` folder. A background check catches a sudden jump in sky level, as in cloud or twilight. Frames are moved, never deleted, and each has a recorded reason. Spectral frames skip the cloud check.
5. **Unchanged-stack check**. The pipeline records the frames, the chosen calibration frames, the settings that change pixels and the code version, with a hash of them. When the hash matches the one saved beside the existing stack, the stack is kept and not rebuilt. `force=True` rebuilds anyway.
6. **Exposure groups** (`astrometricslib/pipelines/stacking/processing/`). Frames of different exposure length, or of different ISO, are stacked in separate groups, because a longer exposure collects more light per pixel.
7. **Registration and rejection**. Siril registers the frames of each group: it finds the stars in each frame and shifts and rotates the frame so that each star falls on the same pixel. Spectral frames have no usable star pattern, so they are aligned by phase correlation, which finds the shift between two images from their Fourier transforms. Siril then combines the frames with Winsorized sigma clipping: a pixel value far from the middle of that pixel's values in the other frames is thrown out before averaging. This removes satellite trails, cosmic ray hits and hot pixels.
8. **Combining exposure groups**. Each group stack is lined up with the reference group, the heaviest group, by plate solving (matching stars to a catalog to find where the image points). Groups of the Moon or of spectra Siril cannot solve are lined up by correlation or by the zero-order star, the undispersed image of the star in a slitless spectrum frame. Every group is put on the reference group's brightness scale and weighted by its noise. A group whose brightness one scale factor cannot describe is left out, with its reason.
9. **Edge trim**. Fewer frames cover the edges of a stack of several nights, so the edges are noisier. The linear stack is trimmed only where fewer than half the frames cover it. The preview picture is cropped where fewer than 85% do.
10. **Quality measurement** (`astrometricslib/pipelines/stacking/post_processing/`). The pipeline measures the stack's star width, rejected share, noise in empty sky and the noise the frames predict, and stores each as a gate or a metric.
11. **Preview picture** (`astrometricslib/pipelines/stacking/post_processing/`). A stack is linear, so it looks almost black on a screen. The preview removes the sky gradient, balances color, stretches the brightness to lift faint detail, removes noise and dims bright stars. Gradient removal and denoising use GraXpert and Cosmic Clarity when configured. The result is a stretched JPEG and a stretched FITS file. A restack keeps the old stack in a `_previous` folder.

## Outputs

- `StackResult`: the stack's path (`stacked_path`), the number of frames used (`frames_selected`), the camera, the kind (imaging or spectral) and the `quality_summary`.
- The stack file, with its rejection map, a registration record and the `_inputs.json` record, in `<stacks_path>/lights/<target>/`.
- `<stack name>_preview.jpg` and `<stack name>_processed.fits`, the stretched picture.
- `StackPrediction` from `stacking.predict`: the frames that would be set aside and the calibration frames that would be used, with no change made.
- Quality measurements, readable through `quality.records.query`.

## Quality checks

Each check is recorded as a gate with the state passed, failed or not checked. A gate only warns, and a stack is still built. The main ones follow.

- `frame_set_aside` fails when more than a quarter of a session was set aside, which often means a poor night.
- `calibration_frame_count` fails when a master was built from fewer than three frames, or a dark or bias master from fewer than ten different frames.
- `calibration_metadata` fails when a calibration frame of another gain, offset or temperature was applied, or when binning excluded a kind.
- `flat_level` and `flat_noise` fail when the flats are too dim, too bright or too noisy.
- The output gates compare the share of rejected pixels, the share of zero pixels and the star width in the stack with the width the input frames predict. A wider star points to poor alignment.

The status of each limit (Measured, Partly measured or Design estimate) is listed on the [parameters](../api/parameters.md) page.

## Running it

In the desktop app, open Image Processing, pick a target and click Stack Frames in the Image Controls panel. Check Frames, in the Stack Frames menu, shows what the stack would do without stacking. Stack Frames is off when the frames come from more than one camera or optic. The stack summary lists the frames used, the frames set aside with reasons, the exposure groups and the warnings. The Calibration Library panel in the Observatory Manager shows the calibration sets and their health.

In Python:

```python
from astrometricslib import Astrometrics, get_configuration

astrometrics = Astrometrics(get_configuration())
target = astrometrics.targets.get("M 13")

prediction = astrometrics.processing.stacking.predict(target)
result = astrometrics.processing.stacking.run(target)
astrometrics.processing.enhancement.run(target, result.stacked_path)
print(result.stacked_path, result.frames_selected)
```

## Related pages

- [Glossary](../Glossary.md)
- [Quality checks](../introduction/judging_quality.md)
- [Image Processing and Analysis Tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
- [Astrometry](astrometry.md)
