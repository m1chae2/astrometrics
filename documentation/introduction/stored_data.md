# Stored data

The app stores results as a chain of objects. A target has frames. Frames become a stack. A stack receives a plate solution and yields stars. Stars yield light curves and spectra. At every step the app also stores the quality of the result. For the functions that use these objects, see the [Overview](overview.md).

## Objects

| Object | What it holds | Made by |
| --- | --- | --- |
| Target | One object in the sky, with its frames, stacks and results. | The user. |
| Frame | One exposure and its header facts, such as time, exposure length, filter and camera. | The capture software writes the file. The app measures it. |
| Stack | One combined image from the frames of one session and filter. | [Stacking](../pipelines/stacking.md). |
| Plate solution | The mapping from pixel positions to sky positions. | [Astrometry](../pipelines/astrometry.md). |
| Star | One star in a stack: names, sky position, catalog match and measurements. | Star matching, then [Photometry](../pipelines/photometry.md) and [Spectroscopy](../pipelines/spectroscopy.md). |
| Light curve | A star's brightness over time, with an uncertainty for each point. | Photometry. |
| Spectrum | A star's light by wavelength, with its best-matching star type. | Spectroscopy. |
| Quality measurement | One measured number about a frame or a result, with an uncertainty and a label: measured, assumed or not measured. | Every pipeline. See [Quality checks](judging_quality.md). |
| Equipment setup | The telescope, camera, filter wheel and mount used together. A grating counts as a filter. | The user, once. |
| Observation package | The plan for one target: a field, framing and rows of exposures. | The user, in the Observation Manager. |

## Sessions

A session is the set of frames of one target from one continuous run with the same setup. Image processing works on sessions and does not require the telescope.

An observing session is the planned, ordered list of observation packages for one night. The observatory controller runs it.

## Order of processing

1. Stacking reads the frames and produces a stack.
2. Astrometry reads the stack and produces a plate solution and matched stars.
3. Photometry reads the stars of ordinary stacks and produces light curves.
4. Spectroscopy reads the stars of grating stacks and produces spectra.

Each result names its source. A star names its stack, and the stack names its frames and setup, so every result can be traced back.

## Related pages

- [Overview](overview.md)
- [Quality checks](judging_quality.md)
- [Stacking](../pipelines/stacking.md)
- [Astrometry](../pipelines/astrometry.md)
- [Glossary](../Glossary.md)
