# Ekos session logs

This folder reads the log files that Ekos writes on the telescope computer. Ekos often runs the night by itself, so its logs are the record of what happened. The review of a night starts from them. The folder only reads files and sends no commands.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## What is read

1. **The analyze log.** It records where the mount pointed, the temperature, each finished or cancelled exposure, each autofocus run and the changes of the guider. The star size and shape are kept only when Ekos measured them. The right ascension and hour angle are left out, because Ekos writes them in mixed units.
2. **The KStars text log.** It records the dithers. A *dither* is a small deliberate move between exposures, which spreads the camera's flaws across the stack. The reader notes the size of each dither, whether it worked and how long the guider took to settle.
3. **The guide log.** Ekos writes it in the format of PHD2, so the PHD2 driver reads it, not this folder.

Local times are changed to universal time. A damaged line is skipped, and the rest of the file is still read.

## Files

| File | Purpose |
| --- | --- |
| `analyze_log_parser.py` | Reads the analyze log of a session |
| `kstars_log_parser.py` | Reads the dithers from a KStars text log |

## Related pages

- [Monitoring, control and planning](../../../documentation/observatory/planning_control_review.md)
- [Session analysis](../../session_analysis/README.md)
