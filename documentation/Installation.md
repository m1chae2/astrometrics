# Installation

This page describes how to install the Astrometrics desktop app from source on Ubuntu Linux, check the installation, update the app and remove it. For the Python libraries, see [Using the libraries](api/using_the_libraries.md).

:::{note}
Ubuntu is the main supported system. Windows 11 runs the app from source for frames already on disk: viewing, stacking and quality measurements. Run `build\windows\setup_windows.ps1` once in PowerShell, then start the app with `build\windows\run_astrometrics.ps1`. The script needs Python 3.15, Node.js and the Visual Studio C++ Build Tools. Telescope control, the simulated observatory and downloading frames from the telescope computer do not work on Windows. Frames must be on the same drive as `%LOCALAPPDATA%`, usually `C:`.
:::

## Requirements

The system packages need `sudo` rights and an internet connection. Opening and processing frames already on disk requires only a computer. Capturing frames or moving a telescope also requires a motorized mount and a camera that work with INDI, the open standard that telescope software uses to talk to mounts and cameras.

| Software | Purpose |
| --- | --- |
| Git | Downloads the code |
| Python 3.15 or newer | Runs the backend, the Python program that performs the processing |
| Node.js 24 and npm | Runs the app window |
| Siril | Stacks frames. Stacking combines many frames into one image |
| INDI and build tools | Control the telescope hardware |

Each item is third-party software under its own license. [Third-party notices](https://github.com/m1chae2/astrometrics/blob/main/THIRD_PARTY_NOTICES.md) lists the licenses.

## Install

1. Download the code and change to its folder.

   ```bash
   git clone https://github.com/m1chae2/astrometrics.git
   cd astrometrics
   ```

2. Install the system packages. This takes several minutes.

   ```bash
   sudo ./build/linux/install_ubuntu_deps.sh
   ```

   The option `--siril-source=flatpak` installs Siril from Flathub instead of Ubuntu. Only the Flathub version supports weighted stacking.

3. Install Node.js 24 and npm if `node -v` does not show version 24 or newer.

4. Create the Python environment and install the app into it.

   ```bash
   ./build/linux/setup_venv.sh
   ```

   The script also copies the configuration template to `~/.config/astrometrics/astrometrics.config.toml` when no configuration exists.

5. Download Siril's star catalog, which its plate solver needs. Plate solving finds where on the sky an image points. The download is about 1.5 GB. Run the script as the current user, not with `sudo`.

   ```bash
   ./build/linux/setup_siril_catalog.sh
   ```

6. Edit the configuration file, as described in the next section.

7. Start the app.

   ```bash
   ./astrometrics.sh start
   ```

   The first start downloads missing frontend packages. A splash screen shows while the backend loads its star catalog.

## Configure the app

The configuration file is `~/.config/astrometrics/astrometrics.config.toml`. Four settings must be checked before use.

| Setting | Section | Action |
| --- | --- | --- |
| `frames_path` | `[Image Library]` | Set the folder for raw and calibration frames. Use a folder on the local disk. |
| `api_key` | `[Processing.Astrometry.Online Solver]` | Enter the astrometry.net API key. Only an image with no position in its header uses it. |
| `siril_executable` | `[Processing.Siril]` | The default, `siril-cli`, applies to an Ubuntu install. For a Flathub install, set `flatpak run --command=siril-cli org.siril.Siril`. |
| `stack_weight` | `[Processing.Siril]` | Leave blank for an Ubuntu install. For a Flathub install, `wfwhm` enables weighted stacking. |

:::{warning}
Stacking must use the `-cli` command of Siril. The plain `siril` command starts the graphical build, which needs a display. The Ubuntu package does not support weighted stacking, and stacking then fails with `Unexpected argument to stacking`.
:::

The setup script never overwrites an existing configuration file. After an update, compare the file with `astrometricslib/astrometrics.config.example.toml` for new settings.

### Graphics card

On a Linux laptop with an Intel card and an NVIDIA card, the `gpu` setting in the `[Frontend]` section selects the card that draws the app window: `auto` (the default), `intel` or `nvidia`. The change takes effect after a restart.

### Simulated observatory

To run the app without a telescope, open **Settings**, then **Observatory**, and set **Observatory source** to **Simulated**. The app then shows a temporary copy of the library and a simulated telescope. A **SIMULATOR** chip stays in the top bar. Setting the source back to **Real** deletes the temporary copy. The simulator does not run on Windows.

## Verify

1. Start the app and check its status.

   ```bash
   ./astrometrics.sh start
   ./astrometrics.sh status
   ```

   The status command prints `Electron is running`, `Vite is running` and `Backend is running`.
2. The app window opens after the splash screen. The status dot at the right of the top bar represents the telescope mount. It is red until a mount is connected, including on a computer with no hardware.

Stop the app with `./astrometrics.sh stop`.

## Update

1. Stop the app with `./astrometrics.sh stop`.
2. Run `git pull`.
3. Run `./build/linux/setup_venv.sh` again, then `npm install`.
4. Start the app with `./astrometrics.sh start`.

On Windows, close the app, run `git pull`, run `build\windows\setup_windows.ps1` again and start the app from its shortcut.

## Uninstall

1. Stop the app with `./astrometrics.sh stop`.
2. Delete the repository folder.
3. Optional: delete `~/.config/astrometrics` (settings), `~/.local/share/astrometrics` (databases and saved scripts), `~/.local/state/astrometrics` (logs) and `~/.cache/astrometrics` (disposable files). Back up the databases first if they may be needed again.

The frames stay in the `frames_path` folder. On Windows, also delete the Astrometrics shortcuts and `%LOCALAPPDATA%\astrometrics`.

## Troubleshooting

**`No Python 3.15+ interpreter found`.** Install `python3.15`, or set `PYTHON_BIN` to the path of a 3.15 interpreter, and rerun `setup_venv.sh`.

**`Virtual environment ... appears broken`.** Run `./build/linux/setup_venv.sh --force`, which rebuilds `.venv`.

**`pyindi-client install failed`.** Run `install_ubuntu_deps.sh`, then `setup_venv.sh` again. Without the package, the mount always shows as disconnected.

**`Backend process died during startup`, or the splash screen does not close.** Read the backend log, `~/.local/state/astrometrics/logs/run/backend.log`.

**A port is in use.** Run `./astrometrics.sh stop`, which frees the ports of an earlier run.

**Plate solving fails.** Siril 1.4 or newer and its star catalog are required. Run `./build/linux/setup_siril_catalog.sh --check` to see whether the catalog is present. An image with no position in its header also needs `api_key`.

## Related pages

- [First session](Getting_Started.md)
- [Using the libraries](api/using_the_libraries.md)
