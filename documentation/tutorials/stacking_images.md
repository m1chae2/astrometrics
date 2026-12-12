# Stacking images

This tutorial turns the raw frames of one target into a single stacked image. A stack combines many exposures, so faint detail stands out and random noise fades.

![Image Processing](../user_interface/user_guides/assets/image_processing.png)

:::{admonition} Same task elsewhere
:class: seealso

- In Python: [Using the libraries: Stacking](../api/using_the_libraries.md#stacking) and the [notebook](../notebooks/astrometrics/user_guide/02_stacking.ipynb).
- How it works: the [Stacking pipeline](../pipelines/stacking.md).
:::

## Requirements

- Astrometrics is running. See [First session](../Getting_Started.md).
- One target with at least 10 light frames in the image library. A light frame is one camera exposure of the sky.
- Matching dark frames in the library. A dark frame is an exposure with the camera covered. It records the heat noise of the sensor.
- Siril, the outside program that stacks the frames. Settings > Processing > Siril Executable names it.

## 1. Target selection

1. Click the mode button in the status header and choose Image Processing.
2. In the Targets list on the left, click the target. The search box and the Filter Targets tabs shorten a long list.

The FITS Viewer in the middle shows one frame. FITS is the standard file format for astronomy images. The File Browser under the viewer lists every frame of the target, with Date, Camera, Filter and Exp (s).

## 2. Frame check

Calibration cleans each frame before stacking. The app subtracts the dark frames and other calibration frames found in the library. No separate calibration step exists.

1. In the Frame Analysis panel on the right, click the Data tab.
2. Find the Session Frames table. Each row is one exposure length.
3. Read the Library Match column. A check mark with a number gives the count of matching dark frames. Missing means the library has no dark frame for that exposure length.
4. Click a row in the File Browser to see a single frame. Click Header Info to read the notes the camera saved with it.

Add any missing dark frames with the Ingest From Telescope dialog before continuing.

## 3. Frame selection

1. Leave every box in the File Browser unticked to stack all frames. Tick boxes to stack a chosen set.
2. Right-click a frame with a satellite streak or cosmic ray hits to mark it as an outlier.

If the Stack Frames button reads Stacking requires matching cameras, the frames come from more than one camera. Tick the frames of one camera. If it reads Pick one optic to stack, choose one in the Optic picker above the File Browser.

## 4. Stacking

1. In the Image Controls panel, click Stack Frames.
2. In the Frame Analysis panel, click the Analysis tab.
3. Wait until the status box reads Processing Successful. The log shows each step of the job.

Stacking aligns the frames so each star falls on the same pixel, then combines them. Real stars add up, random noise averages out, and defects from satellites and cosmic rays are rejected.

## 5. Viewing the stack

1. Click the Data tab.
2. In the Final Stack row, click View. The button then reads Viewing.
3. If the image is dark and the button above the viewer reads Linear, click it to switch to the stretched view. A stretch brightens faint detail.
4. Scroll to zoom and drag to pan.

## 6. Stack summary

Open the Stack Summary on the Data tab. It lists the frames used out of those submitted, the frames set aside before stacking and the reason for each, and any warnings. Examples of warnings are wider stars, many rejected pixels and calibration frames that do not match.

The Integration Goal row states whether the stack has enough total exposure for the target. It offers three depths: Quick look, Standard and Deep.

## Result

The FITS Viewer shows the stack. Compared with a single frame, the sky background is smoother and fainter stars are visible. The Total Exposure line gives the combined exposure time. A stack with no warnings and few set-aside frames is ready for the next tutorial, [Identifying stars](identifying_stars.md).

Post Process Target, in the arrow menu of Stack Frames, remakes the picture of an existing stack with the current settings. Check Frames, in the same menu, previews which frames stacking would use or set aside without changing anything.

## Related pages

- [Stacking pipeline](../pipelines/stacking.md)
- [Images and calibration](../basics/images_and_calibration.md)
- [Window](../user_interface/manual/window.md)
- [Image Viewer](../user_interface/manual/image_viewer.md)
- [Image Processing](../user_interface/manual/image_processing.md)
