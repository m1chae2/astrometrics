"""Purpose: Readers for the star catalogs kept on the local disk.

Description: Downloaded files answer a sky question with no network
call: the Skiff catalog of MK spectral types (`skiff_types`), the IAU list of
star names (`iau_star_names`) and the AAVSO variable star index
(`vsx_variables`) and the OpenNGC list of galaxies and nebulae
(`openngc_objects`). The Hipparcos and Bright Star files are only downloaded
here; `catalog_files` gives their paths. Each reader loads its file once
per process, from a compact
cache built next to the file (`column_cache`), and finds the rows near a
position with `sky_index`. `catalog_files` downloads and checks the files and
`status` says which are present. See ``README.md`` in this folder.
"""
