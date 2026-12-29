# Storage

This folder holds the general storage code that both libraries share: databases, locks and files. It knows nothing about targets, stars or telescopes.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## Rules it keeps

- **One program writes the library at a time.** The first program that writes claims the library and keeps it until it exits. Others can still read. Every write to a library file checks the claim first, and a test looks for writes that skip the check.
- **A run with `save=False` changes nothing.** It works on a temporary copy, needs no claim, and any write to the real library is refused.
- **Shared programs and devices take turns.** The operating system holds these locks, so they also work between programs and are released when a program crashes.
- **A saved answer knows when it is old.** Every write raises a small counter in the database, in the same step as the write. Code that keeps a slow result compares the counter to see whether the data changed. A database file that is swapped by hand is not noticed, so restore a backup only while the app is stopped.
- **The drive must be there.** When the frames are on a separate drive, nothing is written unless that drive is attached. Otherwise the frames would fill the computer's own disk.

## Files

| File | Purpose |
| --- | --- |
| `local_database.py` | Opens a database for reading or writing |
| `butler.py` | Stores records by their id, and reads one page of a large table without loading the rest |
| `data_versions.py` | Counts the writes, so a change can be noticed |
| `process_locks.py` | The locks, the queues for them and the claim on the library |
| `library_files.py` | Writes, moves and deletes library files after checking the claim |
| `mount.py` | Checks that the frames drive is attached |

## Related pages

- [Stored data](../../../documentation/introduction/stored_data.md)
- [Foundation](../README.md)
- [Drivers](../../_internal/drivers/README.md), which store the targets, stars and quality measurements
