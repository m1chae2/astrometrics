# Capture analysis

This folder says how the camera did on one observing night. It asks whether all frames arrived, whether many exposures were cancelled, whether the camera kept its temperature, and how much of the night was spent exposing. How good the pictures are is in the quality of each frame and stack.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

1. **[Pre-processing](pre_processing/README.md)** checks that the frames are complete.
2. **[Processing](processing/README.md)** measures the use of time.
3. **[Post-processing](post_processing/README.md)** says what should change.

| File | Purpose |
| --- | --- |
| `pipeline.py` | Runs the three stages and builds the summary of the night |

Related pages: [Session analysis](../README.md) and [Images and calibration](../../../../documentation/basics/images_and_calibration.md).
