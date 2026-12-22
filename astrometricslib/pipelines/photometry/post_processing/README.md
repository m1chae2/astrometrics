# Photometry post-processing

This stage says how far to trust the result, for each star and for the run as a whole. It changes no measurement.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Record the margin of each star.** The margin says how far the scatter of a star lies from the limit of the simple rule for small fields. In a normal field the full test decides, so there the strength of a candidate is read from that test and not from the margin.
2. **Label known variables.** Each candidate is marked when a catalog already lists it as variable. Such a star is not a discovery. *Unknown* means that no catalog was asked, which is not the same as *not listed*.
3. **Check the test itself.** The run asks whether its score places the known variables of the field above the other stars, and how small a change it could have found. A run that is blind to most variables says so.
4. **Check the run.** The checks cover the comparison stars, the dropped frames, the capture times, the sky maps and the errors.
5. **Explain the missing stars.** A star of the target that lies in the field but has no light curve is listed with the reason, such as too faint or saturated.
6. **Store the results.** The checks become part of the job, and a failed one is a warning. A failure while storing never stops the run.

## Files

| File | Purpose |
| --- | --- |
| `assess_output_quality.py` | Records the margin of each star |
| `known_variability_labels.py` | Marks the stars that catalogs list as variable |
| `variability_skill.py` | Checks whether the run could see variable stars |
| `missing_star_reasons.py` | Says why a star has no light curve |
| `record_quality.py` | Builds and stores the checks of the run |
| `record_zero_point.py`, `record_target_amplitude.py` | Store the zero point of each frame and the brightness range a catalog gives for the target |

## Related pages

- [Photometry](../../../../documentation/pipelines/photometry.md)
- [Quality checks](../../../../documentation/introduction/judging_quality.md)
- [Photometry pipeline](../README.md)
- [Processing](../processing/README.md), the stage before
