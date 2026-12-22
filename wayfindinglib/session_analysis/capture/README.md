# Capture analysis

This folder judges the frames of one observing night. It asks whether all frames arrived, whether stars are overexposed and whether the stars are as sharp as on earlier nights. It measures no pixels itself. The pipelines measured each frame when it arrived, and the analysis reads those numbers.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

1. **[Pre-processing](pre_processing/README.md)** checks that the frames are complete.
2. **[Processing](processing/README.md)** measures overexposure, star quality and the use of time.
3. **[Post-processing](post_processing/README.md)** says what should change.

For imaging frames, overexposed stars are reported but give no advice. The brightest stars of a deep field are overexposed at any useful exposure, and a shorter exposure would lose the faint target.

| File | Purpose |
| --- | --- |
| `pipeline.py` | Runs the three stages and builds the summary of the night |
| `limits.py` | Reads the limits for overexposure and dark frames that the pipelines use |

Related pages: [Session analysis](../README.md) and [Images and calibration](../../../documentation/basics/images_and_calibration.md).
