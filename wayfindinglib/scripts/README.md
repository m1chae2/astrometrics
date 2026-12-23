# Scripts

This folder holds scripts that a person runs by hand. Some prepare data for the app, and some check the library against real frames. The library never uses them.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Preparing data

| Script | When to use it |
| --- | --- |
| `build_deep_star_catalog.py` | Once after installing. Downloads the faint Gaia stars that the Planetarium draws. It can take many hours and is safe to stop and start again |
| `download_all_target_frames.py` | To copy the frames of every folder on the telescope computer |
| `generate_projection_reference.py` | After a change to the sky calculations. Rewrites the reference positions that the Planetarium tests use |
| `migrate_plans.py` | Once, for a library from before December 2026. Turns the old packages into observations and gives past nights theirs. It makes a backup first. Without `--apply` it only counts |

```bash
.venv/bin/python -m wayfindinglib.scripts.build_deep_star_catalog
.venv/bin/python -m wayfindinglib.scripts.download_all_target_frames
.venv/bin/python -m wayfindinglib.scripts.generate_projection_reference
.venv/bin/python -m wayfindinglib.scripts.migrate_plans
```

## Checking the library

| Script | What it checks |
| --- | --- |
| `check_centering_exposure.py` | Whether the exposure chosen for centering shows as many stars as predicted |
| `shadow_compare_verdicts.py` | Whether the quality rules agree with the results of the pipelines' own checks, and whether any warning was lost. It writes a report in which a person marks each difference |

Both only read data. Run them on a copy of the library, never on the real one. Copy the script into the scratch folder and start it with the agent tools, which explain the [setup of the copy](../../build/agent_tools/README.md):

```bash
build/agent_tools/realrun.sh astrometrics "$ASTROMETRICS_SCRATCH/check_centering_exposure.py" "M 13"
build/agent_tools/realrun.sh astrometrics "$ASTROMETRICS_SCRATCH/shadow_compare_verdicts.py" --report "$ASTROMETRICS_SCRATCH/report.md"
```

## Related pages

- [Planetarium](../../documentation/user_interface/manual/planetarium.md)
- [Analytics](../analytics/README.md)
