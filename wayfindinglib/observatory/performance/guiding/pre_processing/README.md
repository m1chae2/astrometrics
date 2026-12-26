# Guiding: is the data good?

This stage checks how the guide data was gathered. With a lost guide star or a bad calibration, the guiding error says little about the mount, so this comes first.

It checks:

- **Lost frames.** How often the guider lost its star.
- **Excursions.** How often the error was far too large for ordinary noise, for example after a lock on the wrong star.
- **Guide star.** How bright the star was and how clearly it stood out from the noise.
- **Calibration.** Whether the measured speed of the mount is right. A speed above the speed of the sky is impossible. A speed far from the one the same equipment usually measures is also wrong. The declination speed should stay about the same. The right ascension speed is corrected for where the telescope pointed, and is not judged near the celestial pole. A refused calibration is not used to work out drift.
- **Equipment.** Whether the log and the settings describe the same guide equipment.

Most limits come from earlier nights of the same equipment. Without enough history a check gives no verdict. With too few samples, the later stages do not run.

| File | Purpose |
| --- | --- |
| `assess_guiding_input_quality.py` | Runs these checks |

Next stage: [Processing](../processing/README.md). Overview: [Guiding analysis](../README.md).
