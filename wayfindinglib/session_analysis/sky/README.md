# Sky-position analysis

This folder asks whether the equipment works worse in some part of the sky. Low in the sky, light crosses more air. In one direction there may be a building or warm ground. The mount may also track differently on each side of its pier. The analysis compares star width, star roundness and guiding error, and it uses all recorded nights together, because one night covers only a small part of the sky.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

1. **[Pre-processing](pre_processing/README.md)** checks which parts of the sky have enough nights.
2. **[Processing](processing/README.md)** compares the parts.
3. **[Post-processing](post_processing/README.md)** says what should change.

Conditions change more from night to night than from one part of the sky to another. Each measurement is therefore compared with its own night, and a night counts only if it covered at least two parts of the sky.

The analysis cannot fully separate altitude from the time of night. Targets sink as the night goes on, so a poor low part of the sky may be a poor hour.

| File | Purpose |
| --- | --- |
| `pipeline.py` | Runs the three stages and builds the summary |
| `sky_bins.py` | Divides the sky by altitude, direction and side of the pier |

Related pages: [Session analysis](../README.md) and [Sky positions](../../../documentation/basics/sky_positions.md).
