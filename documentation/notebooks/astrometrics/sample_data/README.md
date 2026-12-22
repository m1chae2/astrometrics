---
orphan: true
---

# Sample data

This folder holds real frames of the star cluster M 13. The notebooks and tutorials use them, so they work without a telescope.

The files are in FITS, the standard file format for astronomy images, and are stored with Git LFS. Run `git lfs install` once before you download the repository, or run `git lfs pull` afterwards.

## Files

All frames were taken in one night, on 2026-05-24 in universal time. The camera was a ZWO ASI533MM Pro on an Apertura 75Q telescope (405 mm focal length, f/5.4).

| Files in `M 13/` | Content |
| --- | --- |
| `M_13_Light_Luminance_019` to `023` | 5 light frames of 30 s through the luminance filter |
| `M_13_Light_Spectroscopy_024`, `025`, `026`, `028` and `040` | 5 light frames of 30 s through the grating |
| `M_13_Stacked_ZWO_ASI_533MM_Pro_405mm` | A stack of 44 luminance frames, 1320 s in all |
| `M_13_SPEC_Stacked_ZWO_ASI_533MM_Pro_405mm` | A stack of 40 spectral frames, 1200 s in all |

The two stacks hold more frames than this folder does, so a stack made from the 5 frames here is noisier.

## Using the files

Use the notebooks [Targets and images](../user_guide/01_targets_and_images.ipynb) and [Full run on M 13](../user_guide/06_full_run_m13.ipynb). They copy the files to a working folder first. Do not add a file from this folder to a library directly, because adding a file moves it into the library.

## License

The frames and stacks in this folder were taken by Michael Coelho. They are shared under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): anyone may use, change and share them, with credit to Michael Coelho and Astrometrics.
