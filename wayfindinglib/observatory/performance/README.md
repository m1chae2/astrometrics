# Session analysis

This folder judges how an observing night went. It reads the frames, the guide logs and the Ekos logs, and says what was good, what was not, and what to change. It covers guiding and capture, and it can also judge the night in progress.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## The three stages

Each analysis has the same three stages, and each stage has its own folder:

1. **Pre-processing** asks whether the data is good. Problems in how the data was gathered are reported before anyone reads the numbers.
2. **Processing** measures what the data shows.
3. **Post-processing** says what should change. Each statement gives its evidence and the limit it was compared with.

## How a night is judged

The limits come from the equipment and from its earlier nights. The night itself and later nights are left out, because a bad night would otherwise raise the limit it is compared with. When there are too few earlier nights, the night gets measurements but no verdict.

## What is stored

The results of a finished night are stored in `wayfinding.db`, so the next program reads them back. Each one is stored with a fingerprint of what it was worked out from: the records of all finished nights, the equipment settings and the version of the method. A result with another fingerprint is worked out again and replaced, so it always fits the current equipment. The night in progress is not stored. Only the program that writes the library stores results. Any other program still gets the right answer.

A change of the code behind the results fails a test, which asks whether the version of the method must go up.

## Live status

During a night, the live status reads the newest Ekos logs. It says whether guiding is steady, whether the last dither worked and which frames are already spoiled. Its limits come mostly from the night's own data.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`guiding/`](guiding/README.md) | Judges the guiding of one night |
| [`capture/`](capture/README.md) | Says whether all frames of a night arrived and how its time was used |
| `live_status.py`, `live_status_tuning.py` | Judge the night in progress, and work out its limits from past records |
| `computer_health.py` | Records how the telescope computer and its power did each night |
| `performance_records.py`, `stored_results.py` | Put a night's results together, and store them |
| `pipeline_base.py`, `rule_support.py` | Hold the steps and helpers that the analyses share |

## Related pages

- [Equipment performance](../../../documentation/observatory/planning_control_review.md#equipment-performance)
- [Quality checks](../../../documentation/introduction/judging_quality.md)
- [Analytics](../../shared/README.md)
