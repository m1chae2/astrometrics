# Quality checks

Each pipeline tests its own results and reports when a result may be statistically weak. This page explains the principle of quality checks, warnings and the handling of missing data.

## Principle

Each pipeline compares what it received with what it produced and runs quality checks on its result. A quality check is a pass or fail test, such as whether stars are as sharp as expected. The limits of a check depend on the equipment, because a star width that is acceptable for one telescope may be poor for another.

## Warnings

A pipeline reports a failed quality check as a warning. A warning states:

- The finding, such as "stars are wider than usual".
- The measurements behind the finding and the limit that was crossed.
- The kind of action that might help, such as refocusing or taking new flat frames.

The app shows the warning beside the result it concerns.

## Missing data

When too few frames exist or a needed measurement is missing, the pipeline reports "not enough data" and names the missing item. It does not estimate, and the app does not count the result as a pass.

## Summary

- A quality check is a pass or fail test with limits that depend on the equipment.
- A failed check is shown as a warning with the finding, the measurements and a suggested action.
- Missing data is reported as "not enough data" and is never estimated or counted as a pass.

## Sections

- [Stored data](stored_data.md)
- [Overview](overview.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Stacking](../pipelines/stacking.md)
- [Glossary](../Glossary.md)
