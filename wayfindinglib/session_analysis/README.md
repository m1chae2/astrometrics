# Session analysis

This folder judges how an observing night went. It reads the frames, the guide logs and the Ekos logs, and says what was good, what was not, and what to change. It covers guiding, capture and the position in the sky, and it can also judge the session in progress.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## The three stages

Each analysis has the same three stages, and each stage has its own folder:

1. **Pre-processing** asks whether the data is good. Problems in how the data was gathered are reported before anyone reads the numbers.
2. **Processing** measures what the data shows.
3. **Post-processing** says what should change. Each statement gives its evidence and the limit it was compared with.

## How a night is judged

The limits come from the equipment and from its earlier nights. The night itself and later nights are left out, because a bad night would otherwise raise the limit it is compared with. When there are too few earlier nights, the night gets measurements but no verdict. Nothing is stored. The result is worked out again on each request, so it always fits the current equipment.

## Live status

During a session, the live status reads the newest Ekos logs. It says whether guiding is steady, whether the last dither worked and which frames are already spoiled. Its limits come mostly from the session's own data.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`guiding/`](guiding/README.md) | Judges the guiding of one night |
| [`capture/`](capture/README.md) | Judges the frames of one night |
| [`sky/`](sky/README.md) | Compares the parts of the sky over all nights |
| `live_status.py`, `live_status_tuning.py` | Judge the session in progress, and work out its limits from past records |
| `recurring_issues.py` | Lists the findings that repeat on several nights |
| `pipeline_base.py`, `rule_support.py` | Hold the steps and helpers that the analyses share |

## Related pages

- [Night review](../../documentation/observatory/planning_control_review.md#night-review)
- [Quality checks](../../documentation/introduction/judging_quality.md)
- [Analytics](../analytics/README.md)
