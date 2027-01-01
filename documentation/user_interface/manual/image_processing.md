# Image Processing

![Image Processing](../user_guides/assets/image_processing.png)

The Image Processing view checks the frames of a target, stacks them and measures the stars and spectra in the stacks. This page describes the layout of the view, the FITS Viewer, the File Browser, the Frame Analysis panel, the Image Controls and the related settings.

## Layout

The view has three columns. The left column is the [target list](window.md#target-list) with Save Target and Delete Target buttons. The center column holds the FITS Viewer above the File Browser. The right column holds the Frame Analysis panel above the Image Controls panel.

Clicking the Frame Analysis title hides the right column, including Image Controls. Clicking the remaining thin strip restores a column. The left column hides as in the [Image Viewer](image_viewer.md#layout).

## FITS Viewer

| Control | Action |
| --- | --- |
| Display | Linear or Auto Stretch. Auto Stretch brightens faint detail |
| Detections | Marks every star that the astrometry run detected on the image |
| Astrometry | Shows or hides star names drawn over the image. On the stack, the first click names the detected stars as a job, and the stack is plate solved first if it has no solution. A circle marks an identified star, a dashed circle a detection with no catalog star, and a cross a catalog star the finder missed. A key after the viewer's title gives the colors of identified stars, stars with photometry or a spectrum, and galaxies and nebulae. A light-green outline with a name marks a galaxy or nebula seen on the stack, and a dashed outline marks a galaxy group. The target itself is drawn with its true shape when the catalogs give one, even when the search did not find it. Larger objects are named first, and names never cover each other. Stacks solved before this feature get these objects the next time astrometry runs on them. On a raw frame, the button shows the target's catalog stars, and only when the frame has a plate solution. Clicking a star opens the star profile |
| Blink | Appears for a set-aside frame. Switches between that frame and a typical frame of its night, at the same place. The B key does the same |
| + and - | Zoom in and zoom out |
| Fit and 1:1 | Fit the image to the panel, or show actual size |
| Image Viewer button | Opens the same target in the [Image Viewer](image_viewer.md) |

Drag the image to move it. Scroll to zoom. Click a star label to open that star in the [Astronomy Manager](astronomy_manager.md).

## File Browser

| Control | Action |
| --- | --- |
| Camera picker | Shows only the frames of one camera. All Cameras shows everything |
| Optic picker | Appears when the target was imaged through more than one optic (a telescope or lens). Each choice shows the focal length in millimeters and its frame count. All optics shows everything |
| Search box | Filters frames. The ? button explains the syntax. |
| Header Info | Opens the [FITS Header dialog](window.md#fits-header-dialog) for the selected file |
| Trash button with a count | Appears when frames are ticked. A dialog lists the ticked files before it deletes them. Deleting cannot be undone |
| Check boxes | The header box ticks or clears every listed frame. A row box ticks one frame. Shift-click ticks a range |
| Column headings | Click Filename, Date, Camera, Filter, Exp (s) or Offset to sort. Offset is the camera offset the frame was taken with |
| Status column | Included, Left out, Not stacked yet or Set aside with the reason. The stack on screen judges the frames of its camera, optic and filter; every other frame is judged by the stack of its own. A set-aside frame has a Put back button. Every later stack uses a frame you put back, even if it fails a quality check, which can make the stack worse. An Outlier chip marks a frame flagged by hand, and an Unusual brightness chip marks a frame with odd brightness |
| Row click | Shows that frame in the FITS Viewer |
| Row right-click | Turns the Outlier flag on or off. Use it for a frame with a satellite streak or cosmic ray hits |

## Frame Analysis

The panel has two tabs, Analysis and Data.

| Control | Action |
| --- | --- |
| Analysis tab, status box | Reads Idle, Processing Active, Processing Successful or Processing Complete. It streams the log of the running job. Cancel stops a running stack |
| Analysis tab, Recent Jobs | Lists your jobs for the target: those of tonight and any that run, with earlier nights on request. Test runs and downloads that the app started by itself are left out; a download that failed is listed. A failed job says why in one sentence and leaves the list once the same work has succeeded. Click a job to read its log in the panel above |
| Data tab, stack block | The stack on screen, an image or a spectrum: the Stack selector (when the target has more than one stack; a choice also sets the File Browser filters to match), the day it was Stacked with Header Info and View beside it, the Plate scale and Rotation when the stack is plate solved, and the total Exposure |
| Data tab, exposure table | One row for each exposure group of the stack: its Exposure, the frames the stack used of it, and the Darks, Flats and Bias frames the stacker would use for it today. None means that nothing fits. A count in the warning color means the frames were taken at another setting |
| Data tab, Warnings | Appears when something is wrong with the result and names it in a few words, such as Stars stretched or Edges cut off. Every other check is kept in the job log |
| Data tab, Frame status timeline | Shows when each frame of the stack on screen was taken and its status, the same as in the Status column. It lists only the pictures of that stack's camera, optic and filter. Included frames are the ones in the stack; a left-out frame was given to the stacking job, which did not use it. A target with no stack shows every frame |
| Data tab, Signal and exposure | How clear faint stars are against the number of frames, as a share of the most this target can reach, with marks for now and the target, where one more hour adds less than 5%. With no known limit it counts in today's stack. Color pictures and spectra have no chart |

## Image Controls

| Control | Action |
| --- | --- |
| Analyze Target | Measures the stars of the stack in use, or the spectra of a spectrum stack. The arrow opens a menu that runs one stage: Astrometry, Photometry or Spectroscopy. A stage is skipped when the target has no stack of that kind |
| Cancel | Replaces Analyze Target while an analysis runs |
| Stack Frames | Calibrates, aligns and combines the ticked frames. With none ticked, it uses every listed frame. Spectra take their star positions from the Luminance, so with both kinds of frames it stacks and solves the Luminance first, then stacks and measures the spectra, as two jobs. With spectral frames alone, only the spectra are stacked. It is off when the frames come from more than one camera or optic. The label then states what to change. The arrow opens a menu. Check Frames shows which frames stacking would set aside and which calibration frames it would use, without stacking. Post Process Target makes the picture again from the existing stack. Compare with the previous stack is listed when the stack it replaced is kept, and measures the two the same way. The result appears on the Data tab |

## Related settings

- [astrometry.net API Key and Siril Executable](settings.md#processing-tab)

## Summary

- The view has a target list, the FITS Viewer with the File Browser, and the Frame Analysis and Image Controls panels.
- The File Browser selects, sorts, flags and deletes frames.
- Frame Analysis shows the log of running and earlier jobs, the stacks and their calibration.
- Image Controls measure the stars, and stack or check the frames.

## Sections

- [Window and views](window.md)
- [Image Viewer](image_viewer.md)
- [Astronomy Manager](astronomy_manager.md)
- [Stacking images tutorial](../../tutorials/stacking_images.md)
- [Stacking](../../pipelines/stacking.md)
