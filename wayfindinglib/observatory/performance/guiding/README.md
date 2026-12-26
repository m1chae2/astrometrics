# Guiding analysis

This folder judges the guiding of one observing night. The guider watches a star, measures how far it drifts and moves the mount back. The analysis asks whether that record can be trusted, how well the mount tracked, and what should change.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

1. **[Pre-processing](pre_processing/README.md)** checks the guide data.
2. **[Processing](processing/README.md)** measures the guiding error and what it does to the frames.
3. **[Post-processing](post_processing/README.md)** says what should change.

The limits belong to the equipment in use now. A past night that used other guide equipment gets measurements but no verdict. If only the imaging equipment differs or is unknown, the limits still apply, with less confidence.

The analysis makes no statement about polar alignment. Ekos does not keep that result, and the corrections of the guider did not prove to be a usable replacement.

| File | Purpose |
| --- | --- |
| `pipeline.py` | Runs the three stages and builds the summary of the night |

Related pages: [Session analysis](../README.md) and [Monitoring, control and planning](../../../../documentation/observatory/planning_control_review.md).
