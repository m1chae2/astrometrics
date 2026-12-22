# Pipelines

This folder holds the five analysis pipelines. A pipeline is a fixed sequence of steps that turns the frames of a target into a result. All five are built alike, so a reader who knows one can find the way around the others.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## The five pipelines

1. **Stacking** combines many frames of a target into one image with less noise.
2. **Astrometry** finds where an image points and names its stars.
3. **Photometry** measures how bright each star is and whether it changes.
4. **Spectroscopy** spreads the light of a star into its colors and suggests a type for the star.
5. **Asteroid detection** looks for points of light that move from frame to frame. It is experimental and runs only when a person asks for it.

Photometry and spectroscopy read the plate solution and the star names that astrometry saved. They never run astrometry themselves. When that result is missing or older than the stack, the run is skipped and says why.

## How a pipeline is built

**Inside**, the work is split into three stages, each in its own folder. *Pre-processing* prepares the data and says how good it is. *Processing* does the measurement. *Post-processing* judges the result, for example against a catalog. Code that joins the stages sits beside those folders. Tools that no run calls go in a `utilities` folder. Asteroid detection is small and has no stage folders.

**Outside**, an analysis pipeline follows four steps: check the input, do the work, check the output, hand back a result. The code that starts a run therefore treats them alike. Stacking works on frames and not on a finished image, so it has its own entry point.

**Quality.** Each run records its checks as passed, failed or not checked. A check that could not look never counts as passed. A failed check becomes a warning of the job, and the result is still kept. Every check needs a test that makes it fail, and an automatic test looks for a check that has none.

**A run on many targets** gives each target its own process, so one that crashes does not stop the others. The target is saved after each stage. A run whose input has not changed is skipped, and when in doubt it runs.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`stacking/`](stacking/README.md) | Stacking |
| [`astrometry/`](astrometry/README.md) | Astrometry |
| [`photometry/`](photometry/README.md) | Photometry |
| [`spectroscopy/`](spectroscopy/README.md) | Spectroscopy |
| [`asteroid_detection/`](asteroid_detection/README.md) | Asteroid detection |
| [`shared/`](shared/README.md) | Code that several pipelines use |
| `pipeline_base.py` | The four steps an analysis pipeline follows |
| `pipeline_runs.py` | Runs one pipeline for one target as a recorded job |
| `tasks.py` | Runs the stages of a target in order and stops a stack that takes too long |
| `target_batch.py` | Runs many targets, each in its own process |
| `unchanged_input.py` | Says whether a run would only repeat its saved result |
| `analysis_stage_names.py` | The names of the stages |

## Related pages

- [How the app works](../../documentation/introduction/overview.md)
- [Quality checks](../../documentation/introduction/judging_quality.md)
- [Public interface of the library](../api/README.md)
- [Drivers](../_internal/drivers/README.md), which run the outside programs and services
