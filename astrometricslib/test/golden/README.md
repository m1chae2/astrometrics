# Golden tests

This folder measures real frames of the star cluster M 13 and compares the results with stored numbers that were accepted as correct. An ordinary test checks how the code behaves. These tests notice when a change moves a measurement, such as a star count or a brightness, even though every other test still passes.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## What is measured

- The star count, star width, sky and saturation of five ordinary frames, and the shift between them
- The stars found in one frame, and the width and brightness of the brightest
- The position, tilt and width of the spectrum in one spectral frame
- The brightness of the same stars across the five frames

Counts must match exactly. Other numbers may move a little, and the rule for each kind is in the code. Stacking and plate solving need Siril, so they have their own check below.

## The check with the real Siril

`build/linux/run_picture_check.sh` runs the [full run on M 13](../../../documentation/notebooks/astrometrics/user_guide/06_full_run_m13.ipynb) notebook from the start, with no network, in a throwaway home folder. It needs Siril 1.4 as a Flatpak and Siril's Gaia catalog. `test_golden_m13_notebook.py` then checks what the notebook made against things known without the app: where M 13 is, the lens, the Gaia stars, how averaging lowers noise, one brightness factor for every star, the grating and catalog star types. Its last test stores numbers, like the rest of this folder.

The answers the app would get from SIMBAD and Gaia are stored as three text tables in [`../notebook_run/catalog_answers/`](../notebook_run/catalog_answers/README.md). They are data with their own licenses (ODbL and CC BY-NC), not under the project's GPL. The variable star index (VSX) states no license and is not stored, so the notebook runs as when that service is down: the stars get no VSX type, brightness range or period. Siril's star removal runs with a small stand-in program of our own (`../notebook_run/starnet_stand_in.py`), not StarNet2.

GitHub runs this in the `integration pictures` workflow: once a week, by hand, and on a pull request that changes stacking or Siril code or has the label `Extra CI`.

```bash
./build/linux/run_picture_check.sh
./build/linux/run_picture_check.sh --test-only --update-golden --golden-why "what changed and why"
```

## Running the tests

```bash
.venv/bin/pytest astrometricslib/test/golden -q -p no:cacheprovider
```

The frames are stored with Git LFS. Without `git lfs pull` the tests are skipped with a message. The notebook check is skipped too, unless `run_picture_check.sh` started it.

## Accepting a change

When a number should move, store the new one with the reason:

```bash
.venv/bin/pytest astrometricslib/test/golden -q -p no:cacheprovider \
  --update-golden --golden-why "what changed and why the numbers should move"
```

Name the folder in the command, as shown, or the two options are not known. Only the numbers that moved are rewritten. Then read `git diff` on `golden_values.json`, and check that each one is a number your change should have moved.

## Files

| File | Purpose |
| --- | --- |
| `golden_values.json` | The stored numbers, each with its allowed change and the reason it was last set |
| `measurements.py` | Measures the frames and holds the rules for the allowed change |
| `test_golden_m13.py` | The tests |
| `test_golden_m13_notebook.py` | The check of the notebook run with the real Siril |
| `conftest.py` | The two options, and the check for missing frames |

## Related pages

- [Synthetic frames](../synthetic/README.md), for tests that need a known right answer
- [Agent tools](../../../build/agent_tools/README.md), which also run these tests
