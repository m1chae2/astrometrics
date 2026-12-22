# Local catalogs

Terms are defined in the [glossary](../../../../documentation/Glossary.md). This document also defines each term the first time it appears.

Readers for star and object catalogs that sit on the disk, so a pipeline can name a star, give a comparison spectral type, find a known variable star or name a galaxy or nebula with no network call. The files live in the catalogs folder (`~/.cache/astrometrics/catalogs`), outside the repository and the library, and can be downloaded again. Catalog values feed only comparisons under quality, never a star's own type, dust or lines.

Each reader loads its file once per process, finds the rows near a position with `cone(ra_deg, dec_deg, radius_arcsec)` (nearest first) and returns plain records. A missing file gives `None`, never an error.

- `skiff_types.py` — Skiff MK spectral types (`skiff/mktypes.dat`, VizieR B/mk, 1.06 million rows). Rows within 0.2 arcsecond are one star. The type is the newest MK-standard row, else the newest row with a luminosity class, else the newest row. It keeps every name of the star and its V magnitude.
- `iau_star_names.py` — the IAU Working Group on Star Names list (`iau/IAU-CSN.txt`, about 450 names). The IAU web page has no machine-readable file; this text list from the group's secretary is the one it points to.
- `vsx_variables.py` — the AAVSO variable star index (`vsx/vsx_csv.dat`, VizieR B/vsx, about 10 million rows). Constant and duplicate entries are dropped.
- `openngc_objects.py` — OpenNGC galaxies and nebulae (`openngc/NGC.csv` and `openngc/addendum.csv`, about 14,000 objects, CC BY-SA 4.0). Types are turned into SIMBAD-style codes; `cone(ra_deg, dec_deg, radius_deg)` takes degrees, and `find(name)` finds one object by its name.
- `stellarium_objects.py` — the shapes of nebulae from Stellarium's deep-sky catalog, version 3.23 (`stellarium/catalog.txt`, about 95,000 objects). Only nebulae with a length, a width and an angle are kept; the file writes an unknown angle as 0, 90 or -1. The shapes are for drawing only.
- Hipparcos main catalog (`hipparcos/hip_main.dat`, VizieR I/239) and Bright Star Catalog (`bsc/catalog.gz`, VizieR V/50, kept gzip-compressed): downloaded and checked by `catalog_files.py`; their paths are `HIPPARCOS_RELATIVE_PATH` and `BRIGHT_STAR_CATALOG_RELATIVE_PATH`.
- `sky_index.py` — positions sorted by declination, for the cone search.
- `column_cache.py` — the compact cache each large reader saves beside its file (`<file>.cache/`), opened as memory maps. It is rebuilt when the file's size or time changes, and is safe to delete.
- `catalog_files.py` — the sources, checks, download and setup of the eight files.
- `status.py` — `local_catalog_status`: for each catalog, present or missing, file date and record count.

Set up with `build/linux/setup_offline_catalogs.sh` (Windows: `setup_windows.ps1`), or `python -m astrometricslib.scripts.set_up_offline_catalogs [--check] [--force] [--only skiff|iau|vsx|openngc|openngc_addendum|stellarium|hipparcos|bsc]`.

For exact behavior, read the code.
