# Guiding: what does the data show?

This stage measures how well the mount tracked during a night.

- **Guiding error.** How far the guide star wandered from its place, in right ascension and declination. Excursions are left out, and a second number that includes them shows how much they matter.
- **Wider stars.** How much this error widens the stars in the frames.
- **Declination corrections.** How far the guider moved the mount in declination over time. This describes the guider and is not a measure of polar alignment.
- **Exposure length.** For each exposure length in use, how often guiding stayed clean for a whole exposure: the star was not lost, nothing jumped and the error stayed small. This is worked out from the guide log, not from the frames.

The error is also kept for each guiding run with its place in the sky, so that the [sky analysis](../../sky/README.md) can compare nights.

| File | Purpose |
| --- | --- |
| `measure_guiding_performance.py` | Measures the guiding error and its effects |
| `measure_exposure_feasibility.py` | Finds how long an exposure the guiding allows |

Next stage: [Post-processing](../post_processing/README.md). Overview: [Guiding analysis](../README.md).
