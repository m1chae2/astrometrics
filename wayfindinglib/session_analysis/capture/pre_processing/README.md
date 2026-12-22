# Capture: is the data good?

This stage checks how the frames of a night were gathered. A night with missing frames tells only part of the story, so this comes first.

It checks:

- **Missing frames.** Each light exposure that Ekos finished should have a frame in the library. The two are matched by time. Dark, bias and flat exposures are counted apart. An exposure of unknown kind is reported but never counted as missing.
- **Cancelled exposures.** The share of cancelled exposures is compared with earlier nights.
- **Missing measurements.** A frame that lacks a measurement cannot be judged on it.
- **Sensor temperature.** Dark frames fit only light frames taken at about the same temperature, so the spread over the night matters.

With too few light frames, the later stages do not run.

| File | Purpose |
| --- | --- |
| `assess_capture_input_quality.py` | Runs these checks |

Next stage: [Processing](../processing/README.md). Overview: [Capture analysis](../README.md).
