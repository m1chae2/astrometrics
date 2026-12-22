# Sky position: how does each part compare?

This stage compares each part of the sky with the rest of the same nights.

1. Each measurement is divided by the typical value of its night. This removes the difference between good and bad nights.
2. Each part of the sky gets one value per night. A night that saw only one part has nothing to compare and is left out.
3. A part with enough nights is judged. It counts as poor only when the difference is both large enough to matter and clearly larger than chance.

When stars are wide low in the sky, the stage also suggests a minimum altitude.

| File | Purpose |
| --- | --- |
| `measure_sky_performance.py` | Makes the comparison |

Next stage: [Post-processing](../post_processing/README.md). Overview: [Sky-position analysis](../README.md).
