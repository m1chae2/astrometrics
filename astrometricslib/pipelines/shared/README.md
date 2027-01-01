# Shared pipeline code

This folder holds code that more than one pipeline uses, so that each rule exists once. Nothing here runs on its own.

The folder sits below the pipelines and never imports one of them. When shared code needs something from a pipeline, the caller hands it in. An automatic test checks this. Code that only one pipeline uses belongs in that pipeline.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## What it covers

**Frames and equipment.** Frames are found on disk, read into records and sorted by camera, optic and filter. One analysis uses the frames of one camera and one optic, and it reports the frames it leaves out. A folder of set-aside frames and the backup of an old stack are never read as input.

**Sky positions.** A target gets its position from its name, not from the center of an image. A raw frame gets its sky map from its stack. A plate solution is trusted only when the header says the image was solved, because the camera software also writes a rough position from the mount.

**Stars and catalogs.** Every pipeline saves its stars in the same way. Two names for one star become one record. What was measured is kept apart from what a catalog says. Catalogs on this computer are read first, and stored answers are used when a service cannot be reached.

**Targets and jobs.** The records of targets, frames and jobs are read and changed here. A save writes only what changed, so two programs do not undo each other's work.

**Pictures.** Images are stretched for the screen the same way everywhere.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`quality/`](quality/README.md) | Measures the quality of images and stores the numbers |
| `frame_scanning.py`, `frame_grouping.py`, `frame_optics.py`, `frame_choice.py`, `target_frames.py` | Find, sort, choose and delete frames |
| `camera_selection.py`, `optic_selection.py`, `filter_selection.py`, `camera_passes.py`, `analysis_configuration.py` | Keep a run to one camera, optic and filter |
| `equipment.py`, `applied_camera_profile.py`, `basis_tuning.py` | Match frames to the equipment and its camera profile |
| `session_identification.py`, `target_sessions.py`, `analysis_context.py` | Group frames by night, name their stars and pass results between steps |
| `registration_record.py`, `frame_orientation.py`, `frame_star_match.py`, `position_mapping.py` | Record how frames were lined up and carry positions between images |
| `header_wcs.py`, `quarter_turn_wcs.py`, `angles.py`, `airmass.py` | Read plate solutions, turn them, and calculate angles and airmass |
| `target_position.py`, `target_center_hint.py`, `name_resolution.py` | Find the position of a target |
| `target_records.py`, `target_overview.py`, `stack_entries.py` | Keep and list the targets and their stacks |
| `target_deletion.py`, `confirmed_delete.py` | Delete a target with its results, never a frame, and list what goes first |
| `star_recording.py`, `star_catalog_queries.py`, `star_analysis.py`, `star_kinds.py` | Save and find stars, and group spectral types |
| `catalog_star_identity.py`, `catalog_values_from_rows.py`, `simbad_object_types.py`, `local_star_names.py` | Decide which star is which and read catalog values |
| `variable_star_catalogs.py`, `stored_variability.py`, `gaia_star_colors.py`, `field_object_catalog.py` | Ask catalogs about variable stars, star colors, and galaxies and nebulae |
| `catalog_status.py`, `optional_catalogs.py` | Say which catalogs are on the disk and carry on without a missing one |
| `star_finding.py`, `neighbor_masking.py`, `binned_sky_plane.py` | Find stars, mask neighbors and fit the sky |
| `image_conversions.py`, `image_scaling.py`, `star_overlay.py` | Draw images and place star labels |
| `stack_preview_path.py`, `previous_stack_path.py`, `set_aside_path.py`, `stack_sidecar.py` | Name the files and folders that go with a stack |
| `job_history.py`, `provenance_recording.py`, `data_version_texts.py` | Read past jobs, note which job made a result and say which targets changed |
| `unsaved_library.py` | Makes the temporary copy of the library that a run with `save=False` works on |
| `api_arguments.py` | Checks the arguments of the public calls |

## Related pages

- [Pipelines](../README.md)
- [What the app stores](../../../documentation/introduction/stored_data.md)
- [Storage](../../foundation/storage/README.md)
- [Drivers](../../_internal/drivers/README.md), which ask the outside services
