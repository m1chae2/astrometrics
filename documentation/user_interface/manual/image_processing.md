# Image Processing

![Image Processing](../user_guides/assets/image_processing.png)

The Image Processing view checks the frames of a target, stacks them and runs star analysis on them. This page describes the layout of the view, the FITS Viewer, the File Browser, the Frame Analysis panel, the Image Controls and the related settings.

## Layout

The view has three columns. The left column is the [target list](window.md#target-list) with Save Target and Delete Target buttons. The center column holds the FITS Viewer above the File Browser. The right column holds the Frame Analysis panel above the Image Controls panel.

Clicking the Frame Analysis title hides the right column, including Image Controls. Clicking the remaining thin strip restores a column. The left column hides as in the [Image Viewer](image_viewer.md#layout).

## FITS Viewer

| Control | Action |
| --- | --- |
| FWHM and Rejected badge | Appears after analysis. FWHM is the width of a star's image at half its peak brightness, in pixels. The badge also shows how many frames were rejected |
| Stretch or Linear | Switches between the auto-stretched view and the linear view. A stretch brightens faint detail |
| Astrometry | Shows or hides star names drawn over the image. On the stack, the first click names the detected stars as a job, and the stack is plate solved first if it has no solution. A circle marks a named star, a dashed circle a detection with no catalog star, and a cross a catalog star the finder missed. On a raw frame, the button shows the target's catalog stars, and only when the frame has a plate solution. Clicking a star opens the star profile |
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
| Trash button with a count | Appears when frames are ticked. It deletes the ticked files after confirmation. Deleting cannot be undone |
| Check boxes | The header box ticks or clears every listed frame. A row box ticks one frame. Shift-click ticks a range |
| Column headings | Click Filename, Date, Camera, Filter or Exp (s) to sort |
| Status column | Shows Included, Rejected or Outlier |
| Row click | Shows that frame in the FITS Viewer |
| Row right-click | Turns the Outlier flag on or off. Use it for a frame with a satellite streak or cosmic ray hits |

## Frame Analysis

The panel has two tabs, Analysis and Data.

| Control | Action |
| --- | --- |
| Analysis tab, status box | Reads Idle, Processing Active, Processing Successful or Processing Complete. It streams the log of the running job. Cancel stops a running stack |
| Analysis tab, Recent Jobs | Lists earlier jobs for the target. Click a job to read its log. Console opens the Command Console. × dismisses the job after confirmation |
| Data tab, Final Stack and Spectral Stack | One row for each stack that exists. Header Info opens its header. View shows it in the FITS Viewer |
| Data tab, Camera and lens | Appears for a target with stacks from more than one camera or lens. A selection shows that stack and sets the File Browser filters to match |
| Data tab, analysis results | Counts from the last analysis, such as Total Images, Stars Found and Frames Processed |
| Data tab, Session Frames | One row for each filter and exposure length. Session is the number of light frames. Library Match is the number of matching dark frames in the library, or Missing |

## Image Controls

| Control | Action |
| --- | --- |
| Analyze Target | Starts a star analysis. The arrow opens a menu that runs one stage: Astrometry, Photometry or Spectroscopy. It uses the ticked frames. With none ticked, it uses the final stack, then the shown file, then every listed frame |
| Cancel | Replaces Analyze Target while an analysis runs |
| Stack Frames | Calibrates, aligns and combines the ticked frames. With none ticked, it uses every listed frame. It is off when the frames come from more than one camera or optic. The label then states what to change |
| Open Siril | Opens Siril for the target. Siril is the outside program that does the stacking |

## Related settings

- [astrometry.net API Key and Siril Executable](settings.md#processing-tab)

## Summary

- The view has a target list, the FITS Viewer with the File Browser, and the Frame Analysis and Image Controls panels.
- The File Browser selects, sorts, flags and deletes frames.
- Frame Analysis shows the log of running and earlier jobs, the stacks and the analysis results.
- Image Controls start a star analysis, stack the frames or open Siril.

## Related pages

- [Window and views](window.md)
- [Image Viewer](image_viewer.md)
- [Astronomy Manager](astronomy_manager.md)
- [Stacking images tutorial](../../tutorials/stacking_images.md)
- [Stacking](../../pipelines/stacking.md)
