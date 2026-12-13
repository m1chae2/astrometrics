# Stacking images

This tutorial turns the frames of one target into a single stacked image. A stack combines many exposures, so faint detail stands out and random noise fades. This page explains the requirements, how to check, select and stack the frames, and how to read the stack and its summary.

![Image Processing](../user_interface/user_guides/assets/image_processing.png)

## Requirements

- Astrometrics is running. See [First session](../Getting_Started.md).
- One target with light frames in the image library. A light frame is one camera exposure of the sky.
- Matching dark frames in the library. See [calibration frames](../basics/images_and_calibration.md).
- Siril, the outside program that stacks the frames. Settings > Processing > Siril Executable names it.

## Steps

1. **Target selection.** Choose the target in Image Processing. See [Window](../user_interface/manual/window.md) and [Image Processing](../user_interface/manual/image_processing.md). The File Browser under the viewer lists every frame of the target, with Date, Camera, Filter and Exp (s).
2. **Frame check.** The app subtracts the dark frames and other calibration frames found in the library, so no separate calibration step exists. On the Data tab of the Frame Analysis panel, read the Library Match column of the Session Frames table. A check mark with a number gives the count of matching dark frames. Missing means the library has no dark frame for that exposure length. Add any missing dark frames with the Ingest From Telescope dialog before continuing.
3. **Frame selection.** Leave every box in the File Browser unticked to stack all frames, or tick boxes to stack a chosen set. Right-click a frame with a satellite streak or cosmic ray hits to mark it as an outlier. If the Stack Frames button reads Stacking requires matching cameras, tick the frames of one camera. If it reads Pick one optic to stack, choose one in the Optic picker above the File Browser.
4. **Stacking.** Click Stack Frames in the Image Controls panel, then click the Analysis tab. Wait until the status box reads Processing Successful. Stacking aligns the frames so each star falls on the same pixel, then combines them. Real stars add up, while random noise averages out and satellite and cosmic ray defects are rejected.
5. **Stack viewing.** On the Data tab, click View in the Final Stack row. If the image is dark and the button above the viewer reads Linear, click it to switch to the stretched view. A stretch brightens faint detail.
6. **Stack summary.** Open the Stack Summary on the Data tab. It lists the frames used out of those submitted, the frames set aside before stacking with the reason for each, and any warnings. Examples of warnings are wider stars, many rejected pixels and calibration frames that do not match. The Integration Goal row states whether the stack has enough total exposure for the target, at one of three depths: Quick look, Standard and Deep.
7. **Repeat and preview.** Post Process Target, in the arrow menu of Stack Frames, remakes the image of an existing stack with the current settings. Check Frames, in the same menu, previews which frames stacking would use or set aside without changing anything.

## Result

The FITS Viewer shows the stack. FITS is the standard file format for astronomy images. Compared with a single frame, the sky background is smoother and fainter stars are visible. The Total Exposure line gives the combined exposure time. A stack with no warnings and few set-aside frames is ready for the next tutorial, [Identifying stars](identifying_stars.md).

## Summary

- A stack combines many frames, so faint detail stands out and noise fades.
- The app subtracts the matching dark frames, so the library must hold them.
- The Stack Summary lists the frames used, the frames set aside and any warnings.

## Related pages

- [Stacking pipeline](../pipelines/stacking.md)
- [Window](../user_interface/manual/window.md)
- [Image Viewer](../user_interface/manual/image_viewer.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Stacking notebook](../notebooks/astrometrics/user_guide/02_stacking.ipynb)
- [Using the libraries: stacking](../api/using_the_libraries.md#stacking)
- [Glossary](../Glossary.md)
