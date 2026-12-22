# Quality models

This folder defines the shape of a quality judgment. Planning and review share these records, so advice about a target and advice about a night look the same. The records check their fields and do nothing else. The [result quality](../../analytics/result_quality/README.md) folder fills them.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

A *statement* is one sentence about the data. It is one of five kinds:

- **Warning.** Something is wrong with frames already taken. Every warning has a severity.
- **Recommendation.** Something to change in the next session.
- **Constraint.** A limit of the equipment, with no advice.
- **Not enough data.** What is missing, and why.
- **Result.** What a star's result is, with the number behind it.

A warning or recommendation names the one kind of change it asks for, such as scheduling or calibration. No kind stands for buying equipment, because the library never advises that. The confidence of a statement says how well its rule is supported. It is not a probability.

## Files

| File | Purpose |
| --- | --- |
| `statements.py` | A statement, with its evidence, limits, confidence and proposed action |
| `rule.py` | One row of a rule table |
| `efficiency.py` | What a frame is worth against a reference, and the account of lost time |
| `capture_summary.py` | The summary of one capture setting: one camera and telescope with one filter, exposure and gain |

## Related pages

- [Quality checks](../../../documentation/introduction/judging_quality.md)
- [Models](../README.md)
