# Quality models

This folder defines the shape of a quality judgment. The reviews of guiding, capture and focus share these records, so all their advice looks the same. The records check their fields and do nothing else.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

A *statement* is one sentence about the data of a night. It is one of four kinds:

- **Warning.** Something is wrong with frames already taken. Every warning has a severity.
- **Recommendation.** Something to change on the next night.
- **Constraint.** A limit of the equipment, with no advice.
- **Not enough data.** What is missing, and why.

A warning or recommendation names the one kind of change it asks for, such as scheduling or calibration. No kind stands for buying equipment, because the library never advises that. The confidence of a statement says how well its rule is supported. It is not a probability.

## Files

| File | Purpose |
| --- | --- |
| `statements.py` | A statement, with its evidence, limits, confidence and proposed action |
| `rule.py` | One row of a rule table |

## Related pages

- [Quality checks](../../../documentation/introduction/judging_quality.md)
- [Models](../README.md)
