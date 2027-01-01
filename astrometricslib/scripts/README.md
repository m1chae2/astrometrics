# Scripts

This folder holds scripts that a person runs by hand: processing many targets, care of the library, and backups. The library itself never uses them. Code that two scripts need belongs in the library, because a script never imports another script.

Terms are defined in the [glossary](../../documentation/Glossary.md).

Run a script by its name. The text at the top of each file explains its options:

```bash
.venv/bin/python -m astrometricslib.scripts.<name>
```

**Safety.** Close the app before a script changes the library. Scripts marked † change nothing unless you add `--apply` (`--save` for `calibrate_grating_distance`).

## Processing targets

| Script | When to use it |
| --- | --- |
| `run_all_target_processing` | To run every pipeline on all targets. See the options below |
| `rebuild_stacks` † | To find outdated stacks and make them again |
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
| `calibrate_grating_distance` † | After moving the grating, changing a spacer or the camera, to measure the grating's distance again from several bright stars. It changes the settings only with `--save` |
| `derive_instrument_response` | After a change of equipment. It replaces the stored response file |

## Related pages

- [Linux scripts](../../build/linux/README.md)
- [Scripts of the observatory library](../../wayfindinglib/scripts/README.md)
