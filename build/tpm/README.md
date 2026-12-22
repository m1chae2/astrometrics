# Performance measurements

This folder measures how fast the app is and how much of the computer it uses. One run gives a list of numbers, the *technical performance measures* (TPMs), such as the time to switch a view. Each is compared with a saved value, the *baseline*.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## How a run works

1. **Build a separate world.** The run makes a temporary folder with its own library, settings and backend. It holds copies of your databases, shows your frames read only and uses the [simulated observatory](../../simulator/README.md).
2. **Close the network.** The run cannot reach a real telescope or the internet.
3. **Use the app.** The real app opens in a window. A script visits each view several times, moves the sky map and then leaves the app idle.
4. **Record.** The run notes times, frame rates, memory, processor and disk use, and every error.
5. **Compare.** A table shows each number with its baseline and its limit.

**Safety.** A run never writes to your library, and the normal run checks at the end that no real file changed. It never uses the network ports of the real app, PHD2 or INDI, and it fails if the script sends a command to a device.

If a run was killed, your library may still be mounted in its folder. Run `fusermount3 -u <folder>/library/frames` before you delete that folder, or the deletion could reach real files.

## Running it

```bash
build/tpm/run_tpm.sh                       # the normal run
build/tpm/run_tpm.sh --gpu nvidia          # choose the graphics card: auto, intel or nvidia
build/tpm/run_tpm.sh --headless --laps 1 --idle-minutes 0 --idle-seconds 5   # no window, no graphics card
build/tpm/run_tpm.sh --browser brave       # a browser in place of the app (brave or chrome)
build/tpm/run_tpm.sh --help                # every option
```

Leave the window uncovered and untouched until it closes, because the desktop may not draw a covered window.

| Option | Use |
| --- | --- |
| `--library synthetic` | A small made-up library |
| `--library synthetic --scale 5` | The same, five times larger |
| `--library synthetic --observatory replay` | Plays the last minutes of a real night |
| `--real-snapshot` | A copy of your real data with no telescope, for processing runs |
| `--cold` | Clears the files from memory first, as after a restart |
| `--processing "M 31"` | Measures stacking and analysis in place of the views |

Only the default library is compared with a baseline. The others show a trend.

## Reading the result

Each run writes a folder in `build/tpm/results/`. `tpm.json` holds the numbers, `flow-report.html` a report for each view. If the app did not open, read `electron-output.log`.

A number is *within* its limits, on *watch* (somewhat worse than the baseline) or *breached* (clearly worse). A breached number fails the run, and the pull request needs a fix or a reason. *Unmatched* means that this setup has no baseline.

A number can also have a fixed limit. Only a confirmed limit fails a run. The limit for errors is zero. The file `tpm_catalog.json` explains each number, why it matters and its limit.

`.venv/bin/python build/tpm/scaling.py` lists all runs beside their amount of data.

## Taking a baseline

The numbers depend on the screen, graphics card and power setting. Each setup therefore has its own baseline, taken on a quiet computer.

1. Commit your work and restart the computer.
2. Plug in the charger, use only the laptop screen, and run `powerprofilesctl set balanced`.
3. Close the browser, KStars, Siril and the app, and wait two minutes.
4. Run `build/tpm/run_tpm.sh --preflight`. It names anything that still disturbs the run.
5. Do the cold run first, because only that one is truly cold:

   ```bash
   build/tpm/run_tpm.sh --after-reboot --cold --gpu nvidia
   build/tpm/run_tpm.sh --gpu nvidia
   build/tpm/run_tpm.sh --gpu intel
   ```

6. Repeat a run to confirm its numbers. Then add `--update-baseline` to save them, and give the reason in the pull request.

## Processing runs

A processing run stacks and analyzes one target and measures each stage. Use it before merging a change to a pipeline.

```bash
build/tpm/run_tpm.sh --processing "M 31"                   # made-up frames
build/tpm/run_tpm.sh --real-snapshot --processing "M 31"   # your frames, read only
```

Add `--processing-dry-run` to only list the frames. The network stays open, because Siril cannot start in a closed one. The run is refused if a stored path still points at the real library.

## Files

| File | Purpose |
| --- | --- |
| `run_tpm.sh` | Runs everything |
| `tpm_catalog.json`, `tpm_baseline.json`, `budgets.json` | The meaning and limit of each number, the baselines, and the page-load limits |
| `flow.mjs`, `electron_run.mjs`, `vite.tpm.config.mjs` | Open the app and use it |
| `planetarium_profile.mjs`, `error_watch.mjs` | Measure the sky map and collect errors |
| `simulation_library.py`, `real_snapshot.py`, `seed_library.py`, `copy_deep_catalog.py`, `copy_sky_catalog.py` | Make the library of a run |
| `write_sandbox_config.py`, `processing_settings.py` | Write its settings |
| `seal_guard.py`, `preflight.py` | Check that the network is closed and the computer is quiet |
| `setup_fingerprint.py`, `data_size.py`, `cold_cache.py` | Record the setup and the data, and clear files from memory |
| `rpc_timings.py`, `resource_usage.py`, `observatory_metrics.py` | Measure the backend and the simulated telescope |
| `processing_run.py`, `replay_preload.py`, `backend_rpc.py` | Run the processing and replay measurements |
| `compile_tpm.py`, `scaling.py` | Make the tables |
| `record_phd2_contract.py` | Records what the real PHD2 sends, to check its stand-in; run it after a PHD2 update |
