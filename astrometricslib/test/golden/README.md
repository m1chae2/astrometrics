# Golden tests

This folder measures real frames of the star cluster M 13 and compares the results with stored numbers that were accepted as correct. An ordinary test checks how the code behaves. These tests notice when a change moves a measurement, such as a star count or a brightness, even though every other test still passes.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## What is measured

- The star count, star width, sky and saturation of five ordinary frames, and the shift between them
- The stars found in one frame, and the width and brightness of the brightest
- The position, tilt and width of the spectrum in one spectral frame
- The brightness of the same stars across the five frames

Counts must match exactly. Other numbers may move a little, and the rule for each kind is in the code. Stacking and plate solving are left out, because they need Siril, which the test computers do not have.

## Running the tests

```bash
.venv/bin/pytest astrometricslib/test/golden -q -p no:cacheprovider
```

The frames are stored with Git LFS. Without `git lfs pull` the tests are skipped with a message.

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
| `conftest.py` | The two options, and the check for missing frames |

## Related pages

- [Synthetic frames](../synthetic/README.md), for tests that need a known right answer
- [Agent tools](../../../build/agent_tools/README.md), which also run these tests
