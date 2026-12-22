# Astrometry post-processing

This stage records how far to trust the names and the plate solution. It does no new matching.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Record each match.** Each named star keeps the catalog that named it, its distance from the catalog position, and whether another entry lay too close to tell apart. The record stays with the star, so the match need not be repeated to judge it.
2. **Check the run.** Five checks ask whether stars were found, whether the image was solved, whether the solution fits its stars closely, whether enough stars matched a catalog, and whether the catalogs answered. The fit is judged against the width of a star. That finds a failed solution and does not rank good ones.
3. **Store the checks.** A failed check is a warning of the job. A failure while storing never stops the run.

The fit is taken from the comparison with Gaia when there is one, because that does not depend on the solver. Otherwise the solver's own number is used.

## Files

| File | Purpose |
| --- | --- |
| `assess_match_quality.py` | Records how each star was matched |
| `record_quality.py` | Builds the checks of the run and stores them |

## Related pages

- [Astrometry](../../../../documentation/pipelines/astrometry.md)
- [Quality checks](../../../../documentation/introduction/judging_quality.md)
- [Astrometry pipeline](../README.md)
- [Processing](../processing/README.md), the stage before
