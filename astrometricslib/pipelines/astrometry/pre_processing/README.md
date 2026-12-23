# Astrometry pre-processing

This stage finds points of light in an image. It works on pixels only and knows nothing about catalogs or names. Photometry, spectroscopy and asteroid detection use the same star finder.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Take off the sky.** The sky varies across a frame, and the glow of a nebula could be taken for stars.
2. **Search for stars.** A small star-shaped pattern is slid over the image, and each place that fits becomes a candidate.
3. **Look again for very bright stars.** A very bright star is wide and flat on top, so the first search can miss it. A second search uses a wider pattern.
4. **Remove doubles.** Two finds on the same star become one.

Two numbers here look like a star width, but neither is reported as one. The spread of all the light around a star sets the size of the search pattern. A curve fitted to bright stars sets the size of the circles that measure the noise of a stack. The star width of an image comes from Siril (see [shared quality measurements](../../shared/quality/README.md)).

## Files

| File | Purpose |
| --- | --- |
| `source_detection.py` | Finds the stars and removes doubles |
| `fwhm.py` | Measures the size of the search pattern and of the noise circles |

## Related pages

- [Astrometry](../../../../documentation/pipelines/astrometry.md)
- [Astrometry pipeline](../README.md)
- [Processing](../processing/README.md), the next stage
