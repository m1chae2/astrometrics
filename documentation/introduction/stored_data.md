# Stored data

A target has frames. Frames become a stack. A stack is solved against the sky and yields stars. Stars yield light curves and spectra. At every step the app also stores the quality of the result. For the functions that use these items, see [what Astrometrics does](overview.md).

## Items

| Item | What it holds | Made by |
|---|---|---|
| Target | The object to be imaged: name, sky position and type. It owns its frames and stacks. | The user. |
| Frame | One exposure and its header facts, such as time, exposure length, filter and camera. | The capture software writes the file. The app measures it. |
| Stack | One combined image from many frames, for one setup and filter. | [Stacking](../pipelines/stacking.md). |
| Plate solution | Where the image points, its pixel size on the sky and its rotation. | [Plate solving](../pipelines/astrometry.md). |
| Star | One star in a stack: names, sky position, catalog match and measurements. | Star matching, then [photometry](../pipelines/photometry.md) and [spectroscopy](../pipelines/spectroscopy.md). |
| Light curve | A star's brightness over time, with an uncertainty for each point. | Photometry. |
| Spectrum | A star's light by wavelength, with its best-matching star type. | Spectroscopy. |
| Quality measurement | One measured number about a frame, stack or run, with an uncertainty and a label: measured, assumed or not measured. | Every step. See [quality checks](judging_quality.md). |
| Equipment setup | The telescope, camera, filter wheel and mount used together. A grating counts as a filter. | The user, once. |
| Observation plan | The intended capture: a field, framing and rows of exposures. | Planning. |

## Session types

An observing session is the live night, run by observatory control. An imaging night is a group of frames taken on the same date. Image processing uses it and does not require the telescope.

## Data flow

1. The night produces frames. Each is stored with its equipment setup and header facts, and the app measures each one.
2. Light frames and calibration frames become a stack.
3. Plate solving gives the stack a sky map.
4. Stars in the stack are matched to a catalog.
5. A normal stack gives each star a light curve. A grating stack gives each star a spectrum.

Each step keeps the results of the previous step. A star names its stack, and the stack names its frames and setup, so a result can be traced back.

## Related pages

- [Overview](overview.md)
- [Quality checks](judging_quality.md)
- [Glossary](../Glossary.md)
