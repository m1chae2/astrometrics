# Recording a spectrum

This tutorial turns frames taken through a Star Analyzer 200 grating into a spectrum and a star class. A [spectrum](../basics/spectra.md) shows what a star contains and how hot it is. This page explains how to check the frames, make a spectral stack, extract and view the spectrum and read the star class.

## Requirements

- Frames of the target taken through the Star Analyzer 200. The [grating](../basics/spectra.md#grating) spreads the light of each star into a spectrum. The frames must be in the image library, with the filter listed as Star Analyzer 200.
- A plate-solved stack of the same target from the same camera and optic, made without the grating. See [Stacking images](stacking_images.md) and [Identifying stars](identifying_stars.md). The grating image is matched to this plate solution.
- Matching dark frames in the library.
- Siril, set in Settings > Processing > Siril Executable.

## Steps

1. **Target selection.** Choose the target in Image Processing. See [Window](../user_interface/manual/window.md) and [Image Processing](../user_interface/manual/image_processing.md). In the File Browser, find the frames whose Filter column reads Star Analyzer 200.
2. **Frame check.** On the Data tab of the Frame Analysis panel, read the Session Frames table. A row exists for each filter and exposure length. Check that Library Match shows a count of dark frames, not Missing. Click a grating frame to view it. Each bright star shows a point and, beside it, a short band of colors.
3. **Spectral stack.** Tick the frames taken through the grating and click Stack Frames in the Image Controls panel. On the Analysis tab, wait until the status box reads Processing Successful. On the Data tab, click View in the Spectral Stack row, which sits next to the Final Stack row. If the camera or optic differs, pick the stack with the Camera and lens selector.
4. **Spectrum extraction.** Open the arrow beside Analyze Target and choose Spectroscopy. When the target has both stacks, clicking Analyze Target itself opens Choose Stack to Analyze. Click Spectral Stack. Click the Analysis tab and watch the log until the job ends. On the Data tab, a spectrum analysis shows Total Images, Stars Processed and Spectra Extracted. If the job shows "Spectroscopy (skipped: needs astrometry)", run Astrometry on the normal stack first.
5. **Spectrum viewing.** Click the Astrometry button above the viewer, then click the label of a bright star. In the Astronomy Manager, select the star in the star list. An S badge marks a star with a spectrum. The Spectrum panel plots flux, the amount of light, against wavelength. Click the plot to place a marker that shows the wavelength in Å. One Å is 0.1 nm. Click Hide Feature Lines to remove the labels of spectral features.
6. **Star class.** In the Stellar Analysis panel, read the Stellar Classification section. Type is the class letter, from O (hottest) to M (coolest), measured from the spectrum of the star alone. When they were measured, 68% range gives the types that hold the true type with 68% likelihood, and Class likelihood says how likely the letter is right. If no type was found, Reason says why. The Catalog Comparison section sets the type from the catalog beside the measured one, for comparison only, and notes a large difference. Absorption Features and Emission Lines list the lines tested, each with a result, a depth, a significance and a chance of noise. A line that the sky beside the spectrum also shows reads Nebula light.

## Result

The Spectrum panel shows the color profile of the star. Dark lines at fixed wavelengths come from elements in the outer layers of the star. The class letter summarizes the temperature of the star, and a catalog type never changes it. The grating resolves the broad shape and the strongest lines, so the app reports only the class letter, not the number after it.

The Quality card states how far the result can be trusted.

## Summary

- The grating spreads the light of each star into a spectrum.
- A spectral stack and a plate-solved normal stack are both needed.
- The Stellar Classification section gives the class letter, which summarizes the temperature.

## Sections

- [Spectroscopy pipeline](../pipelines/spectroscopy.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
- [Spectrum notebook](../notebooks/astrometrics/user_guide/05_spectrum.ipynb)
- [Using the libraries: spectra](../api/using_the_libraries.md#spectra)
- [Glossary](../Glossary.md)
