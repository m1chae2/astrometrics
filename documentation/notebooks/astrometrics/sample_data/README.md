---
orphan: true
---

# Sample data

This folder holds example FITS frames for following the tutorials and notebooks in `documentation/notebooks/astrometrics/`, so the walkthroughs work without a telescope. FITS is the standard file format for astronomy images.

## Layout

The folder has one subfolder per target, named after the catalog ID of the target. The file name carries the frame role and filter.

```text
sample_data/
└── M 13/
    ├── M_13_Light_Luminance_019.fits
    ├── M_13_Light_Luminance_020.fits
    ├── M_13_Light_Luminance_021.fits
    ├── M_13_Light_Luminance_022.fits
    ├── M_13_Light_Luminance_023.fits
    ├── M_13_Light_Spectroscopy_024.fits
    ├── M_13_Light_Spectroscopy_025.fits
    ├── M_13_Light_Spectroscopy_026.fits
    ├── M_13_Light_Spectroscopy_028.fits
    ├── M_13_Light_Spectroscopy_040.fits
    ├── M_13_Stacked_ZWO_ASI_533MM_Pro_405mm.fits
    └── M_13_SPEC_Stacked_ZWO_ASI_533MM_Pro_405mm.fits
```

The FITS files are stored with Git LFS, so run `git lfs install` once per clone before pulling.

## Using the sample data

The notebooks `01_targets_and_images` and `06_full_run_m13` in `user_guide/` copy these files to a working folder and register the copies. Use the notebooks rather than registering a file from this folder directly, because registering moves the file into the library.

## Provenance

All frames come from the same session on 2026-05-24, taken with a ZWO ASI533MM Pro camera on an Apertura 75Q telescope (405 mm focal length, f/5.4).

| Target | Filter | Frames | Exposure | Total exposure | Files |
| --- | --- | --- | --- | --- | --- |
| M 13 | Luminance | 5 | 30 s | 150 s | `M_13_Light_Luminance_019` to `023` |
| M 13 | Spectroscopy | 5 | 30 s | 150 s | `M_13_Light_Spectroscopy_024`, `025`, `026`, `028` and `040` |
| M 13 | Luminance (stack) | 5 | 30 s | 150 s | `M_13_Stacked_ZWO_ASI_533MM_Pro_405mm` |
| M 13 | Spectroscopy (stack) | 5 | 30 s | 150 s | `M_13_SPEC_Stacked_ZWO_ASI_533MM_Pro_405mm` |
