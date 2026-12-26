# Scripts

This folder holds scripts that a person runs by hand. They prepare data for the app. The library never uses them.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Preparing data

| Script | When to use it |
| --- | --- |
| `build_deep_star_catalog.py` | Once after installing. Downloads the faint Gaia stars that the Planetarium draws. It can take many hours and is safe to stop and start again |
| `download_all_target_frames.py` | To copy the frames of every folder on the telescope computer |
| `generate_projection_reference.py` | After a change to the sky calculations. Rewrites the reference positions that the Planetarium tests use |

```bash
.venv/bin/python -m wayfindinglib.scripts.build_deep_star_catalog
.venv/bin/python -m wayfindinglib.scripts.download_all_target_frames
.venv/bin/python -m wayfindinglib.scripts.generate_projection_reference
```

## Related pages

- [Planetarium](../../documentation/user_interface/manual/planetarium.md)
- [Analytics](../shared/README.md)
