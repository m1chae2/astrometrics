# Shared quality measurements

This folder measures how good an image or a set of frames is, and stores the numbers. It measures and does not advise. Each number has one definition, so numbers from two pipelines can be compared.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## How it works

1. **Declare.** Every measurement is declared once, with its unit, its meaning and the code that makes it. A name says how the number was made. Two kinds of star width have two names, because their values differ.
2. **Measure.** A light frame is read once. The result covers the width and shape of its stars, the brightness and noise of the sky, the noise of the camera and the temperatures. Dark and bias frames get their own set. A slow frame has a time limit, so it cannot hold up the rest.
3. **Say what is missing.** A number that cannot be measured is stored as not measured, with the reason. It is never replaced by a usual value. A number that rests on a guess is marked as assumed.
4. **Store.** One gate checks each number against its declaration before it is stored. A failure while storing is logged and never stops a pipeline.

A pipeline also stores its checks here. A *notice* is a warning that belongs to no check, such as a camera with no profile. The warnings of a job list both.

Raw frames can also be checked before they enter the library. Each frame is compared with the others of its batch, so the limits fit the telescope and the night.

## Files

| File | Purpose |
| --- | --- |
| `metrics.py`, `metric_registry.py` | Declare the frame measurements and gather those of all pipelines |
| `record_measurements.py`, `pipeline_measurements.py`, `stored_measurements.py` | Check, store and read the numbers |
| `notices.py`, `frame_notices.py` | Build the warnings that belong to no check |
| `quality_class_generator.py` | Writes the quality classes of the models from the declarations |
| `frame_measurement.py`, `time_budget.py` | Measure one light frame within a time limit |
| `calibration_frame_measurement.py`, `dark_defect_measurement.py` | Measure a dark or bias frame, and find particle hits and tracks in a dark |
| `star_profile_fitting.py`, `star_width_labels.py`, `quality_metrics.py` | Measure star widths and shapes and name the method |
| `star_profile.py`, `star_ring.py` | Measure one star, and the light around it |
| `background_measurement.py`, `sky_electrons.py` | Measure the sky |
| `saturation.py`, `clipped_frames.py` | Find pixels that are too bright, and frames cut off at zero |
| `raw_frame_check.py`, `frame_trends.py`, `trend_tuning.py` | Check a batch of raw frames and find slow changes across it |
| `frame_selection.py`, `frame_statistics.py` | Choose and count the frames to measure |

## Related pages

- [Quality checks](../../../../documentation/introduction/judging_quality.md)
- [Shared code](../README.md)
- [Result quality](../../../../wayfindinglib/analytics/result_quality/README.md), which turns the numbers into advice
