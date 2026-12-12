# Installation

*Version 2.4 · 2026-11-28 · Status: current*

This page describes installing the Astrometrics desktop app from source on Linux, checking the installation, updating the app, and removing it. Windows 11 uses a separate setup, described in the note below. For the Python library alone, see the [library quick start](how_to/library_quick_start.md).

:::{note}
Ubuntu is the main supported system. The rest of this page applies to it. Windows 11 runs the app from source for frames already on disk: viewing, stacking with Siril and the quality measurements. Run `build\windows\setup_windows.ps1` once in PowerShell. The script requires Python 3.15, Node.js and the Visual Studio C++ Build Tools (for one small compiled module). It sets up a Python environment and the Node packages. It downloads Siril (stacking) and GraXpert (removes the sky gradient from the preview image) from their own projects, each checked against a pinned checksum, and needs no administrator rights. Start the app with `build\windows\run_astrometrics.ps1` or with the shortcut that `build\windows\install_desktop_icon.ps1` creates. That script also adds Astrometrics to the **Open with** menu of `.fits` and `.fit` files. Opening a file that way starts the app, but the app does not yet show the file.

These parts do not work on Windows:

- Telescope control and the simulated observatory. Both need INDI, which is not available on Windows.
- Downloading frames from the telescope computer, which uses `rsync`.
- A packaged installer. Windows runs from a copy of the source code.

Windows limits a path to 260 characters unless long paths are enabled. A deep library folder, for example on Google Drive, can exceed this limit. The setup script warns when long paths are disabled and prints the command that enables them. The command requires administrator rights and a restart.

The frames must be on the same drive as `%LOCALAPPDATA%`, usually `C:`. Siril reads them through hard links, which work only within one NTFS drive. Stacking frames on another drive, or in a Google Drive or network folder, stops with an error.
:::

## Requirements

**System.** A Linux computer. The system-package script (`install_ubuntu_deps.sh`) is written for Ubuntu and uses `apt`. It requires `sudo` rights and an internet connection.

**Hardware.** Opening and processing frames already on disk requires only a computer. Capturing frames or moving a telescope also requires a motorized mount and a camera that work with INDI. INDI is the open standard that telescope software uses to communicate with mounts, cameras and focusers. The installer adds the INDI packages.

**Software.** The installation steps install or set up each item.

