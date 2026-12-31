# Scripts

This folder holds scripts that a person runs by hand: processing many targets, care of the library, backups, and checks of the pipelines against real data. The library itself never uses them. Code that two scripts need belongs in the library, because a script never imports another script.

Terms are defined in the [glossary](../../documentation/Glossary.md).

Run a script by its name. The text at the top of each file explains its options:

```bash
.venv/bin/python -m astrometricslib.scripts.<name>
```

**Safety.** Close the app before a script changes the library. Scripts marked † change nothing unless you add `--apply`.

## Processing targets

| Script | When to use it |
| --- | --- |
| `run_all_target_processing` | To run every pipeline on all targets. See the options below |
| `rebuild_stacks` † | To find outdated stacks and make them again |
| `backfill_stack_previews` † | To make pictures for stacks that have none |
| `reindex_all_targets --apply` | After moving files. It drops the records of missing files, so attach the frames drive first. Without `--apply` it changes nothing |
| `recompute_spectral_analysis` † | After a change to the spectral analysis, to update stored spectra |

```bash
.venv/bin/python -m astrometricslib.scripts.run_all_target_processing --dry-run
.venv/bin/python -m astrometricslib.scripts.run_all_target_processing --stack-only --force-restack \
  --progress-file progress.jsonl --review-list review.csv
```

The first command only lists the work. The second stacks everything again and can be stopped and continued. `--skip-targets-from` reads a list such as `skip_targets.txt`, which names targets that cannot be stacked.

## Care of the library

| Script | When to use it |
| --- | --- |
| `migrate_library` † | Once, after an update that needs a new [library layout](../../documentation/Installation.md#move-the-library-to-the-new-layout). It makes a backup, then deletes stored values the app no longer uses and old asteroid candidates that name no stack |
| `restore_excluded_frames` † | To put back frames that stacking set aside |
| `backfill_focal_length` † | To write a missing focal length into old frames |
| `backfill_target_object_types` †, `backfill_target_sizes` † | To fill in the type and size of old targets |
| `audit_target_positions`, `report_equipment_disagreements`, `stellar_catalog_audit` | To look for wrong positions, wrong ISO values (camera sensitivity) and missing star data. They only report |

## Backups

| Script | When to use it |
| --- | --- |
| `backup_library_databases` | To copy the databases now. A timer also runs it |
| `restore_library_databases` | To list the copies (`--list`) or take one out. It never touches the library in use |
| `upload_library` | To copy the library to Google Drive. Try `--dry-run` first |
| `check_drive_integrity` | To check that no raw frame on Google Drive is missing or changed |

## Setup

`set_up_offline_catalogs`, `set_up_siril_catalog` and `seed_local_star_catalog` download catalogs of stars, galaxies and nebulae. `set_up_programs` installs Siril and GraXpert on Windows.

`set_up_gaia_catalog` downloads the Gaia stars to magnitude 18. Start it with `build/linux/setup_offline_catalogs.sh --gaia`, not by its name: it needs `pyarrow`, which must stay out of the app's environment. It takes hours, can be stopped and started again, and `--check` shows how far it is.

## Calibrating the equipment

| Script | When to use it |
| --- | --- |
| `spectral_focus_sweep` | At the telescope, to focus for spectra. `--advice POSITION` says where to move the focuser and how to take the frames. `--check` checks a test frame. With a sweep of frames it measures the sharpest position |
| `derive_instrument_response` | After a change of equipment. It replaces the stored response file |
| `compare_instrument_responses` | To check that two stars give the same response |
| `calibrate_type_probability_temperature`, `calibrate_template_systematic` | After a change to how spectra are typed |

## Checking the pipelines

These only read: `measure_variability_cutoff`, `recompute_headline_numbers`, `report_gate_limits`, `compare_group_steps_with_siril`, `rejection_small_n_check` and the four `validate_` scripts.

These run the real pipelines and replace results, so use a [copy of the library](../../build/agent_tools/README.md#working-on-real-data): `run_empirical_validation`, `rejection_threshold_analysis`, `benchmark_siril_concurrency`, and `spectral_registration_quality_analysis` with `--sweep-filters`.

## Related pages

- [Linux scripts](../../build/linux/README.md)
- [Scripts of the observatory library](../../wayfindinglib/scripts/README.md)
