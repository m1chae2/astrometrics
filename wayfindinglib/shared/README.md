# Analytics

This folder holds the calculations that turn records of the observatory into numbers and answers. The records are frames, guide logs, plate solves and Ekos sessions. The answers are, for example, how much of an observation was taken, how well the mount tracked, and what a normal night looks like for this equipment. The folder is separate from the code that runs the telescope, so the same calculation works on an old night and on the night in progress.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## What the calculations do

1. **Share the frames.** One set of rules decides which observation each frame belongs to, also when a target was photographed twice in one night. The status, the counts and the exposures still to take all use it, so they always agree. A frame that the stacking pipeline set aside stays with its observation but does not complete it.
2. **Suggest observations.** The library suggests more exposures when they would make a target's image clearly less noisy. This folder forecasts the gain. A dismissed suggestion stays away until the stack changes.
3. **Measure the mount.** Guide logs and plate solves show how the mount moves without guiding, how it points across the sky and where it is likely to trail.
4. **Set the limits.** The performance envelope holds the limits that separate a normal night from an unusual one. They come from the equipment and its earlier nights, so they follow a change of equipment.
5. **Check the calibration.** Each target is checked for missing or poor darks, flats and bias frames. What is wrong goes on tonight's checklist.
6. **Model the sky and the stacks.** The [result quality](../observatory/performance/RESULT_QUALITY.md) folder predicts the sky and what more exposure would do.

## Files

| File | Purpose |
| --- | --- |
| `frame_sharing.py` | Decides which frames belong to which observation |
| `observation_reading.py` | Gives an observation its counts and status, and gives new nights an observation |
| `remaining_time.py` | Says how long an observation still takes by the clock |
| `capture_history.py` | Reads the light frames of the equipment and their star widths |
| `camera_profiles.py` | Finds the noise profile of a camera from any spelling of its name |
| `performance_envelope.py`, `envelope_assembly.py` | Work out the limits of the equipment, and gather the records they need |
| `alignment_sessions.py` | Groups plate solves by target and measures drift and jitter |
| `pointing_model.py` | Finds the causes of the mount's pointing error |
| `unguided_mount_error.py` | Rebuilds the error the mount would have without guiding |
| `guiding_spectrum.py` | Finds repeating errors that guiding left behind |
| `guide_exposure_ladder.py` | Finds the shortest useful exposure of the guide camera |
| `guide_pulses.py`, `line_fit.py` | Hold small shared calculations for guiding and drift |
| `tracking_risk.py` | Scores how risky each part of the sky is for tracking |
| `night_index.py`, `data_versions.py` | List the recorded nights and tell when a kept result is out of date |
| `alignment_tuning.py`, `basis_tuning.py`, `tuning_support.py` | Work out tuned values from the observatory's own records |
| `calibration_checklist.py` | Finds the darks, flats and bias frames to take |
| `star_definitions.py` | Keeps star widths measured in two ways apart |
| `result_quality/` | Predicts the sky and the gain of more exposure, and holds the findings of a night |

## Related pages

- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Quality checks](../../documentation/introduction/judging_quality.md)
- [Session analysis](../observatory/performance/README.md)
