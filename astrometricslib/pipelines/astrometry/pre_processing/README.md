# Astrometry pre-processing

This stage finds points of light in an image and measures how sharp they look. It works on pixels only and knows nothing about catalogs or names. Photometry, spectroscopy and asteroid detection use the same star finder.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Take off the sky.** The sky varies across a frame, and the glow of a nebula could be taken for stars.
2. **Search for stars.** A small star-shaped pattern is slid over the image, and each place that fits becomes a candidate.
3. **Look again for very bright stars.** A very bright star is wide and flat on top, so the first search can miss it. A second search uses a wider pattern.
4. **Remove doubles.** Two finds on the same star become one.
5. **Measure the sharpness when it is needed.** A bell-shaped curve is fitted to bright stars, and the usual width is reported. Saturated stars are left out, because their flat tops read too wide.

Two different widths are measured here. The star width says how sharp the image is. A second number, the spread of all the light around a star, only sets the size of the search pattern and is never reported as a star width. Widths from different programs do not agree exactly, so compare only widths measured in the same way.

## Files

| File | Purpose |
| --- | --- |
| `source_detection.py` | Finds the stars and removes doubles |
| `fwhm.py` | Measures the star width and the size of the search pattern |

## Related pages

- [Astrometry](../../../../documentation/pipelines/astrometry.md)
- [Astrometry pipeline](../README.md)
- [Processing](../processing/README.md), the next stage
