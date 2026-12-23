# Quality models

This folder defines the records that say how good a frame, a stack or a result is. They only hold numbers and outcomes. The pipelines make the measurements, and the observatory library gives the advice.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## Files

| File | Purpose |
| --- | --- |
| `measurement.py` | One stored measurement: what was measured, on what, and how surely |
| `metric_spec.py`, `check_spec.py`, `limit.py` | Declare what a measurement or a check means, and where a limit comes from |
| `capture_setting.py`, `calibration_identities.py` | The camera settings of a measurement, and the calibration files behind a stack |
| `gate_result.py`, `quality_summary.py` | The checks of one pipeline run, and its record. The record is private to the library |
| `astrometry_quality.py`, `photometry_quality.py`, `spectroscopy_quality.py` | The checks of one star |
| `product_quality.py` | The `quality` of a stack and a light curve: plain numbers with a headline and a print-out. A frame and a spectrum use the same base |
| `quality_reports.py`, `folder_measurement.py`, `frame_measurement_summary.py` | Reports about frames and stacks, and the count of what a measuring run did |
| `image_measurements.py`, `detections.py`, `star_profile.py`, `position_mapping.py` | Measurements of one image: the sky, the stars, one star's shape, and the same place in another image |
| `frame_status.py`, `excluded_frames.py`, `blink_pair.py` | Whether a frame is in the stack, why it was set aside, and a normal frame to compare it with |
| `subset_stacks.py`, `aperture_record.py`, `stack_comparison.py` | The noise of partial stacks, and the comparison of two stacks |
| `row_frames.py` | The file behind a stored measurement |

## What to know

- A stored measurement that was not made says so, with a reason. It is never replaced by a default number.
- The `quality` of a product holds only numbers, and `None` for one that was not measured. Its limits and warnings are the checks of the job that made it.
- A check that could not run is "not checked", never "passed".
- An assumed value must name its source.
- The calibration files of a stack are stored by name and date, so a reader can see which one changed between two stacks.

## Related pages

- [Quality checks](../../../documentation/introduction/judging_quality.md)
- [Models](../README.md)
- [Quality models of the observatory library](../../../wayfindinglib/models/quality/README.md)
