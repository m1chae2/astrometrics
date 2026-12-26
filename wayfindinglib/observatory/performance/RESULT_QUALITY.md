# Result quality

This folder holds what the suggestions and the review of a night know about frames: how bright the sky will be, what more exposure would do for a stack, how long exposures take by the clock, and how the focus moves with temperature. Everything is worked out on each request, because a stored answer would be wrong as soon as the equipment changed.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

1. **Read the inputs.** The frames with their settings and their sky, and the observing site, are collected in one place.
2. **Model the sky.** The brightness of the sky is fitted to the user's own frames, with one part for the height of the target and one for the Moon. Too few nights give no model.
3. **Forecast the noise.** The forecast says how much more frames would reduce the noise of a stack. Noise that stays the same in every frame sets a floor that more frames cannot pass. When the floor is not known, the forecast is marked as the best case.
4. **Say what was found in a night.** Each finding about guiding, capture and focus has one row in a table, with its wording and how well it is supported. Each has a technical text and a plain text; the app shows the plain one. The advice never asks for new equipment.

## Files

| File | Purpose |
| --- | --- |
| `library_inputs.py`, `frame_observations.py` | Read the site, the frames and the sky models from the library |
| `sky_model.py`, `sky_geometry.py`, `moon_extinction_tuning.py` | Model the brightness of the sky from the user's own frames |
| `stack_frames.py` | Reads which frames a stack holds and asks what more exposure would do |
| `capture_overheads.py` | Measures the time spent between exposures |
| `allowed_capture_values.py` | Says which camera settings a plan may ask for |
| `focus_drift.py` | Finds how temperature moves the focus |
| `session_rules.py`, `plain_text.py` | Hold the findings of a night and help write their plain text |

## Related pages

- [Quality checks](../../../documentation/introduction/judging_quality.md)
- [Monitoring, control and planning](../../../documentation/observatory/planning_control_review.md)
- [Quality models](../../models/quality/README.md)
- [Analytics](../../shared/README.md)
