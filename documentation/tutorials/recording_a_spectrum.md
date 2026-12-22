# Recording a spectrum

This tutorial turns frames taken through a Star Analyzer 200 grating into a spectrum and a star class. A [spectrum](../basics/spectra.md) shows what a star contains and how hot it is. This page explains how to check the frames, make a spectral stack, extract and view the spectrum and read the star class.

## Requirements

- Frames of the target taken through the Star Analyzer 200. The [grating](../basics/spectra.md#grating) spreads the light of each star into a spectrum. The frames must be in the image library, with the filter listed as Star Analyzer 200.
- A plate-solved stack of the same target from the same camera and optic, made without the grating. See [Stacking images](stacking_images.md) and [Identifying stars](identifying_stars.md). The grating image is matched to this plate solution.
- Matching dark frames in the library.
- Frames focused for spectra. See [Focus for spectra](#focus-for-spectra).
- Siril, set in Settings > Processing > Siril Executable.

## Focus for spectra

The sharpest star image and the sharpest spectrum are at different focuser positions. The grating bends each color to the side, so the light of a spectrum travels a longer, slanted path to the camera than the light of the star's point image. When the point image is sharp, the spectrum has already passed its best focus, and its dark lines are blurred and shallow.

The distance between the two positions is called the focus offset. It depends on the telescope, the grating and the focuser, not on the star. It is measured once, with a focus sweep: a series of grating frames of the same stars at evenly spaced focuser positions, from just above the best star focus to well below it. The repository includes a focus sweep script. Given the focuser position that autofocus found for the stars, it lists the positions to photograph. It then reads the frames and reports the offset in focuser steps. The field can be any that holds a bright star or several fainter ones. Very hot stars are a poor choice, because their spectra have only weak lines.

At the telescope, autofocus on the stars first, then move the focuser by the offset before taking frames through the grating. Each star's point image then looks like a small disk, which is expected. Measure the offset again after the grating is moved to a different distance from the camera.

## Steps

1. **Target selection.** Choose the target in Image Processing. See [Window](../user_interface/manual/window.md) and [Image Processing](../user_interface/manual/image_processing.md). In the File Browser, find the frames whose Filter column reads Star Analyzer 200.
2. **Frame check.** On the Data tab of the Frame Analysis panel, read the Session Frames table. A row exists for each filter and exposure length. Check that Library Match shows a count of dark frames, not Missing. Click a grating frame to view it. Each bright star shows a point and, beside it, a short band of colors.
3. **Spectral stack.** Tick the frames taken through the grating and click Stack Frames in the Image Controls panel. On the Analysis tab, wait until the status box reads Processing Successful. On the Data tab, click View in the Spectral Stack row, which sits next to the Final Stack row. If the camera or optic differs, pick the stack with the Camera and lens selector.
4. **Spectrum extraction.** Open the arrow beside Analyze Target and choose Spectroscopy. When the target has both stacks, clicking Analyze Target itself opens Choose Stack to Analyze. Click Spectral Stack. Click the Analysis tab and watch the log until the job ends. On the Data tab, a spectrum analysis shows Total Images, Stars Processed and Spectra Extracted. If the job shows "Spectroscopy (skipped: needs astrometry)", run Astrometry on the normal stack first.
5. **Spectrum viewing.** Click the Astrometry button above the viewer, then click the label of a bright star. In the Astronomy Manager, select the star in the star list. An S badge marks a star with a spectrum. The Spectrum panel plots flux, the amount of light, against wavelength. One Å (ångström) is 0.1 nm. The labeled lines above the plot mark the spectral features.
6. **Star class.** In the Stellar Analysis panel, the Star Classification section has a Probable type row that gives the class letter, from O (hottest) to M (coolest). The class comes from the spectrum of the star alone. The Range row gives the types that hold the true type about two times in three, and the Confidence row gives the chance that the class letter is right. When the catalog lists a type, the Catalog row gives it. If no type was found, Probable type reads Not found. Emission Features and Absorption Features each have one row for each bright or dark line that the spectrum shows, marked Found or Possible with the height or depth of the line.

## Result

The Spectrum panel shows the color profile of the star. Dark lines at fixed wavelengths come from elements in the outer layers of the star. The class letter summarizes the temperature of the star, and a catalog type never changes it. The grating resolves the broad shape and the strongest lines, so the app reports only the class letter, not the number after it.

## Summary

- The grating spreads the light of each star into a spectrum.
- A spectral stack and a plate-solved normal stack are both needed.
- The Type row gives the class letter, which summarizes the temperature.

## Sections

- [Spectroscopy pipeline](../pipelines/spectroscopy.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
- [Spectrum notebook](../notebooks/astrometrics/user_guide/05_spectrum.ipynb)
- [Using the libraries: spectra](../api/using_the_libraries.md#spectra)
- [Glossary](../Glossary.md)
