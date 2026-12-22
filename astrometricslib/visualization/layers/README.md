# Visualization layers

This folder holds the layers of the interactive star field. Each file draws one thing, so a chart can combine the ones it needs.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

| File | What it draws |
| --- | --- |
| `image_overlay.py` | The image itself, with the brightness range cut so that a few bright stars do not hide the rest |
| `star_overlay.py` | A circle and a name on each star |
| `star_selection_overlay.py` | A cross on the selected star |
| `photometry_overlay.py` | A star's light curve, and how strongly each period fits it |
| `spectrum_overlay.py` | A star's spectrum with its lines |
| `dispersion_overlay.py` | The boxes in which the spectra were read |
| `track_overlay.py` | The path of a possible asteroid. Its positions come from several frames, so they are first moved onto the image shown |

## Related pages

- [Visualization](../README.md)
