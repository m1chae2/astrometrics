# Image Viewer

This folder holds the Image Viewer display. It shows the finished image of a target and holds the target's catalog details. The stacking pipeline makes the image; this display only shows it.

Terms are defined in the [glossary](../../documentation/Glossary.md). This document also defines each term the first time it appears.

## How it works

1. **Pick a target.** The left column is the shared target list. The Image Viewer, Image Processing and the Observatory Manager share the selected target.
2. **Choose the image.** A target can have one image for each camera and telescope, in color or in black and white. The display opens the newest image from the default equipment, or else the newest of all. The user can switch to another.
3. **Show it.** A small preview appears first, and the full image replaces it. The image is already stretched, so the viewer does not stretch it again. Its brightness values are therefore not camera counts.
4. **Prepare the neighbors.** While the app is idle, it loads the targets just above and below the selected one, so that moving through the list is quick. It loads no others, because all the images together would fill the memory.

The images are kept outside the display. The app pauses a hidden display, and the image must still be there when the display returns.

The viewer itself, with its zoom, star labels and star measurements, is in `ui/common/fitsViewer/`, because Image Processing uses it too.

## Files

| Path | What it holds |
| --- | --- |
| `ImageViewerDisplay.tsx` | The display: the selected target and the three columns |
| `targetViewerManager/` | The center panel, with the choice of image and the Astrometry button |
| `targetDetailsManager/` | The right column, with the target's details and the buttons to save, send or delete |
| `hooks/` | Reading the list of images, loading and keeping them, and preparing the neighbors |
| `imageViewerDisplay.css` | The stylesheet |
| `tests/` | The tests |

## Links

- [Image Viewer in the user guide](../../documentation/user_interface/manual/image_viewer.md)
- [Stacking](../../documentation/pipelines/stacking.md)
- [Target list](../common/radioList/README.md)
- [Shared utilities](../common/utils/README.md), which explain hidden displays