Each item is third-party software under its own license, which applies on installation. Some items are not open source. [Third-party notices](https://github.com/m1chae2/astrometrics/blob/main/THIRD_PARTY_NOTICES.md) lists each license and the acknowledgements to include when you publish results.

| Software | Purpose | Source |
| --- | --- | --- |
| Git | Downloads the code | Your package manager |
| Python 3.15 or newer | Runs the backend, the Python program that performs the processing | `install_ubuntu_deps.sh` adds it from the deadsnakes package archive |
| Node.js 24 and npm | Runs the app window (built with Electron, a toolkit for desktop apps) | Installed separately. `install_ubuntu_deps.sh` does not add it |
| Siril | Stacks frames. Stacking combines many frames into one image | `install_ubuntu_deps.sh` |
| INDI and `swig`, `build-essential` and other build tools | Controls the telescope hardware | `install_ubuntu_deps.sh` |
| Siril's plate solver | Determines which part of the sky an image shows | Included with Siril 1.4 or newer. Step 5 sets up its star catalog. An image with no position uses the online astrometry.net service, which requires an API key |

The project tests use Node.js 24. On Ubuntu under WSL (Windows Subsystem for Linux), `sudo ./build/linux/setup_wsl.sh` installs it from NodeSource.

## Installation

1. Download the code and change to its folder.

   ```bash
   git clone https://github.com/m1chae2/astrometrics.git
   cd astrometrics
   ```

2. Install the system packages. This takes several minutes.

   ```bash
   sudo ./build/linux/install_ubuntu_deps.sh
   ```

   `--help` lists the optional settings.

   **Siril source.** `--siril-source=apt` is the default. It uses the Ubuntu package, which stays at the version Ubuntu ships. `--siril-source=flatpak` installs Siril from Flathub, which tracks new releases more closely and is the only choice that supports weighted stacking. Example:

   ```bash
   sudo ./build/linux/install_ubuntu_deps.sh --siril-source=flatpak
   ```

3. Install Node.js 24 and npm if `node -v` does not show version 24 or newer.

4. Create the Python environment and install the app into it.

   ```bash
   ./build/linux/setup_venv.sh
   ```

   The script creates a `.venv` folder in the repository, installs the app and its Python packages, and copies the configuration template to `~/.config/astrometrics/astrometrics.config.toml` when no configuration exists. Repeated runs skip completed steps.

5. Set up Siril's star catalog. Siril's plate solver, which determines where each image points, reads the Gaia star catalog (about 1.5 GB) from disk. The script downloads the catalog, checks it against a pinned size and checksum, and rejects a file that does not match. A matching catalog created by the Siril installer is kept. Without the catalog, a frame with a header position is not solved, and a frame with no position goes to the online service.

   ```bash
   ./build/linux/setup_siril_catalog.sh --check   # report only; changes nothing
   ./build/linux/setup_siril_catalog.sh           # download it if it is missing
   ```

   Run the script as the current user, not with `sudo`. On Windows, `setup_windows.ps1` performs this step.

6. Edit the configuration file, as described in the next section.

7. Start the app.

   ```bash
   ./astrometrics.sh start
   ```

   The first start downloads missing frontend packages with `npm install`. A splash screen shows while the backend loads its star catalog.

## Configure the app

The configuration file is `~/.config/astrometrics/astrometrics.config.toml`. Four settings have no suitable default and must be checked before use.

| Setting | Section | Action |
| --- | --- | --- |
| `frames_path` | `[Image Library]` | Set the folder for raw and calibration frames. Use a folder on the local disk. |
| `api_key` | `[Processing.Astrometry.Online Solver]` | Enter the astrometry.net API key. Only an image with no position in its header uses it. |
| `siril_executable` | `[Processing.Siril]` | The default, `siril-cli`, applies to an `apt` install. For a Flathub install, set `flatpak run --command=siril-cli org.siril.Siril`. |
| `stack_weight` | `[Processing.Siril]` | Blank for an `apt` install. For a Flathub install, `wfwhm` enables weighted stacking. |

The installer prints the values to use when it finishes. It does not edit the file.

:::{warning}
Stacking must use Siril's `-cli` command. The plain `siril` and `flatpak run org.siril.Siril` commands start the graphical build, which requires a display.
:::

:::{warning}
Weighted stacking (`stack_weight = wfwhm`) requires a Siril that accepts the `-weight=` argument of the `stack` command. The Ubuntu `apt` package does not. Stacking then fails with `Unexpected argument to stacking`. For this reason `stack_weight` ships blank.
:::

### Graphics card selection

On Linux, a laptop with an Intel card and an NVIDIA card can draw the app window on either card. The `gpu` setting in the `[Frontend]` section selects the card. The environment variable `ASTROMETRICS_GPU` overrides the file for one start.

| Value | Meaning |
| --- | --- |
| `auto` (default) | NVIDIA when the charger is plugged in and the NVIDIA driver for render offload is installed. Intel on battery or without that driver. |
| `intel` | Always the Intel card. |
| `nvidia` | Always the NVIDIA card. Falls back to Intel when the driver is missing. |

The app selects the card at start and cannot switch while running. Connecting or disconnecting the charger takes effect after a restart. The start-up log (`electron.log`) records the requested card and the card the window received. If NVIDIA was selected but the window did not receive it, the app restarts once on Intel.

On Windows the `gpu` setting has no effect. At every start, including on battery, the app requests the high-performance card (the NVIDIA or AMD card beside an Intel one) from Windows. On a computer with one card the request changes nothing. The start-up log, `main.log` in `%LOCALAPPDATA%\astrometrics\logs`, names the card the window received on the line that starts with `GPU:`.

GraXpert, which removes the sky gradient from the preview image, selects its own card. On Windows it uses the graphics card through DirectML, the Microsoft interface for running AI models on any graphics card.

### Siril tools on an NVIDIA graphics card

Siril's AI tools can run on an NVIDIA graphics card, which is usually faster than the processor. The tools are GraXpert, StarNet2 (removes stars from an image) and the Python scripts Siril runs, such as GraXpert-AI and Cosmic Clarity. With the Flathub Siril, each tool requires permissions for the Siril sandbox, NVIDIA CUDA libraries at fixed versions, a GPU build of ONNX Runtime (the library that runs the AI models) and two wrapper scripts. The optional script `build/linux/setup_siril_gpu.sh` installs these pieces. Without it, the tools run on the processor.

1. Install Siril from Flathub (`--siril-source=flatpak`), open it once and run any script from its **Scripts** menu. Siril then creates its Python environment and settings file.
2. Install GraXpert and StarNet2 in `~/Applications`, or note their locations.
3. List the planned changes. This step changes nothing.

   ```bash
   ./build/linux/setup_siril_gpu.sh --dry-run
   ```

4. Close Siril, then run the script.

   ```bash
   ./build/linux/setup_siril_gpu.sh
   ```

   Run the script as the current user, not with `sudo`. It downloads 2 to 3 GB of libraries from PyPI and checks each file against a pinned checksum. NVIDIA CUDA and cuDNN libraries fall under NVIDIA license agreements, which are not open source. Before the first download, the script shows the address of each agreement and requests acceptance. Answer `y` to continue. Without a terminal, add `--accept-nvidia-license`. If GraXpert or StarNet2 is in another location, add `--graxpert=<path>` or `--starnet=<path>`.

5. Check the result. Every part shows `ready`.

   ```bash
   ./build/linux/setup_siril_gpu.sh --check
   ```

The script adds only missing settings and removes none. It fills the GraXpert setting of the app (`graxpert_executable`) and the StarNet and GraXpert settings of Siril only when they are empty. On a computer without an NVIDIA card or without the Flathub Siril, it reports this and stops without an error. GraXpert 4 also requires NVIDIA CUDA 13 libraries in `/usr/local/cuda`. The script reports whether they are present but does not install them. Details are in `build/linux/README.md`.

Windows requires none of this. The Siril Windows installer has no sandbox, and GraXpert uses the graphics card through DirectML.

### Storage layout

Each kind of file has its own location. The library folders follow the settings. The other folders follow the Linux standard for program files (the XDG Base Directory layout), so a backup tool can skip the disposable folders and a cache can be cleared in one step. On Windows they are in `%LOCALAPPDATA%\astrometrics`, the folder Windows keeps for per-user program files on the computer. The databases and the settings file are in that folder, the disposable files are in `Cache` inside it, and the logs, including the launcher's `logs\run`, are in `logs`. The browser profile of the Electron app is in `Electron` in the same folder, not in the roaming profile (`%APPDATA%`), which Windows copies between computers.

| Tier | What it holds | Example location | Setting |
| --- | --- | --- | --- |
| Working library | Raw and calibration frames, stacks, previews, processed images | `~/Astrometrics/Library` (local disk) | `frames_path`, `stacks_path` |
| Backup copy | The same library, kept in step automatically | `drive:Library` on Google Drive | None |
| Settings | `astrometrics.config.toml` (the Electron app keeps its own browser profile in the same folder) | `~/.config/astrometrics` | None |
| Local data | The databases (`astrometrics.db`, `astrometrics_log.db`), `calibration_frames.json`, the star catalog, the observatory database and Ekos logs (`wayfinding/`), the capability-gap database, saved scripts (`scripts/`) | `~/.local/share/astrometrics` | `path` (leave empty) |
| Logs | App and Siril logs (`logs/`), backend and Electron console output (`logs/run/`, earlier runs in `logs/run_archive/`), the stop-time backup log | `~/.local/state/astrometrics` | None |
| Disposable files | Scratch files, Siril work folders, Gaia caches, locks, local database snapshots (`backup/`), integrity manifests | `~/.cache/astrometrics` | None |

The working library is on the local disk, so frames and stacks open at disk speed and work offline. Set `frames_mount_point` only when the library is on a drive that can be absent, such as a USB disk. The databases also belong on the local disk, because SQLite requires file locking that a network mount does not reliably provide.

**Backups.** Optional scripts keep two kinds of copy. One copies the library frames to Google Drive with rclone, a command-line program that syncs files with cloud storage. The other saves database snapshots to the local `backup/` folder, to recover from a faulty app change. `build/linux/install_backup_timer.sh` sets up the systemd user timers that run them. Each script, its limits and its options are described in `astrometricslib/scripts/README.md`.

**Database copies on a synced folder.** `backup_path` in `[Image Library]` stores the database snapshots in a folder that a sync program copies off the computer, such as a Google Drive folder. The databases stay on the local disk. Each snapshot is made locally and moved to `backup_path` when complete, so the sync program never uploads a partial copy. With `backup_path` set, the backend runs the backup every 4 hours while the app is open and once when it stops. This is the database backup method on Windows, which has no systemd timer.

**Cleanup.** `./build/linux/clean_caches.sh` deletes disposable files from `~/.cache/astrometrics`. `--dry-run` lists the files without deleting them.

### Simulated observatory

To run the app without a telescope, open **Settings**, then **Observatory**, and set **Observatory source** to **Simulated**. The app then shows a temporary copy of the library and a simulated telescope on the same computer. Simulated frames download, analyze and review with the normal code. The real library is read only: every change goes to a temporary folder in `~/.local/share/astrometrics-simulator`, which is deleted when the source is set back to **Real**.

Switching restarts the backend and waits until the simulated telescope is running. A **SIMULATOR** chip stays in the top bar. **SIMULATOR FAILED** means the simulator could not start, and the app then has no telescope (never the real one). The simulator requires `fuse-overlayfs`, `indiserver`, the `indi_simulator_*` drivers and `rsync`, and does not run in the packaged app. It does not run on Windows, where INDI is not available: the **Simulated** button is disabled, and its tooltip gives the reason.

## Verification

1. The last lines of `setup_venv.sh` show a check mark next to `astrometricslib` and `wayfindinglib`. The script stops with an error if either import fails.
2. Start the app and check its status.

   ```bash
   ./astrometrics.sh start
   ./astrometrics.sh status
   ```

   The status command prints `Electron is running`, `Vite is running` and `Backend is running`. Vite is the development server that feeds the app window.
3. The app window opens after the splash screen. The status dot at the right of the top bar represents the telescope mount. It is red until a mount is connected, including on a computer with no hardware.
4. To verify telescope control, run `./build/linux/verify_indi_client.sh`. It tests that the real INDI client is active and not the no-op stand-in that `setup_venv.sh` uses as a fallback.

Stop the app with `./astrometrics.sh stop`.

## Update

1. Stop the app with `./astrometrics.sh stop`.
2. Get the new code with `git pull`.
3. Run `./build/linux/setup_venv.sh` again, then `npm install`.
4. Start the app with `./astrometrics.sh start`.

On Windows, in PowerShell:

1. Close the app, or stop its services with `build\windows\run_astrometrics.ps1 -Stop`.
2. Get the new code with `git pull`.
3. Run `build\windows\setup_windows.ps1` again. It updates the Python and Node packages and rebuilds the UI MCP server. When the new code pins a newer Siril or GraXpert, the script installs that version. It never replaces a Siril or GraXpert installed separately.
4. Start the app from its shortcut.

The setup script never overwrites an existing configuration file. When a new version adds settings, compare the file with `astrometricslib/astrometrics.config.example.toml`.

## Uninstall

No uninstall script exists. Manual removal:

1. Stop it with `./astrometrics.sh stop`.
2. Delete the repository folder, which also removes `.venv`, `node_modules` and `.run_pids`.
3. Optional: delete the user folders in the storage table. `~/.local/share/astrometrics` holds the databases and saved scripts; back them up first if they may be needed again.
4. Optional: if you ran `build/linux/install_backup_timer.sh`, disable its systemd user units and delete them from `~/.config/systemd/user`. If you ran `build/linux/install_desktop_icon.sh`, delete the launcher it wrote to `~/.local/share/applications`.

The system packages stay installed and can be removed with `apt` when no other program needs them. The frames are in the `frames_path` folder, which these steps leave unchanged.

On Windows:

1. Close the app, then run `build\windows\run_astrometrics.ps1 -Stop`.
2. Delete the `Astrometrics` shortcuts from the Desktop and the Start menu, and unpin it from the taskbar. Also delete the hidden `Electron.lnk` in `%APPDATA%\Microsoft\Windows\Start Menu\Programs`, which the app needs to show notifications.
3. Delete the repository folder, which also removes `.venv-win` and `node_modules`.
4. Optional: delete `%LOCALAPPDATA%\astrometrics`. It holds the databases and settings, the Siril and GraXpert installed by setup, the logs (`logs`), the scratch files (`Cache`) and the browser profile of the app (`Electron`). Back up the database files first if they may be needed again.
5. Optional: delete `~\.config\astrometrics`, which holds the settings, and the registered link handler with `reg delete HKCU\Software\Classes\astrometrics /f`.

The frames and any database copies in `backup_path` are in folders that these steps leave unchanged.

## Troubleshooting

**`No Python 3.15+ interpreter found`.** `setup_venv.sh` accepts only Python 3.15 or newer, because the code uses syntax that older versions reject. Install `python3.15`, or set `PYTHON_BIN` to the path of a 3.15 interpreter, and rerun the script.

**`Virtual environment ... appears broken`.** Run `./build/linux/setup_venv.sh --force`, which deletes and rebuilds `.venv`.

**`pyindi-client install failed`.** The telescope-control package requires system build packages. Without it, the app uses a stand-in and the mount always shows as disconnected. Run `install_ubuntu_deps.sh`, then `setup_venv.sh` again.

**`compiling _extractor_c.c failed`.** The spectrum trail fit requires this compiled module, so `setup_venv.sh` stops. Install `build-essential` and `python3-dev` (the installer adds them) and rerun `setup_venv.sh`. On Windows, `setup_windows.ps1` runs `build\packaging\build_extractor_c.py` for the same step, which requires the Visual Studio Build Tools with the "Desktop development with C++" workload.

**`Backend process died during startup`, or the backend times out.** The script prints the last lines of the backend log. The full log is `~/.local/state/astrometrics/logs/run/backend.log`. The splash screen waits for the backend, so this log is the first check when the splash screen does not close.

**The app does not start, or a port is in use.** An earlier run may still hold a port. `./astrometrics.sh stop` stops the app and frees the Vite port (5173 by default), the Electron debug port (9222) and the backend port (5000). It force-ends any process that listens on them.

**`Unexpected argument to stacking`.** Siril is too old for weighted stacking. Leave `stack_weight` blank, or reinstall Siril with `--siril-source=flatpak`.

**Plate solving fails.** Siril requires version 1.4 or newer and its star catalog (step 5). `./build/linux/setup_siril_catalog.sh --check` reports whether the catalog is present. An image with no position in its header requires `api_key` for the online service.

## Related pages

- [First session](Getting_Started.md)
- [Library quick start](how_to/library_quick_start.md).
