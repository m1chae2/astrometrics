# Photometry processing

This stage takes the measured brightness of each star and answers two questions. Does the star change more than noise explains? Does the change repeat?

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Choose the comparison stars.** They are bright but not the brightest, never saturated, not close to a bright neighbor and not listed as variable. Each is checked against the others, and one that changes is dropped. The group stays the same for the whole night. If it changed from frame to frame, that alone would move the light curves.
2. **Allow for twinkling.** For a bright star the twinkling of the air is the largest noise. Its size is measured from the comparison stars, without the cloudy or lost frames, and added to every error.
3. **Divide.** Each star is divided by the weighted mean of the group. A comparison star is divided by the others only, so its own change is not hidden. Cloudy frames and single bad points are dropped. A slow change of focus keeps its frames.
4. **Leave out changes made by the instrument.** Some stars jump when the telescope shifts the field, lie near the edge or are often saturated. They keep their light curve, but they are not judged and the reason is stored.
5. **Test for change.** The scatter of constant stars at each brightness is found from the field itself. A star must scatter more than that, exceed its own error bars, and change smoothly from point to point. A small field has too few stars for this and uses a simpler rule.
6. **Compare the nights.** The usual level of a star in each night is compared, which shows slow changes.
7. **Search for periods.** One search looks for a smooth rise and fall, the other for a short dip. Each is repeated on shuffled copies of the data, which hold no real period, to learn how strong a pattern chance alone makes. The period must also predict a night that was left out. A period that the gaps between nights could cause is marked.

No star's own light is fitted against its height in the sky. Both change slowly through a night, so such a fit could remove a real change.

The stage also finds the *catalog zero point* of each frame, which ties the counts of the camera to a catalog. It falls when cloud dims the frame.

## Files

| File | Purpose |
| --- | --- |
| `comparison_ensemble.py` | Chooses and weights the comparison stars |
| `scintillation_term.py`, `noise_budget.py` | Measure and predict the noise from twinkling |
| `variability_analyzer.py` | Divides the light curves, drops bad points and compares the nights |
| `instrumental_artifacts.py` | Finds changes made by the instrument |
| `variability_indices.py` | Measures the scatter of the field and tests each star |
| `periodicity_search.py`, `star_periodicity.py` | Search for periods, in a run or for one star |
| `period_checks.py`, `family_wise_correction.py` | Test a period and correct for the number of searches |
| `catalog_zero_point.py` | Finds the catalog zero point of each frame |
| `target_amplitude.py` | Says how close a star must be to count as the target's own |

## Related pages

- [Photometry](../../../../documentation/pipelines/photometry.md)
- [Photometry pipeline](../README.md)
- [Pre-processing](../pre_processing/README.md) and [post-processing](../post_processing/README.md), the stages before and after
