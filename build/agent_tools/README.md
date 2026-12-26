# Agent tools

This folder holds small scripts that AI coding agents, and people, use while they work on the code. They keep two promises. Only a few heavy jobs run at once, so the computer does not run out of memory. A script for real data works only on a copy of the library.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Checking a change

`<checkout>` is the folder name of a copy of the repository beside this one, such as `astrometrics`.

| Command | Purpose |
| --- | --- |
| `check.sh <checkout> tests <targets>` | Runs the chosen tests |
| `check.sh <checkout> lint` | Checks the changed Python files |
| `check.sh <checkout> format` | Formats the changed Python files |
| `check.sh <checkout> doctests` | Runs the documentation tests |
| `check.sh <checkout> docs` | Runs the documentation tests and the style check |
| `check.sh <checkout> golden` | Compares the results on M 13 with known values |

The tests, docs and golden checks and real-data runs wait for a free place. `ASTROMETRICS_AGENT_SLOTS` sets how many may run at once. The full tests run on GitHub.

## Working on real data

1. Set `ASTROMETRICS_SCRATCH` to a folder for the copy of the library and your scripts.
2. Set `ASTROMETRICS_COPY_CONFIG` to a copy of the settings file in that folder. Its library and stacks folders must be in the folder too.
3. Correct the paths stored in the copied databases. Add `--mirror-outside` if some still point outside the folder:

   ```bash
   .venv/bin/python build/agent_tools/repoint_copy_paths.py "$ASTROMETRICS_COPY_CONFIG"
   ```

4. Put your script in the folder and run it:

   ```bash
   build/agent_tools/realrun.sh <checkout> "$ASTROMETRICS_SCRATCH/<script>.py"
   ```

5. Read the copied database, if needed. Writing is refused:

   ```bash
   build/agent_tools/dbq.sh "select ..."
   ```

**Safety.** A run is refused when the copy still points at the real library.

- The copy lists the real light frames, so never write to a frame. Always start a script with `realrun.sh`. It turns off the step that sets poor frames aside, which would move the real files.
- Before a run that uses Siril, set `XDG_DATA_HOME` to a folder inside the scratch folder. Siril saves its settings when it ends and would change your own.
- Keep the copy out of `/tmp`, because the Flatpak version of Siril cannot read files there.

## Describing the real telescope computer

This compares the real telescope computer with the simulator. Switch the telescope on, connect the equipment in Ekos, and run:

```bash
cd build/agent_tools/telescope_capture
../../../.venv/bin/python capture.py stellarmate.local ~/telescope-reports
```

It only reads. It moves nothing, takes no picture and stores nothing on the telescope computer. Your place, passwords, network names and addresses are removed there, before anything is copied. Connecting the equipment in Ekos can unpark the mount and change the clock setting, so do that yourself.

The top of the output says whether PHD2 is installed, set up and chosen in Ekos, and whether that KStars offers everything the app asks for. To read the program first, run `capture.py --show`.

## Files

| File | Purpose |
| --- | --- |
| `check.sh`, `realrun.sh`, `dbq.sh`, `repoint_copy_paths.py` | The commands above |
| `common.sh`, `copy_path_guard.py`, `set_aside_off.awk` | Used by them: the waiting line, the path check and the safe settings |
| `benchmark_star_query.py` | Times the star list on a made-up library |
| `validate_plate_solution_check.py` | Checks on real frames that a wrong plate solution is found |
| `telescope_capture/` | `capture.py` runs `on_telescope.py` on the telescope computer; `expected_calls.py` lists what the app asks of KStars |
| [`plate_solver_study/`](plate_solver_study/README.md) | Compares two plate solvers |
| [`centering_exposure_study/`](centering_exposure_study/README.md) | Measures how few stars a plate solution needs |

## Related pages

- [Linux scripts](../linux/README.md)
- [Contributing](../../CONTRIBUTING.md)
