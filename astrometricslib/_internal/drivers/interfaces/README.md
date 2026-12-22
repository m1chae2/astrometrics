# Driver interfaces

This folder says what each replaceable driver must be able to do, without saying how. The pipelines rely on these descriptions only. So another program could take the place of Siril, and a test can use a stand-in that needs no network.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

| File | What it describes | In use |
| --- | --- | --- |
| `stacking_driver.py` | A program that calibrates, aligns and combines frames. The pipeline hands it the steps it needs from the pipeline, so a driver never imports pipeline code | Siril |
| `plate_solve_driver.py` | A program that finds where an image points, and may say how well the stars fit | Siril |
| `simbad_driver.py` | The SIMBAD database of named objects | SIMBAD, with stored answers |
| `gaia_xp_driver.py` | The low-resolution spectra of the Gaia satellite, used to check our own | Gaia archive, stored spectra only |
| `reddening_driver.py` | A catalog of how much dust reddens a star | Gaia archive |

## Related pages

- [Drivers](../README.md)
- [Pipelines](../../../pipelines/README.md)
