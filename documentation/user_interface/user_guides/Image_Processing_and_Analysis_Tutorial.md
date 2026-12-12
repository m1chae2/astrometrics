# Image processing tutorial

*Version 2.0 · 2026-10-15 · Status: current*

This tutorial takes the frames of one target from raw files to a measured light curve. A light curve is a plot of a star's brightness over time. The steps check the frames, stack them, plate solve them, and read the brightness of a star. Each step ends with the expected result.

![Image Processing](assets/image_processing.png)

## Requirements

- Astrometrics is running. See [First session](../../Getting_Started.md).
- One target with at least 10 light frames in the image library. A light frame is one camera exposure of the sky. To copy frames from the telescope, see [Download captured frames](Observatory_Control_and_Automation_Guide.md#download-captured-frames).
- Matching dark frames in the library. A dark frame is an exposure with the camera covered. It records the heat noise of the sensor.
- Plate solving. Plate solving matches the stars in an image to a star catalog to find where the image points. In Settings > Processing, enter an astrometry.net API Key, or install a local solver.
- Siril, the outside program that stacks the frames. Settings > Processing > Siril Executable names it.

## 1. Target selection

1. Click the mode button in the status header and choose Image Processing.
2. In the Targets list on the left, click the target. Use the search box or the Filter Targets tabs for a long list.

**Result.** The FITS Viewer in the middle shows one frame, the one with the longest exposure. FITS is the standard file format for astronomy images. The File Browser under the viewer lists every frame of the target, one row each, with Date, Camera, Filter and Exp (s).

## 2. Frame and calibration check

Calibration cleans each frame before stacking. The app subtracts the dark frames and other calibration frames it finds in the library. No separate calibration step exists. The check only confirms that the calibration frames are present.

1. In the Frame Analysis panel on the right, click the Data tab.
2. Find the Session Frames table. Each row is one exposure length.
3. Read the Session column, the number of light frames.
4. Read the Library Match column. A check mark with a number gives the count of matching dark frames in the library.
5. Click a row in the File Browser to select a single frame. Click Header Info to read its FITS header, the notes the camera saved with the image.

**Result.** Every row of Session Frames shows a check mark in Library Match. A row that reads Missing has no dark frame in the library for that exposure length. Add dark frames with the Ingest From Telescope dialog before continuing.

## 3. Frame stacking

Stacking aligns the frames so each star falls on the same pixel, then combines them. Real stars add up, random noise averages out, and bad pixels from satellites and cosmic rays are rejected.

1. Leave every box in the File Browser unticked to stack all frames. Tick boxes to stack a chosen set.
2. In the Image Controls panel, click Stack Frames.
3. In the Frame Analysis panel, click the Analysis tab.
4. Wait until the status box reads Processing Successful.

**Result.** The status box reads Processing Active with a spinner, and the log fills with lines from the job. When the job ends, the box reads Processing Successful and the log ends with a success line.

- If the button reads Stacking requires matching cameras, the frames come from more than one camera. Tick the frames of one camera and repeat.
- If the button reads Pick one optic to stack, the frames come from more than one telescope or lens. Choose one in the Optic picker above the File Browser, or tick the frames of one optic, and repeat.

To view the result:

1. Click the Data tab.
2. Find the Final Stack row. Click View.
3. If the image is dark and the button above the viewer reads Linear, click it to switch to the stretched view. A stretch brightens faint detail.

**Result.** The Final Stack row names the stack file, and its button reads Viewing. Below the row, a Total Exposure line shows the exposure time of the stack, followed by Plate Scale and Rotation when the stack has a plate solution, and the stack summary. The FITS Viewer shows the stack, which has less noise than a single frame. Scroll to zoom and drag to pan.

### Enhance

The last row of the Final Stack block, Enhance, sets which object gets its own gentler stretch in the preview. This keeps a small bright nebula or galaxy core from becoming a flat white disc. Target applies the stretch to the target itself when it is a nebula or a galaxy. Nothing never applies it. The menu also lists the nebulae and galaxies that SIMBAD places inside the stack, such as the Bubble Nebula in the picture of the open cluster M 52. If the stack has no plate solution, the row says to run Astrometry first. If the list cannot be made for another reason, the row gives the reason. After an update, the row may ask for an app restart. The row saves the choice only. The choice applies the next time the target is stacked or post-processed.

### Spectral stack and integration goal

If the target also has a spectral stack, a Spectral Stack block follows with its own Total Exposure and stack summary. Each block shows only the values of its own stack. The Integration Goal row comes last because it covers the whole target.

The goal has three depths: Quick look, Standard and Deep. The line under it states whether the goal is reached and, if not, the approximate additional integration time. The time appears after the app has checked its estimate against a second night of the target. Until then, the line asks for imaging on another night. The info mark shows the goal and the current depth in magnitudes. Some objects, such as planets, have no integration goal, and the row says so.

### Stack summary

The Stack Summary starts closed and shows one line, such as "Imaging stack summary: 42 of 45 frames, made on a date". The open summary lists:

- The frames used out of those submitted.
- The frames set aside before stacking.
- The frames left out while stacking, with the reason for each.
- The share of pixels rejected, and the star width in pixels against the width the input frames predict.

The Warnings line lists each check of the stacking job that failed. Each warning has a plain title, the measured number, the limit, and the outcome, which is always failed. Examples are a split in the sky background, calibration frames that do not match, wider stars, many rejected pixels, and a failed calibration check. A warning also states what the stacking step did about it, when it did something. A stack made before the app recorded its job shows the failed checks stored for that stack. The line states that none was raised when there are none.

A table lists each exposure length: the number of frames used, whether it clipped, the shift in pixels needed to align it, and the reason it was left out of the final image, if it was. A target with no saved summary shows a short note instead. The summary reports only; it does not rate the stack beyond the failed checks.

The Why they were set aside list under the Set aside before stacking count shows each frame the stacker moved into an `_excluded` folder. Each entry has a sentence, the measurement behind it, the file name and the exposure. The label "Stars smeared, or far fewer stars than usual" covers two cases the stacker stores under one name, and the measurement identifies which applies. "Clouds" means far fewer stars than usual and a brighter sky. "Out of focus" means the stars are much wider than usual for the target. A frame that is both smeared and wide shows as smeared, and the measurement lists both. A frame with no recorded cause shows "No record of why this frame was set aside." A frame the app cannot restore automatically states why. The list is read-only and has no restore button.

### Comparison with the previous stack

The Compare with the previous stack section measures the current stack and the stack that a restack kept. Open it and press Compare. Each of the following numbers gets one sentence: the sky level, the noise in empty sky (the same noise number the target report uses), the flatness of the sky across the frame, the star width, and a fine-grain pixel noise. The run is a background job. If a stack has no sky coordinates, the app plate solves it first, which can take about ten minutes when the solve fails. A number that could not be measured states the reason. The section does not state which stack is better, because that depends on what changed: new flats change the flatness and leave the noise unchanged, and more frames lower the noise. A target that was never restacked states that no previous stack exists.

### Frame status timeline

The Frame status timeline on the Data tab shows every frame of the target as one small square. The rows are the frame status: Included, Flagged, or Set aside with the reason (cloud, trailed, out of focus, off field, other). The time axis has one section for each night, labeled with the date and the number of frames. A dotted line marks each break between nights, and the days between nights are not drawn. Within a section the squares sit at the times the frames were taken. Hovering over a square shows the file name, time, status and reason. Clicking a square selects that frame in the file list.

### Post Process Target

Post Process Target remakes the stack's picture without stacking. Open the menu arrow on the Stack Frames button in the Image Controls panel and choose Post Process Target. The app remakes the picture from the existing stack, for the imaging stack and then the spectral stack, whichever the target has. It uses the current settings and does not change the stack. While it runs, the button shows Post Processing and is disabled. Press Cancel to stop it; the old picture stays. The run can take a minute. When it ends, the Image Viewer shows the new picture. If a user-supplied picture is attached to the target, the viewer keeps showing that picture. The menu entry is disabled, with a tooltip giving the reason, when the target has no stack.

### Check Frames

Check Frames previews what stacking would do. Open the same menu and choose Check Frames. The app does not stack, move or save anything. It checks the frames the Stack Frames button would send: the ticked frames, or every listed frame when none is ticked. The check reads every frame and can take a minute. The report shows how many frames would be stacked, how many would be set aside, and how many are kept with a warning. The lists show each set-aside frame and the reason: clouds, trailed stars, a frame off the field, a different gain or a different sky background. A frame with an uneven sky but normal stars is kept and flagged. A table shows, for each exposure length, the darks, bias and flats the library would use, with the folder they come from and a warning chip when the frames are only a near match, such as flats taken at another offset. If every frame would be set aside, or the choice matches no frames, an error message states this.

## 4. Plate solving and star measurement

The job plate solves the frames, then measures the brightness of every star in each frame.

1. In the File Browser, click the check box in the table header to tick every frame.
2. In the Image Controls panel, click Analyze Target. When the target has both an imaging stack and a spectral stack, the click measures the stars of the imaging stack and the spectra of the spectral stack in one job, whatever filter is in view. The arrow beside the button opens a menu that runs only Astrometry, Photometry or Spectroscopy. Photometry and Spectroscopy run astrometry first when the stack has no solve or the solve is older than the stack.
3. Click the Analysis tab and watch the log until the job ends.
4. Click the Data tab.

**Result.** The log shows the job running, and the button reads Cancel until the job ends. The Frame status timeline on the Data tab shows the frames the job processed.

To check the plate solve:

1. With the stack shown, click the Astrometry button above the viewer.

**Result.** On the first run, a line beside the button shows progress while the stars are named, and Analyze Target shows the job as running. Small labels then appear on the image. Each label sits on a star and carries its most familiar name. A dashed circle marks a star with no catalog name, and a cross marks a catalog star that was not detected. If the line states that the stack could not be plate solved, check the plate solver in Settings > Processing.

## 5. Light curve

1. In the File Browser, click a frame, then click Astrometry. The labels show the target's own catalog stars.
2. In the viewer, click the label of a bright star.
3. A message states that the star is opening in the Astronomy Manager, and the view changes to the Astronomy Manager.
4. In the star list on the left, rows with a P badge have photometry, which is brightness measurements. If the note No photometry has been recorded for this star appears, click another star with a P badge.
5. Read the Photometry panel in the middle.
6. In the Stellar Analysis panel on the right, read Measurements and Time span under Light Curve.
7. Drag the two Timeline sliders to select part of the time range.
8. If a Run period analysis button shows under Period Search, click it. The search looks for brightness that rises and falls on a regular schedule.

**Result.** The Photometry panel plots brightness against time, with one point for each frame. For most stars the points scatter around a flat line, because most stars do not change. After a period search, a Repeating Patterns section appears. It gives Detected period or Possible period, and Chance of noise. A lower Chance of noise is stronger evidence of a real period.

## Related pages

- [User manual](User_Manual.md): every control used here. The [Astronomy Manager section](User_Manual.md#astronomy-manager) also covers spectra from a diffraction grating.
- [Observatory control guide](Observatory_Control_and_Automation_Guide.md)
- [First session](../../Getting_Started.md)
- [Introduction to the pipelines](../../introduction/index.md)
