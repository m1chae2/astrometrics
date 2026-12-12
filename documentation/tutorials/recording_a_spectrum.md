# Recording a spectrum

This tutorial turns frames taken through a Star Analyzer 200 grating into a spectrum and a star class. A spectrum shows how much light a star gives at each wavelength, which is each color. The pattern of the spectrum tells the temperature of the star.

:::{admonition} Same task elsewhere
:class: seealso

- In Python: [Using the libraries: Spectra](../api/using_the_libraries.md#spectra) and the [notebook](../notebooks/astrometrics/user_guide/05_spectrum.ipynb).
- How it works: the [Spectroscopy pipeline](../pipelines/spectroscopy.md).
:::

## Requirements

- Frames of the target taken through the Star Analyzer 200. The grating is a clear plate that spreads the light of each star into a short band of colors. The frames must be in the image library, with the filter listed as Star Analyzer 200.
- A plate-solved stack of the same target from the same camera and optic, made without the grating. See [Stacking images](stacking_images.md) and [Identifying stars](identifying_stars.md). The grating image is matched to this solution.
- Matching dark frames in the library.
- Siril, set in Settings > Processing > Siril Executable.

## 1. Target selection

1. Click the mode button in the status header and choose Image Processing.
2. Click the target in the Targets list.
3. In the File Browser, find the frames whose Filter column reads Star Analyzer 200.

## 2. Frame check

1. In the Frame Analysis panel, click the Data tab.
2. Read the Session Frames table. A row exists for each filter and exposure length. Check that Library Match shows a count of dark frames, not Missing.
3. Click a grating frame to view it. Each bright star shows a point and, beside it, a short band of colors.

## 3. Spectral stack

1. Tick the frames taken through the grating.
2. In the Image Controls panel, click Stack Frames.
3. On the Analysis tab, wait until the status box reads Processing Successful.
4. On the Data tab, find the Spectral Stack row and click View.

The Spectral Stack row sits next to the Final Stack row. If the camera or optic differs, pick the stack with the Camera and lens selector.

## 4. Spectrum extraction

1. Open the arrow beside Analyze Target and choose Spectroscopy. When the target has both stacks, clicking Analyze Target itself opens Choose Stack to Analyze. Click Spectral Stack.
2. Click the Analysis tab and watch the log until the job ends.
3. Click the Data tab. A spectrum analysis shows Total Images, Stars Processed and Spectra Extracted.

If the job shows "Spectroscopy (skipped: needs astrometry)", run Astrometry on the normal stack first.

## 5. Spectrum viewing

1. Click the Astrometry button above the viewer, then click the label of a bright star.
2. In the Astronomy Manager, select the star in the star list. An S badge marks a star with a spectrum.
3. Read the Spectrum panel. It plots flux, the amount of light, against wavelength. Click the plot to place a marker that shows the wavelength in Å. One Å is 0.1 nm.
4. Click Hide Feature Lines to remove the labels of spectral features.

## 6. Star class

In the Stellar Analysis panel, read the Stellar Classification section. Closest reference gives the class letter and how far the spectrum differs from it, as a percentage. The classes run from O (hottest) to M (coolest). Result reads No good match when no reference star fits well. Absorption Features and Emission Lines list the dips and bumps found in the spectrum.

## Result

The Spectrum panel shows the color profile of the star. Dips at fixed wavelengths come from elements in the star's outer layers. The class letter summarizes the temperature of the star. The spectrograph resolves the broad shape and the strongest lines, so only the class letter is reported, not the number after it.

A lower percentage means a closer match. Above 15%, the result reads No good match. The Quality card states how far the result can be trusted.

## Related pages

- [Spectroscopy pipeline](../pipelines/spectroscopy.md)
- [Spectra](../basics/spectra.md)
- [Window](../user_interface/manual/window.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
