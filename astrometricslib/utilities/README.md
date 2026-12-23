# Utilities

This folder holds small helpers that several parts of the image library use and that belong to no single pipeline. Tools that both libraries share are in the [foundation](../foundation/README.md) folder.

Terms are defined in the [glossary](../../documentation/Glossary.md).

| File | Purpose |
| --- | --- |
| `exceptions.py` | The errors that only this library raises, and lists of the errors that bad data or an online service can cause |
| `coordinate_parsing.py` | Reads a sky position written as text |
| `observing_night.py` | Names the night a moment belongs to. A night that passes midnight keeps one name |
| `iso_text.py`, `camera_setting_text.py` | Write camera settings the same way every time, so equal settings compare as equal |
| `target_classification.py`, `solar_system_targets.py`, `target_object_category.py` | Tell what kind of object a target is, from its name or its SIMBAD type |
| `target_kind.py` | Names the kind of a target in plain words, such as "Planetary nebula" |
| `target_shape.py` | Gives the length, width and direction of a galaxy or nebula, only for drawing it |
| `frame_identity.py` | Names a frame and tells whether it was taken through the grating |
| `stack_labels.py`, `stack_preview_path.py` | Find the star names and the pictures that belong to a stack |
| `gaia_record_ids.py`, `table_cells.py` | Write a Gaia star's id, and read a number from a catalog table |
| `light_curve_quality.py` | Works out how good a light curve is from all of its points |
| `robust_statistics.py` | Measures the spread of values so that a few wild ones hardly matter |
| `rejection_thresholds.py`, `stack_filter_floor.py` | Keep a small stack from throwing out good pixels or too many frames |
| `concurrency.py`, `parallel_batch.py` | Decide how many processes the computer can carry, and share the work among them |
| `garbage_collection.py` | Pauses Python's memory clean-up during a step that makes millions of objects, where it only costs time |
| `spectroscopy_models.py` | The settings of the camera and grating for spectroscopy |

## Related pages

- [Foundation](../foundation/README.md)
- [Shared pipeline code](../pipelines/shared/README.md)
