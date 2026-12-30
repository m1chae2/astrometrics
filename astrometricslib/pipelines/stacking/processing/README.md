# Stacking processing

This stage lines up and combines what Siril does not handle alone: the stacks of different exposure lengths, and spectral frames. Each exposure length is stacked on its own first, and the results are the *group stacks*. The heaviest group is the *reference*, and the others are matched to it.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Sort the frames.** Frames are sorted into groups by exposure length, ISO and camera offset. A length with too few frames joins the nearest similar length, or is left out with the reason.
2. **Check each group stack.** Very short exposures are mostly black, and matching their frames in the usual way can lose light. They are matched more simply. The light in each group stack is then compared with that in its frames, and a group that lost much is left out.
3. **Line up the groups.** Siril matches the stars of each group to a star catalog and moves the group onto the reference. Two cases need another way. A spectral group with few stars is placed by its *zero order*, the plain image of the star beside its spectrum. The Moon has no stars, so its images are compared directly.
4. **Match the brightness.** The same isolated stars are measured in both groups. The typical ratio is the scale of the group. When faint and bright stars disagree, one scale cannot be right, and the group is left out.
5. **Match the sky.** Each group carries the sky of its own night. One group's sky is kept: the reference's, or another's when it is clearly more even. What differs between each other group and that sky, a tilt plus a smooth map, is removed. Stars and nebulae are in every group, so they stay. Without this, a step would show where one group ends.
6. **Average the groups.** A group with less noise counts more. Where a long exposure is saturated or a short one is cut off at zero, the other groups fill in.

A spectral group is never turned upside down, even after the mount flips to the other side of the pier. The grating is fixed to the camera, so the spectrum always runs the same way.

A group that is left out never stops the stack. The warning names the group and the cause.

## Files

| File | Purpose |
| --- | --- |
| `exposure_groups.py` | Sorts the frames into groups and gives each group's files their own name |
| `group_flux_check.py` | Checks that each group stack kept its light |
| `siril_group_alignment.py` | Lines up the groups with Siril |
| `group_alignment.py` | Lines up the groups Siril cannot, and finds the zero order |
| `group_derotation.py` | Turns spectral groups so their spectra lie at one angle |
| `spectral_frame_alignment.py` | Lines up single spectral frames |
| `group_position_map.py`, `image_registration.py` | Describe the move of a group and read an image at moved positions |
| `group_star_gains.py`, `group_gains.py` | Measure the brightness scale from stars, or from pixels when stars are few |
| `group_sky_matching.py` | Chooses whose sky to keep and matches the other groups to it |
| `group_combination.py` | Weights and averages the groups |
| `group_file_merging.py` | Joins the files Siril wrote for each group |

## Related pages

- [Stacking](../../../../documentation/pipelines/stacking.md)
- [Stacking pipeline](../README.md)
- [Pre-processing](../pre_processing/README.md) and [post-processing](../post_processing/README.md), the stages before and after
