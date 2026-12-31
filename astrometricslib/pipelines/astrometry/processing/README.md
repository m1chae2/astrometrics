# Astrometry processing

This stage turns points of light into named stars. The plate must be solved first, because a catalog can be searched only when the part of the sky is known.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Keep the real stars.** The pipeline learns the shape of a star from clean stars in the image and compares each find with it. Finds that are clearly not stars are dropped. Faint and saturated ones cannot be tested and are kept. Color images are not tested, because the test is not proven on them.
2. **Solve the plate.** The solver gets the expected scale of the image from the telescope and camera, so it does not have to try every scale. With too few stars there is no solution.
3. **Get the Gaia stars.** Gaia is kept on this computer in tiles of sky. The equipment and the exposure say how faint a star the image can show, and missing tiles are downloaded to that depth. A tile that is incomplete is not used. A missing faint star could give its name to a neighbor for good.
4. **Compare with Gaia.** Each star is matched to the nearest Gaia star. Blends and wrong matches are left out. The usual distance of the rest measures the solution.
5. **Name the stars.** The catalogs on this computer come first, then SIMBAD, then Gaia. SIMBAD comes before Gaia because it knows the common names. A star is saved under its Gaia number when it has one, because that number never changes. The name people know is shown. When two entries are too close to tell apart, the brighter one is taken. A very bright star can fill its center with flat, overexposed pixels, so the finder cannot place it well. A bright catalog star inside that flat area takes the find, and the middle of the area is its position. When the finder reports nothing on the area, the star is still listed there, with a position but no brightness or width. Two stars of similar brightness in one area are left to the ordinary match.
6. **Find galaxies and nebulae.** An object counts as seen when its outline holds light clearly above the sky around it, or more fuzzy points than chance gives.

SIMBAD is asked once for each image and only for a limited time, so a slow server cannot stall a run.

## Files

| File | Purpose |
| --- | --- |
| `star_identifier.py` | Runs the steps for one image |
| `star_detection.py`, `point_source_test.py` | Find the stars and drop what is not a star |
| `detections.py`, `detection_widths.py` | Give the viewer its star list and measure the width of each star |
| `plate_solution_steps.py` | Gives the solver its hints and checks its answer |
| `gaia_depth.py`, `gaia_field_stars.py`, `gaia_tile_queries.py` | Work out how faint to look and get the Gaia stars |
| `gaia_match.py`, `gaia_field_matching.py` | Measure the solution against Gaia and name stars from it |
| `simbad_matching.py`, `extended_catalog_entry.py` | Name stars from the local catalogs and SIMBAD, and leave out objects that are not stars |
| `catalog_matching.py` | Finds the nearest catalog star, or the bright star in an overexposed center, the same way for every caller; puts back a detection a bright catalog star sits on |
| `stack_identification.py` | Names every star of a stack and saves the names beside it |
| `field_objects.py` | Says which galaxies and nebulae the stack shows |

## Related pages

- [Astrometry](../../../../documentation/pipelines/astrometry.md)
- [Astrometry pipeline](../README.md)
- [Pre-processing](../pre_processing/README.md) and [post-processing](../post_processing/README.md), the stages before and after
