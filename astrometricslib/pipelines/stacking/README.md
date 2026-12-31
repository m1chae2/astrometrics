# Stacking

This folder holds the stacking pipeline. It combines many frames of one target into one image, the *stack*. Light from the sky adds up from frame to frame and random noise mostly cancels, so a stack shows fainter detail than any single frame. The program Siril does the main work. The code here chooses the frames, handles what Siril cannot, and judges the result.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

1. **Choose the frames.** A stack holds frames of one kind (images or spectra), one camera, one optic and one filter, because other frames differ in scale and noise.
2. **Check the frames.** Each frame is compared with the others of its night. Frames with clouds, trailed stars or a pointing off the target are moved to a folder beside the originals, with the reason. A frame can be put back as long as the record of where it came from exists. A frame put back is used in every later stack, whatever a check finds on it. The stack's warnings name what it failed. A run with `save=False` leaves the bad frames out and moves none.
3. **Skip a stack that would not change.** Each stack has a record of what it was made from. When nothing differs, the stack is kept.
4. **Stack each exposure length.** Each length needs its own dark frames, so it forms a group with its own stack. Siril removes the flaws of the camera, lines up the frames and averages them. It rejects pixel values far from the rest, such as satellite streaks.
5. **Combine the groups.** The group stacks are lined up, put on one brightness scale and averaged. A group that cannot be lined up, or whose brightness does not fit, is left out with a warning. Thinly covered edges are trimmed.
6. **Judge the stack.** Sharpness and noise are measured. A failed check is a warning, and the stack is kept.
7. **Turn the stack.** A quarter turn puts north near the top without changing a pixel value.
8. **Make the preview.** A stretched picture is saved beside the stack for people to look at. No measurement uses it.

Spectral frames, taken through a grating, skip the check for clouds and trails, because a spectrum looks like a trailed star. They are lined up by comparing the images, because they hold no usable star pattern.

The pipeline can also say what a stack would do with its frames. It uses the same rules and changes nothing. A new stack keeps the one it replaces as a backup.

This folder also measures light frames and calibration frames in the background and stores the numbers. A frame is measured again only when it, or the set of measurements, changes.

## Forecasts

The pipeline can also say what more exposure would do for a stack, before you take it. Twice the exposure cuts the random part of the noise by about 29 percent. The part that is the same in every frame stays, so a stack that is much noisier than its frames predict gains little. The forecast uses stored numbers and opens no frame.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`pre_processing/`](pre_processing/README.md) | Checks the frames and the calibration frames |
| [`processing/`](processing/README.md) | Lines up and combines the exposure groups |
| [`post_processing/`](post_processing/README.md) | Judges the stack and makes the preview |
| `stack_request.py`, `stage.py`, `stack_run_context.py` | Choose the frames and run the steps in order |
| `stack_runner.py`, `stack_settings.py` | Run Siril on each group and combine the groups |
| `stage_progress.py`, `notice_reasons.py`, `metrics.py` | Show progress, word the warnings and declare the measurements |
| `frame_screening.py`, `stack_prediction.py` | Check the frames and say what a stack would do |
| `noise_forecast.py` | Says what more or less exposure would do for a stack, and where its exposure target is |
| `noise_curve.py` | Measures how much each doubling of the frames helped |
| `frame_queries.py`, `frame_status.py` | List a target's frames and say what happened to each |
| `frame_changes.py` | Add and measure frames, and put set-aside frames back |
| `live_check.py` | Says what is wrong with a new picture as soon as it arrives |
| `frame_measurement_run.py` | Measures the light frames of a target |
| `calibration_catalog.py`, `calibration_changes.py`, `exact_bias_frames.py` | List, match, add, measure and delete calibration frames |
| `calibration_measurement_run.py`, `dark_defect_run.py`, `sensor_noise_run.py` | Measure dark and bias frames and the noise of a camera |
| `calibration_health.py`, `fwhm_sampling.py`, `registration_records.py` | Check a new stack for blank areas, sharpness and alignment |
| `building_blocks.py`, `position_following.py` | Find the stars of an image, and follow a position between images |

## Related pages

- [Stacking](../../../documentation/pipelines/stacking.md)
- [Images and calibration](../../../documentation/basics/images_and_calibration.md)
- [Pipelines](../README.md)
- [Drivers](../../_internal/drivers/README.md), which run Siril
