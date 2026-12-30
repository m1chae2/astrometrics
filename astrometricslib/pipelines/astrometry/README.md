# Astrometry

This folder holds the astrometry pipeline. It answers two questions about an image: where on the sky does it point, and which stars does it contain? Photometry, spectroscopy and asteroid detection build on the answers, so astrometry runs before them.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

1. **Find the stars.** The pipeline searches the image for points of light. Galaxy cores and bright knots also look like points, so each find is compared with the star shape of the image, and those that do not fit are dropped. Spectrum images skip this check, because their stars are streaks.
2. **Solve the plate.** The pattern of stars is matched to a star catalog. The answer is the *plate solution*, which turns a pixel position into a sky position. Siril solves on this computer when the image says roughly where it points. Otherwise an online service is asked.
3. **Check the solution.** The stars are compared with the precise positions of the Gaia catalog, moved to the date of the image, because stars drift over the years. The solver's own estimate of its fit cannot show that the whole solution is slightly off. This check can. It does not change the solution.
4. **Name the stars.** The catalogs on this computer are searched first, then SIMBAD when that is allowed, then Gaia. A star in no catalog gets a name made from its position.
5. **Find galaxies and nebulae.** The catalog objects in the field are tested in the image. Only those the image shows are listed.
6. **Save.** The solution goes into the header of the stack. The stars go into the library, with the measured position apart from the catalog values. The names are also kept in a file beside the stack.

A run can also stop after step 1 or step 2, for code that needs only the stars or only the pointing. Such a run asks no catalog.

## Good to know

- An image with no solution gives no names. The position the mount reports can be far enough off to name the wrong star.
- When a catalog cannot be reached, the run goes on with the answers it stored earlier and says what is missing.
- The center of an image is not the position of the target, because a frame can be off center on purpose. The position comes from the target's name.
- A cluster, nebula or galaxy is never taken for a star.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`pre_processing/`](pre_processing/README.md) | Finds points of light and measures how sharp they are |
| [`processing/`](processing/README.md) | Solves the plate and names the stars |
| [`post_processing/`](post_processing/README.md) | Records how sure each match is and checks the run |
| [`utilities/`](utilities/README.md) | Downloads star catalogs ahead of time |
| `pipeline.py` | Takes one image through the steps |
| `runner.py` | Runs a target's stack, and saves the solution, the stars and the summary |
| `metrics.py` | Declares the measurements and checks |

## Related pages

- [Astrometry](../../../documentation/pipelines/astrometry.md)
- [Sky positions](../../../documentation/basics/sky_positions.md)
- [Shared code](../shared/README.md), which saves the stars
- [Drivers](../../_internal/drivers/README.md), which talk to Siril and the catalogs
