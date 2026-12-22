# Jobs

This folder runs slow work as jobs. A job is a piece of work, such as stacking a target, that the app lists with its progress and its own log. Every program that uses the library records its jobs in the same place, so the app also shows work that a script started.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

1. **Record.** A job is written to the job list before it starts, also when it must wait for a free place. So a waiting job can be seen and cancelled.
2. **Claim.** The job claims the library before it writes, because only one program at a time may change it.
3. **Log.** Every message written during the work goes to the job's own log. A pipeline run inside a larger job gets a record of its own, and its messages go to both logs.
4. **Finish.** The job stores its result, and the tuned values that used their default. Cancelling or deleting a job does the same to the jobs inside it.
5. **Clean up.** Old log lines are deleted once a day, and warnings are kept longer than ordinary lines. When a program ended without closing its jobs, the next start marks them as interrupted.

A program is recognized by its process number and its start time together, because the system uses old numbers again.

## Files

| File | Purpose |
| --- | --- |
| `runner.py` | Runs work as a job and collects its log |
| `background.py` | Runs a slow call in the background and answers with its result, or with the job to follow |
| `store.py` | Keeps the job list and the log lines |
| `models.py` | What a job record holds |
| `process_identity.py` | Tells whether the program that owns a job still runs |

## Related pages

- [Foundation](../README.md)
- [Storage](../storage/README.md)
