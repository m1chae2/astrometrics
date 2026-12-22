# Capture: what do the frames show?

This stage measures the light frames of a night.

- **Overexposure.** For each target and exposure length, it counts the frames with overexposed stars. An exposure length counts as too long only when many of its frames are affected, because one frame can hold a cosmic ray or a satellite streak. Imaging and spectral frames are kept apart.
- **Star quality.** It finds the typical width and roundness of the stars in the imaging frames. Very short exposures are left out, because guiding errors do not show in them.
- **Use of time.** It compares the total exposure time with the length of the night. The number is for information and has no limit.

| File | Purpose |
| --- | --- |
| `measure_capture_performance.py` | Makes these measurements |

Next stage: [Post-processing](../post_processing/README.md). Overview: [Capture analysis](../README.md).
