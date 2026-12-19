# Simulated observatory

This folder holds a simulated observatory that runs entirely on this computer. It is used by:

- The app's **Simulated** observatory source (Settings, Observatory).
- The technical performance measure (TPM) harness in `build/tpm/`, a set of scripted test runs that can also play back a past night.

A "stand-in" is a small program that takes the place of a real device or computer. A "world" is one folder that holds everything a simulated session needs: settings, a copy of your library and the stand-ins' files. Terms used across the app are in the [glossary](../documentation/Glossary.md).

## Architecture

1. **The launcher** (`launch.py`) starts first. `build/linux/run_backend.sh` always runs it. It reads which observatory source you saved.
2. For the real telescope, the launcher runs the backend (the app's server) as its child process and builds no world.
3. For the simulated sky, the launcher builds a **world**:
   - **A library copy.** It copies the databases and lays a read-only overlay over your frames and stacks folders (`library_copy.py`). Every write lands in the world, never in your real library.
   - **A fit.** It reads your recorded nights from the copy and sets the simulators to behave like your telescope (`fit/`).
   - **Stand-ins.** It starts the INDI device simulators (INDI is the device control system the telescope computer uses), a stand-in `ssh` and a guider. The exposure driver sets up the simulators and files the frames.
4. **The guider.** The app's simulated source uses the real PHD2 guiding program on a hidden screen. The TPM harness uses a stand-in that plays back a recorded guide log, so its results repeat. If PHD2 cannot start, the stand-in takes over and the app shows a status note.
5. The launcher runs the backend as its child, pointed at the world. The backend does not know it is in a simulation.
6. When the backend ends, the launcher stops the stand-ins and deletes the world. If the world cannot be built, the launcher runs the backend on an offline world with no telescope, and the app shows `SIMULATOR FAILED`.

When the mount points at a target you have already imaged, the exposure driver can hand the app one of your real frames instead of a drawn one (`frame_source.py`). The app then measures and stacks real data.

## Modules

| Module | What it does |
| --- | --- |
| `launch.py` | The launcher: builds the world, runs the backend, plays the operator step, watches connections, cleans up. |
| `observatory.py`, `settings.py`, `supervisor.py` | Make the world's folders and settings, and start and stop the stand-ins so none outlives its parent. |
| `library_copy.py`, `path_guard.py` | The throwaway library copy, and the check that its stored paths stay inside the world. |
| `fit/` | Turns your recorded nights into simulator settings (see "Fitted settings"). |
| `exposure_driver.py`, `device_settings.py`, `goto_scatter.py` | Set up the INDI simulators, give each go-to a fresh pointing error, and file each frame. |
| `frame_source.py` | Delivers one of your real frames in place of a drawn one. |
| `phd2_launch.py`, `guiding_operator.py` | Start the real PHD2 and bring it to guiding once. |
| `mock_phd2.py`, `guide_log_replay.py`, `guide_log_sample.txt` | The stand-in PHD2, which plays a recorded guide log. |
| `simulated_calibration.py` | Records a guider calibration and a focus model for the simulator. |
| `replay_driver.py`, `night_replay.py` | Harness only: play back a past night. |
| `observatory_guard.py`, `connection_guard.py`, `real_folders.py` | The guards: refuse settings that reach beyond this computer or name a real folder, and list connections that leave it. |
| `source_choice.py`, `errors.py` | The saved source choice (from `backend.public_interface`, which also gives `AstrometricsApp`, the client for backend calls on 127.0.0.1), and the layer's two errors. |
| `standin_ssh.sh` | A stand-in `ssh` that runs commands in the world's home folder. |

## How to run it

- **In the app:** choose Simulated under Settings, Observatory. The backend saves the choice and restarts, and the launcher builds the world.
- **From a shell:** `build/linux/run_backend.sh start`, or `python -m simulator.launch` directly.
- **Stand-ins only, no backend:** `python -m simulator.observatory start` and `stop`.
- **The harness:** see `build/tpm/README.md`.

The simulator needs the INDI programs. The real PHD2, `xvfb-run` (for the hidden screen) and the `gsc` star catalog (`sudo apt install gsc`) are optional. Without one of them the world still starts, and the app shows what is missing as a status note.

## The operator step

Once the backend answers, the launcher performs the steps an operator would take at the telescope. Through the backend's RPC methods it records a guider calibration and a focus model and puts the app in controller mode, so the app may command the simulated devices. With the real PHD2 it then starts guiding once. Log lines for this step start with `OPERATOR STEP`, and a failed call is only a warning. The step goes away when the app can command PHD2 and the camera on its own.

## Fitted settings

The INDI simulators start with made-up numbers. Before the stand-ins start, the launcher runs `python -m simulator.fit` on the library copy. It writes `<world>/fit_results.json`, which says what each simulator setting is and where the value came from. The table of settings, library calls and conversions is in the docstring of `fit/fitting.py`.

## Design rules

- **A layer around the app.** The core (`astrometricslib`, `wayfindinglib`, `backend`, `mcp_servers`) never imports `simulator/`; an import-linter contract checks this. The simulator uses only the libraries' public names and `backend.public_interface`. A change to the core for the simulator must also help a real observatory.
- **The backend owns the launch contract.** The source choice, its file and the restart exit code live in `backend/launch_contract.py`. The backend only reports the launch and saves the choice. The launcher builds the world.
- **Nothing leaves the computer.** In a simulated world the app sends no reports and makes no online lookups. It talks only to the stand-ins. The connection guard ends the session if a connection leaves this computer.
- **Drawn frames are marked.** A frame a camera simulator draws carries the `SYNTHETC` header keyword. Its quality measurements carry a warning that its noise, sky and depth values do not describe a real sky. A real frame delivered by `frame_source.py` does not carry it.

## Safety

- The layer never writes your real library. The world works on a copy, and the guards refuse settings that name your real folders.
- Every settings file the layer writes has a read-only `[Launch]` section that marks the world as a simulator and offline. The app refuses a change to its locked keys.
- The stand-ins use free local ports, never the usual ports of a real telescope or PHD2.
- If the simulator cannot start, the app runs offline. It never falls back to the real telescope.
- Every stand-in runs through `supervisor.py`, so none outlives the app.

The code is the reference for exact behavior, starting with `launch.py` and then `observatory.py`.
