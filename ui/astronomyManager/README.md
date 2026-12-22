# Astronomy Manager

This folder holds the Astronomy Manager display. It shows the results of the analysis pipelines one star at a time: the star's spectrum, its light curve, and what the library concluded from them. The display only shows stored results. It does not analyze spectra itself.

Terms are defined in the [glossary](../../documentation/Glossary.md). This document also defines each term the first time it appears.

## How it works

1. **Choose a star.** The left column lists stars by target, by spectral class or by feature, such as an emission line. When a target opens, the display picks the first star that has a spectrum or photometry, so the screen is not empty when there is data. It remembers the star the user picked for each target.
2. **Load the star.** The display reads the star's record from the backend and keeps a copy. If the user moves to another star before the answer arrives, the old request is canceled. When a job changes the target, the star is read again and stays open.
3. **Show the results.** The center shows a summary card, the spectrum and the light curve. The right column lists the findings in short rows. The spectrum chart scales each curve so that a star and a reference spectrum can be compared. This changes only the picture, not the stored data.

Other displays can ask this one to open a star. When the user came from a star in Image Processing, the Back to image button returns to the same view.

## Files

| Path | What it holds |
| --- | --- |
| `AstronomyManager.tsx` | The display: its layout, the current selection and requests from other displays |
| `components/` | The summary card, the spectrum chart, the light curve chart and the Stellar Analysis column |
| `hooks/` | Reading the target list, the star lists and the open star |
| `utils/` | Opening a star sent by another display, and the Back to image button |
| `styles/` | The stylesheets |
| `tests/` | The tests |

## Links

- [Astronomy Manager in the user guide](../../documentation/user_interface/manual/astronomy_manager.md)
- [Spectroscopy](../../documentation/pipelines/spectroscopy.md) and [Photometry](../../documentation/pipelines/photometry.md)
- [Shared components](../common/components/README.md)
- [Shared utilities](../common/utils/README.md), which explain how displays send requests to each other
