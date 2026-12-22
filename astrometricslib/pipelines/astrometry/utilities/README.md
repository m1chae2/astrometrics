# Astrometry utilities

This folder downloads parts of the Gaia star catalog ahead of time, so that a run has the stars it needs on this computer. Without this, many runs at once would ask the online catalog for the same stars and could be blocked. A run never waits for these tools, and it downloads for itself what is still missing.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Files

| File | Purpose |
| --- | --- |
| `tile_download.py` | Downloads the stars around a target in the background when the target gets a position |
| `catalog_seeding.py` | Downloads the stars for many targets, one after the other, before a large batch |

## Related pages

- [Astrometry](../../../../documentation/pipelines/astrometry.md)
- [Astrometry pipeline](../README.md)
