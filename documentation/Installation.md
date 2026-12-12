# Installation

This page describes how to install the Astrometrics desktop app from source on Ubuntu Linux, check the installation, update the app and remove it. For the Python libraries, see [Using the libraries](api/using_the_libraries.md).

:::{note}
Ubuntu is the main supported system. Windows 11 runs the app from source for frames already on disk: viewing, stacking and quality measurements. The scripts `build\windows\setup_windows.ps1` and `build\windows\run_astrometrics.ps1` install and start it. Telescope control, the simulated observatory and downloading frames from the telescope computer do not work on Windows.
:::

## Requirements

The system packages need `sudo` rights and an internet connection. Processing frames already on disk requires only a computer. Capturing frames or moving a telescope also requires a motorized mount and a camera that work with INDI, the open standard that telescope software uses to talk to mounts and cameras.

| Software | Purpose |
| --- | --- |
| Git | Downloads the code |
| Python 3.15 or newer | Runs the backend, the program that performs the processing |
| Node.js 24 and npm | Runs the app window |
| Siril | Stacks frames. Stacking combines many frames into one image |
| INDI and build tools | Control the telescope hardware |

[Third-party notices](https://github.com/m1chae2/astrometrics/blob/main/THIRD_PARTY_NOTICES.md) lists the licenses of this software.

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

   The option `--siril-source=flatpak` installs Siril from Flathub. Only that version supports weighted stacking.

3. Install Node.js 24 or newer and npm if `node -v` shows an older version.

4. Create the Python environment and install the app into it.

   ```bash
   ./build/linux/setup_venv.sh
   ```

   The script also creates a default configuration when none exists.

5. Download Siril's star catalog, which its plate solver needs. Plate solving finds where on the sky an image points. The download is about 1.5 GB. Run the script without `sudo`.

   ```bash
   ./build/linux/setup_siril_catalog.sh
   ```

6. Check the settings, as described in the next section.

7. Start the app.

   ```bash
   ./astrometrics.sh start
   ```

   The first start downloads missing frontend packages. A splash screen shows while the backend loads.

## Configure the app

Open Settings with the Open settings button in the status header. Four settings need a check before use. The [settings reference](user_interface/manual/settings.md) describes every setting.

| Setting | Tab | Action |
| --- | --- | --- |
| Library Path | General | Set the folder for raw and calibration frames. Use a folder on the local disk |
| astrometry.net API Key | Processing | Enter the key. Only an image with no position in its header uses it |
| Siril Executable | Processing | The default applies to an Ubuntu install. For a Flathub install, enter the Flatpak command given in the settings reference |
| Stack Weight | Advanced | Leave blank for an Ubuntu install. For a Flathub install, a weighting option makes sharper frames count more |

:::{warning}
Stacking must use the `-cli` command of Siril, because the plain `siril` command starts the graphical build. The Ubuntu package does not support weighted stacking, which fails with `Unexpected argument to stacking`.
:::

The setup script never overwrites an existing configuration file.

### Graphics card

On a Linux laptop with an Intel card and an NVIDIA card, a setting in the configuration file selects the card that draws the app window. The comments in the file name the setting. The change takes effect after a restart.

### Simulated observatory

To run the app without a telescope, set Observatory source to Simulated in the Observatory tab of Settings. The [settings reference](user_interface/manual/settings.md#observatory-tab) describes the choice.

## Verify

1. Start the app and check its status.

   ```bash
   ./astrometrics.sh start
   ./astrometrics.sh status
   ```

   The status command reports that Electron, Vite and the backend are running.
2. The app window opens after the splash screen. The status dot in the right half of the status header represents the telescope mount. It is red until a mount is connected, including on a computer with no hardware.

Stop the app with `./astrometrics.sh stop`.

## Update

1. Stop the app with `./astrometrics.sh stop`.
2. Run `git pull`.
3. Run `./build/linux/setup_venv.sh` again, then `npm install`.
4. Start the app with `./astrometrics.sh start`.

On Windows, close the app, run `git pull` and run `build\windows\setup_windows.ps1` again.

## Uninstall

1. Stop the app with `./astrometrics.sh stop`.
2. Delete the repository folder.
3. Optional: delete `~/.config/astrometrics` (settings), `~/.local/share/astrometrics` (databases and saved scripts), `~/.local/state/astrometrics` (logs) and `~/.cache/astrometrics` (disposable files).

The frames stay in the library folder set as Library Path.

## Troubleshooting

**`No Python 3.15+ interpreter found`.** Install `python3.15`, or set `PYTHON_BIN` to the path of a 3.15 interpreter, and rerun `setup_venv.sh`.

**`Virtual environment ... appears broken`.** Run `./build/linux/setup_venv.sh --force`, which rebuilds `.venv`.

**`pyindi-client install failed`.** Run `install_ubuntu_deps.sh`, then `setup_venv.sh` again. Without the package, the mount shows as disconnected.

**`Backend process died during startup`, or the splash screen does not close.** Read the backend log in `~/.local/state/astrometrics/logs/run/`.

**A port is in use.** Run `./astrometrics.sh stop` to free the ports.

**Plate solving fails.** Siril 1.4 or newer and its star catalog are required. Run `./build/linux/setup_siril_catalog.sh --check` to see whether the catalog is present. An image with no position in its header also needs the astrometry.net API Key in Settings.

## Related pages

- [First session](Getting_Started.md)
- [Using the libraries](api/using_the_libraries.md)
