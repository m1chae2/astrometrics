# Sky position: can the data answer the question?

This stage counts the nights and measurements in each part of the sky that the telescope can reach. It counts nights, not only frames, because all frames of one night share the same air.

It lists the parts that too few nights reached. Such a part is not a good part of the sky; it has not been tried. Guiding from nights with a failed calibration or a weak guide star is left out. With too few nights in total, the later stages do not run.

| File | Purpose |
| --- | --- |
| `assess_sky_input_quality.py` | Counts the nights and measurements |

Next stage: [Processing](../processing/README.md). Overview: [Sky-position analysis](../README.md).
