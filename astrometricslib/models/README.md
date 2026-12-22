# Models

This folder defines the records that the pipelines make, store and return, such as a target, a star or a spectrum. A record checks its own fields when it is made, so a wrong value is found early. The records only hold data. The calculations are in the [pipelines](../pipelines/README.md).

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Files

| Folder or file | Purpose |
| --- | --- |
| `target.py` | A target with its position, its catalog values, its frames and its stacks |
| `stellar_source.py` | A star, and the limits that decide how well its spectrum fits a type |
| `light_curve.py` | A star's brightness over time, and whether it varies |
| `stellar_spectrum.py`, `spectrum_records.py`, `spectral_cross_checks.py`, `measured_line_spread.py`, `wavelength_scale.py` | A star's spectrum, how it was read and corrected, and how good its wavelengths are |
| `catalog_values.py`, `known_variability.py` | What the catalogs say about a star |
| `observatory_configuration.py` | The telescope, camera and other equipment, and sets of them used together |
| `camera_profile.py`, `applied_camera_profile.py`, `sensor_noise_measurement.py` | The properties of a camera, the copy that a result keeps, and a measurement of its noise |
| `calibration_inventory.py`, `calibration_ingest.py`, `spectroscopy_calibration.py` | The calibration frames in the library, their checks, and the calibration of the grating |
| `moving_object.py`, `moving_object_config.py` | A possible asteroid, and the settings of the search |
| `processing_results.py`, `plate_solution.py`, `stack_identification.py` | What a pipeline run returns, where an image points, and the star names of a stack |
| `catalog_queries.py`, `star_catalog.py`, `job_queries.py`, `resolution.py`, `field_centers.py`, `image_deletion.py`, `catalog_status.py`, `delete_result.py`, `reindex_report.py`, `page.py` | The answers to searches and other questions |
| `provenance.py` | Which run, with which version and inputs, made a result |
| `tuned_parameter.py` | A tuned number, with its source and the evidence for it |
| `sky_position.py`, `astropy_fields.py` | A place on the sky, and fields that hold Astropy values |
| [`quality/`](quality/README.md) | The records of quality |

## What to know

- Catalog values are kept apart from what we measured, and are never mixed into it.
- A value that the file or the catalogs do not give stays empty. It is never replaced by a usual value.
- A frame and a stack name their set of equipment. The telescope is read from there. The total exposure of a target is added up from its frames.
- "Unknown" is not the same as "not variable". Unknown means that no catalog was asked.
- Large parts of a star, such as its light curve and spectra, are read from the library when they are first used.
- The gain and read noise of a camera belong to one exact setting. A frame with another setting uses them only where that is known to be safe, and the record says so.
- The calibration records here and those of the observatory library share names but have different fields.

## Related pages

- [Stored data](../../documentation/introduction/stored_data.md)
- [Public interface](../api/README.md)
- [Models of the observatory library](../../wayfindinglib/models/README.md)
