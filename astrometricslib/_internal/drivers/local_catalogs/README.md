# Local catalogs

Terms are defined in the [glossary](../../../../documentation/Glossary.md). This document also defines each term the first time it appears.

Readers for three star catalogs that sit on the disk, so a pipeline can name a star, give a comparison spectral type or find a known variable star with no network call. The files live in the catalogs folder (`~/.cache/astrometrics/catalogs`), outside the repository and the library, and can be downloaded again. Catalog values feed only comparisons under quality, never a star's own type, dust or lines.

Each reader loads its file once per process, finds the rows near a position with `cone(ra_deg, dec_deg, radius_arcsec)` (nearest first) and returns plain records. A missing file gives `None`, never an error.

- `skiff_types.py` — Skiff MK spectral types (`skiff/mktypes.dat`, VizieR B/mk, 1.06 million rows). Rows within 0.2 arcsecond are one star. The type is the newest MK-standard row, else the newest row with a luminosity class, else the newest row. It keeps every name of the star and its V magnitude.
- `iau_star_names.py` — the IAU Working Group on Star Names list (`iau/IAU-CSN.txt`, about 450 names). The IAU web page has no machine-readable file; this text list from the group's secretary is the one it points to.
- `vsx_variables.py` — the AAVSO variable star index (`vsx/vsx_csv.dat`, VizieR B/vsx, about 10 million rows). Constant and duplicate entries are dropped.
- `sky_index.py` — positions sorted by declination, for the cone search.
- `column_cache.py` — the compact cache each large reader saves beside its file (`<file>.cache/`), opened as memory maps. It is rebuilt when the file's size or time changes, and is safe to delete.
- `catalog_files.py` — the sources, checks, download and setup of the three files.
- `status.py` — `local_catalog_status`: for each catalog, present or missing, file date and record count.

Set up with `build/linux/setup_offline_catalogs.sh` (Windows: `setup_windows.ps1`), or `python -m astrometricslib.scripts.set_up_offline_catalogs [--check] [--force] [--only skiff|iau|vsx]`.

For exact behavior, read the code.
