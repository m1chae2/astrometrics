# Drivers

This folder holds the code that talks to everything outside the library: files, databases, other programs and online services. The pipelines call a driver and never open these things themselves. So one place knows how each of them works, and a test can replace it.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## Rules

- **Online services.** Every request passes one gateway. It limits how often a server is asked, pauses a server that is in trouble, and falls back to a second one. All programs on this computer share the limits. Catalog answers are stored and asked for again only when they are old. A service that cannot be reached is a status, not an error, and the work goes on without it.
- **Catalogs on the disk first.** When the offline catalogs are installed, an analysis does not ask SIMBAD over the network unless the settings say so.
- **Siril.** Only one folder starts Siril, the stacking program. Siril changes its own settings while it runs, so each run gets a private copy and the user's settings stay untouched. A stack waits for a free slot. A plate solve does not wait, so centering the telescope is never held up by a stack.
- **Calibration frames.** Dark, bias and flat frames are stored by camera settings, and frames with different settings are never mixed. If nothing matches the images exactly, the closest frames are used and the stack is flagged. Frames with another binning (merged pixels) are never used.
- **Reading never changes a frame.** An old or incomplete header is corrected in memory only, so the file stays as it was taken.
- **The library database.** A save writes only what changed, so two edits of one target do not undo each other. Quality measurements are only added. They are removed only when their frame is deleted, or when a move to a new library layout drops them. A stack is found by its target, equipment and filter, and the moving objects found with it are kept with it.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`interfaces/`](interfaces/README.md), `driver_set.py` | What each replaceable driver must offer, and which one is in use |
| `outside_services/` | The gateway to online services |
| `siril/` | Runs Siril for stacking, plate solving and the preview picture |
| [`local_catalogs/`](local_catalogs/README.md) | Star and object catalogs on the disk |
| `astroquery_simbad_driver.py`, `cached_simbad_driver.py`, `live_simbad.py` | Ask SIMBAD, or its stored answers |
| `gaia_cone_driver.py`, `astroquery_gaia_reddening_driver.py` | Get stars and dust values from Gaia |
| `astrometry_net_client.py` | Asks the online plate solver about an image with no rough position |
| `catalog_cache.py`, `catalog_answer_store.py`, `catalog_store.py`, `sky_tiles.py` | Store the answers of the catalogs, by piece of sky |
| `stored_quality.py` | Gives the quality numbers of stored stacks, light curves and spectra, also those saved in an older form |
| `library_tables.py`, `catalog_access.py`, `local_database.py` | Read, save and back up the library database |
| `library_migration.py`, `target_shape_fill.py` | Move an older library to the new layout and fill in the shapes of its objects |
| `quality_store.py`, `provenance_store.py`, `job_ownership.py` | Store quality measurements and the history of each result, and protect the jobs behind them |
| `calibration_library.py`, `batch_calibration.py` | Keep the calibration frames and choose them for a stack or a photometry run |
| `camera_profile_store.py`, `observatory_configuration_store.py`, `default_configuration.py` | Keep the properties of cameras and sets of equipment |
| `image.py`, `fits_access.py`, `filter_detection.py` | Read FITS files and tell what kind of frame each one is |
| `frame_check_store.py` | Keeps what was measured from each raw frame |
| `file_staging.py`, `frame_prefetch.py` | Prepare frames for a run without changing the originals |
| `gpu.py` | Says whether a graphics card can be used |
| `program_setup.py` | Installs Siril and GraXpert on Windows |
| `tuning_support.py` | Helps to work out tuned values |

## Related pages

- [Stacking](../../../documentation/pipelines/stacking.md)
- [Stored data](../../../documentation/introduction/stored_data.md)
- [Storage](../../foundation/storage/README.md), the general database and lock code
