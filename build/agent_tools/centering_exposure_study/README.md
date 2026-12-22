# Centering exposure study

To center a target, the app takes a short frame and finds its place in the sky by plate solving. A frame that is too short shows too few stars. These scripts measure how few stars Siril needs, and check the exposure that the app chooses. They are not part of the app.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

1. **Make weaker frames.** Copies of real frames are changed to look like shorter exposures. Other copies hold only the brightest stars, which separates the number of stars from the noise.
2. **Solve them.** Siril solves each copy, and the answer is compared with the solution of the full frame.
3. **Check the app's choice.** The predicted number of stars is compared with the number found, and a frame of the chosen exposure is solved.

| File | Purpose |
| --- | --- |
| `solver_needs.py` | Steps 1 and 2 |
| `validate_calculator.py` | Step 3 |

## Running it

Set up a copy of the library as the [agent tools](../README.md) describe, and copy both scripts into the scratch folder. Choose a study folder outside `/tmp`, which is held in memory. The second script also needs a copy of the app's star cache at `<study>/work/catalog_cache_copy.db`.

```bash
build/agent_tools/realrun.sh <checkout> "$ASTROMETRICS_SCRATCH/solver_needs.py" --study <study>
build/agent_tools/realrun.sh <checkout> "$ASTROMETRICS_SCRATCH/validate_calculator.py" --study <study>
```

The list of frames, and the library folder they come from, are at the top of `solver_needs.py`. The scripts only read them. The results go to `<study>/out/`.

Related pages: [Sky positions](../../../documentation/basics/sky_positions.md) and [Astrometry](../../../documentation/pipelines/astrometry.md).
