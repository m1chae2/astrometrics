# Local catalogs

This folder reads star and object catalogs that are stored on this computer. With them the pipelines can name a star, find a known variable star or name a galaxy without the network. Catalog values are used for names, for comparisons and to draw the shape of an object. They never enter a star's measured type or lines.

The catalogs are kept in the app's cache folder, outside the library, and can be downloaded again at any time. A missing catalog is a status, not an error.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Files

| File | Purpose |
| --- | --- |
| `skiff_types.py` | Spectral types collected by Skiff (VizieR B/mk) |
| `iau_star_names.py` | The official star names of the International Astronomical Union |
| `vsx_variables.py` | The AAVSO index of variable stars (VizieR B/vsx) |
| `openngc_objects.py` | Galaxies, clusters and nebulae from OpenNGC (license CC BY-SA 4.0) |
| `stellarium_objects.py` | The shapes of nebulae from the catalog of the program Stellarium (license GPL-2.0 or later). They are only for drawing |
| `hipparcos_stars.py` | Bright stars from the Hipparcos catalog (VizieR I/239) |
| `bright_star_names.py` | Names from the Yale Bright Star Catalog (VizieR V/50) |
| `catalog_files.py` | Says where each file comes from, and downloads and checks it |
| `gaia_catalog.py` | Keeps and reads the Gaia stars to magnitude 18, which are read before any stored or online Gaia answer, and finds the stars of a circle of sky |
| `gaia_download.py` | Downloads that catalog from the Space Telescope Science Institute's public copy of Gaia |
| `status.py` | Says which catalogs are present |
| `sky_index.py`, `column_cache.py` | Find stars near a position quickly. The saved search files are safe to delete |

## Setup

```bash
build/linux/setup_offline_catalogs.sh           # download what is missing
build/linux/setup_offline_catalogs.sh --check   # only report
```

On Windows the setup script does this. The Gaia catalog is large, so it is downloaded only when asked for:

```bash
build/linux/setup_offline_catalogs.sh --gaia           # download, or go on after a stop
build/linux/setup_offline_catalogs.sh --gaia --check   # only report
```

Its download needs the Python package `pyarrow`, which must stay out of the app's environment, so the script runs it in a temporary one. Reading the catalog does not need it. To download one catalog again, use the Python script directly:

```bash
.venv/bin/python -m astrometricslib.scripts.set_up_offline_catalogs --only vsx --force
```

## Related pages

- [Sky positions](../../../../documentation/basics/sky_positions.md)
- [Third-party notices](../../../../THIRD_PARTY_NOTICES.md)
- [Drivers](../README.md)
