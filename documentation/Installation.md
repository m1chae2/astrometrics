# Installation

This page covers the installation of the Astrometrics desktop app from source on Ubuntu Linux, and the Windows installer. For the Python libraries, see [Using the libraries](api/using_the_libraries.md). This page explains the requirements, the installation steps, the configuration, the check of the installation, updates, removal and troubleshooting.

:::{note}
Ubuntu is the main supported system. Windows 11 runs the app too: viewing, stacking and measuring frames that are on disk, and control of a telescope on your network. Use the [Windows installer](#windows-installer), or install from source: run `build\windows\setup_windows.ps1` once in PowerShell. It needs Node.js and the Visual Studio C++ Build Tools, and installs uv, Python 3.15 and the Python and Node packages without administrator rights. It uses the Siril and GraXpert that are on the computer, and downloads its own copy of one that is missing. Start the app with `build\windows\run_astrometrics.ps1`. Keep the frames on the same drive as `%LOCALAPPDATA%`, usually `C:`, because Siril reads them through links that work only within one drive. The setup script warns when Windows long paths are off and prints the command that turns them on. Downloading frames from the telescope computer does not work on Windows yet. The [simulated observatory](#simulated-observatory) works after one more setup step.
:::

## Windows installer

The installer puts the app on Windows 11 for the current user, without administrator rights. It needs no Python or Node.js, because the app carries its own copy of the backend.

1. Download `Astrometrics-Setup-<version>-x64.exe` and `SHA256SUMS` from the [releases page](https://github.com/m1chae2/astrometrics/releases).
2. Optional: check the download. In PowerShell, `Get-FileHash .\Astrometrics-Setup-<version>-x64.exe` prints a checksum that must match the line for the installer in `SHA256SUMS`.
3. Run the installer. It is not signed, so Windows SmartScreen warns that it protected the PC. Select More info, then Run anyway.
4. Start Astrometrics from the Start menu or the desktop shortcut.

The app is installed in `%LOCALAPPDATA%\Programs\astrometrics`. Its settings, databases and logs are in `%LOCALAPPDATA%\Astrometrics`. The installer adds Astrometrics to the Open with menu of FITS files without making it the default program.

Astrometrics organizes your images and works through them with [Siril](https://siril.org/download/), which you install yourself. Siril 1.4 or newer is needed. Astrometrics finds it at every start. It also uses the [GraXpert](https://graxpert.com/) and [StarNet](https://www.starnetastro.com/) that are set in Siril's preferences: GraXpert evens out the sky, and StarNet separates the stars from the rest of the picture. The Processing tab of [Settings](user_interface/manual/settings.md#processing-tab) shows which of the three were found, with a link to each one that is missing. Plate solving with Siril's star catalog needs the installation from source.

To update, run the newer installer. To remove the app, use Settings, then Apps, then Installed apps in Windows. Removing it keeps `%LOCALAPPDATA%\Astrometrics` and the frames.

## Requirements

The system packages need `sudo` rights and an internet connection. Processing frames already on disk requires only a computer. Capturing frames or moving a telescope also requires a motorized mount and a camera that work with INDI, the open standard that telescope software uses to talk to mounts and cameras.

| Software | Purpose |
| --- | --- |
| Git | Downloads the code |
| uv and Python 3.15 | Runs the backend, the program that performs the processing. uv installs Python and the Python packages |
| Node.js 26 and npm | Runs the app window |
| Siril | Stacks frames. Stacking combines many frames into one image |
| INDI and build tools | Control the telescope hardware |
| python3-gi and geoclue-2.0 (optional) | Let Settings fill in the location of this computer |

The setup script installs uv and Python 3.15 for the current user, without `sudo`. Node.js is installed separately. On Ubuntu under WSL (Windows Subsystem for Linux), `sudo ./build/linux/setup_wsl.sh` installs it.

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

3. Install Node.js 26 and npm if `node -v` shows an older version.

4. Create the Python environment and install the app into it.

   ```bash
   ./build/linux/setup_venv.sh
   ```

   The script installs uv in `~/.local/bin` if it is missing, then Python 3.15, and creates the `.venv` folder in the repository. Three packages depend on the computer and are optional: telescope control, a faster period search and support for an NVIDIA graphics card. A failed install of one of them is a warning, not an error. The script also creates a default configuration when none exists, and running it again is safe.

   The graphics card support needs extra care on Python 3.15. No ready-made package of it exists for that Python version yet, so the script builds it from its source code. The build needs the NVIDIA CUDA toolkit with its compiler, `nvcc`, in `/usr/local/cuda` or in the folder the `CUDA_PATH` variable names. It can take up to about 20 minutes. Without the toolkit, the script prints a warning and photometry uses the processor instead of the graphics card, with the same results.

5. Download Siril's star catalog, which its plate solver needs. Plate solving finds where on the sky an image points. The download is about 1.5 GB. Run the script without `sudo`.

   ```bash
   ./build/linux/setup_siril_catalog.sh
   ```

6. Download the star catalogs the app reads on your computer before it asks online services. An online service is asked once for what is still missing; if it fails, the run goes on with what is stored, and a later run tries again. They name bright stars, galaxies and nebulae, give their catalog spectral types and list known variable stars. The download is about 1.2 GB. Run the script without `sudo`.

   ```bash
   ./build/linux/setup_offline_catalogs.sh
   ```

7. Check the settings, as described in the next section.

8. Start the app.

   ```bash
   ./astrometrics.sh start
   ```

   The first start installs missing frontend packages with `npm ci`.

## Download the Gaia star catalog

This step is optional. Gaia is a European Space Agency catalog of star positions and brightness. You can keep its stars down to magnitude 18 on your computer, for the sky north of declination −45 degrees. Magnitude is a brightness scale on which larger numbers are fainter, and declination is a star's angle north or south of the sky's equator. The app then names these stars without the network and downloads only fainter ones. The Planetarium also draws its faint stars from this copy when the view is zoomed in.

The download reads about 65 GB from a public copy that the Space Telescope Science Institute keeps, and about 11 GB stays on your disk. No account is needed. It takes one to several hours, depending on your connection, so keep the computer awake. Run the script without `sudo`. It reads the files with an extra tool that it sets up in a temporary place, apart from the app.

```bash
./build/linux/setup_offline_catalogs.sh --gaia
```

You can stop it with Ctrl+C at any time and start it again. It continues where it stopped, and the app uses the part that is already there. This command shows the size and how far the download is:

```bash
./build/linux/setup_offline_catalogs.sh --gaia --check
```

## Configure the app

Open Settings with the Open settings button in the status header. Four settings need a check before use. The [settings reference](user_interface/manual/settings.md) describes every setting.

| Setting | Tab | Action |
| --- | --- | --- |
| Library Path | General | Set the folder for raw and calibration frames. Use a folder on the local disk |
| astrometry.net API Key | Processing | Enter the key. Only an image with no position in its header uses it |
| Siril Executable | Processing | The default applies to an Ubuntu install. For a Flathub install, enter the Flatpak command given in the settings reference |
| Stack Weight | Advanced | Leave blank. The app then decides how much each frame counts |

:::{warning}
Stacking must use the `-cli` command of Siril, because the plain `siril` command starts the graphical build. The Ubuntu package does not support weighted stacking, which fails with `Unexpected argument to stacking`.
:::

### Graphics card

On a Linux laptop with an Intel card and an NVIDIA card, the settings file `~/.config/astrometrics/astrometrics.config.toml` selects the card that draws the app window. Under `[Frontend]`, set `gpu` to `intel` or `nvidia`; the default, `auto`, lets the system choose. The change takes effect after a restart.

### Simulated observatory

To run the app without a telescope, set Observatory source to Simulated in the Observatory tab of Settings. The [settings reference](user_interface/manual/settings.md#observatory-tab) describes the choice.

On Windows, the simulated observatory needs WSL (Windows Subsystem for Linux), which runs Linux programs inside Windows. Nothing else in the app needs it. The setup takes about 9 GB of disk space.

1. In the Observatory tab of Settings, select Set Up Simulator and confirm. If WSL is not on the computer, Windows asks for permission to install it.
2. If the app asks for it, restart Windows and select Set Up Simulator again.
3. When the setup is done, set Observatory source to Simulated.

The setup makes a Linux system called Astrometrics in WSL and changes no other Linux system. After an update of the app, the simulator may need the setup again; Settings then says so. In an installation from source, `build\windows\setup_simulator.ps1` does the same setup, and its option `-Distribution` uses a Linux system you already have.

The simulated observatory on Windows starts with an empty library of its own and does not show the frames of the Windows app. To remove it, set Observatory source to Real, then run this command in PowerShell. It deletes the Linux system with everything in it.

```powershell
wsl --unregister Astrometrics
```

## Verify

1. Start the app and check its status.

   ```bash
   ./astrometrics.sh start
   ./astrometrics.sh status
   ```

   The status command reports that Electron, Vite and the backend are running.
2. The app window opens after the splash screen. The status dot in the right half of the status header represents the telescope mount. It is red until a mount is connected, including on a computer with no hardware.

Stop the app with `./astrometrics.sh stop`.

## Set up the telescope computer

The telescope computer is a Raspberry Pi with StellarMate. It runs KStars, whose part Ekos runs the telescope, and PHD2, the guiding program. Astrometrics sets it up, apart from a few steps that stay with you.

1. In the Observatory tab of Settings, enter its name under Mount Hostname and save.
2. If this computer may not log in to it yet, the tab shows Telescope computer setup. Press Open setup terminal. The terminal says what it will do, then asks for the password of the user on the telescope computer. Astrometrics never sees the password.
3. Open KStars on the telescope computer. If it was never opened before, its Startup Wizard asks for your location. Answer it, because nothing else works until it is closed. StellarMate may have done this already.
4. Make your equipment profile in Ekos and connect it.
5. Set the optical trains. An *optical train* tells Ekos which camera looks through which telescope. Ekos makes them at the first connection, opens a window with them, and often gets them wrong: then no picture can be solved. In that window:
   - Press Telescopes & Lenses and add your main telescope and your guide scope, each with its aperture and focal length.
   - In the train Primary, choose the main telescope under Scope/Lens and the main camera under Camera.
   - In the train Secondary, choose the guide scope and the guide camera.
6. Name the filters of the filter wheel in Ekos.
7. Restart the telescope computer.

When it may command the telescope, Astrometrics then fills in what is missing:

- A small recorder notes the supply voltage, the energy used and the temperature.
- PHD2 gets a profile for your guide camera and mount, and opens with the desktop.
- Ekos guides with PHD2.
- Ekos focuses through the Luminance filter while the grating is in the light path.
- The GPS driver no longer sets the clock.
- The clock takes its time from the internet, and without internet from a GPS receiver. When the telescope computer asks a password for this, the same button in Settings opens a terminal for it.

Each item is filled in only once, and only when it is not set. A setting that you change or remove later stays as you left it. Nothing is changed while a session runs. What has to wait for PHD2 or Ekos to close is filled in when the telescope computer next starts.

## Update

1. Stop the app with `./astrometrics.sh stop`.
2. Run `git pull`.
3. Run `./build/linux/setup_venv.sh` again, then `npm ci`.
4. Start the app with `./astrometrics.sh start`.

On Windows, close the app, run `git pull` and run `build\windows\setup_windows.ps1` again.

### Move the library to the new layout

This version stores targets, stacks and frames in a new layout, and the app does not open a library in the old one. Move the library once, after step 3 and before you start the app.

1. Keep the app stopped. The move first copies the database to the local backup folder, `~/.cache/astrometrics/backup`.
2. Optional: download the catalog that gives nebulae their true shape (12 MB). Without it the move still works, and nebulae are drawn as circles.

   ```bash
   .venv/bin/python -m astrometricslib.scripts.set_up_offline_catalogs --only stellarium
   ```

3. Check what the move would change. Without `--apply` it lists what it would fill in and delete, and changes nothing.

   ```bash
   .venv/bin/python -m astrometricslib.scripts.migrate_library
   ```

4. Make the move. The last line names the folder of the backup.

   ```bash
   .venv/bin/python -m astrometricslib.scripts.migrate_library --apply
   ```

5. Start the app.

The move keeps your targets, frames, stacks, light curves and spectra. It deletes the quality measurements the app no longer makes, and old moving-object results that do not say which stack they came from. The backup keeps both. A stacked image whose job or frames are no longer known has that value left empty until you stack the target again.

To go back, stop the app and return to the older version of the app. Delete `astrometrics.db-wal` and `astrometrics.db-shm` in `~/.local/share/astrometrics`, if they are there. Then copy `astrometrics.db` from the backup folder over the one in that folder. Anything the app stored after the move is lost.

On Windows, use `.venv-win\Scripts\python` in place of `.venv/bin/python`.

## Uninstall

1. Stop the app with `./astrometrics.sh stop`.
2. Delete the repository folder.
3. Optional: delete `~/.config/astrometrics` (settings), `~/.local/share/astrometrics` (databases and saved scripts), `~/.local/state/astrometrics` (logs) and `~/.cache/astrometrics` (disposable files).

The frames stay in the library folder set as Library Path.

## Troubleshooting

**`Required uv version ... does not match`.** The installed uv is older than the version the project requires. Run `uv self update`, then `setup_venv.sh` again.

**`uv sync failed`.** `uv.lock` no longer matches `pyproject.toml`, usually after a dependency was changed by hand. Run `uv lock`, commit the new `uv.lock`, and run `setup_venv.sh` again.

**`Virtual environment ... appears broken`.** Run `./build/linux/setup_venv.sh --force`, which rebuilds `.venv`.

**`pyindi-client install failed`.** Run `install_ubuntu_deps.sh`, then `setup_venv.sh` again. Without the package, the mount shows as disconnected. On Windows, install the Visual Studio Build Tools with the "Desktop development with C++" workload, then run `setup_windows.ps1` again. The Windows installer already contains the package.

**`CuPy install failed and no CUDA toolkit (nvcc) was found to build it`.** The computer has an NVIDIA card, but no ready-made graphics card support exists for Python 3.15 and the CUDA toolkit to build it is missing. Photometry uses the processor and gives the same results, only more slowly. To use the card, install NVIDIA's CUDA toolkit, set `CUDA_PATH` if it is not in `/usr/local/cuda`, and run `setup_venv.sh` again. If the build starts but fails, the warning reads `CuPy build from source failed`.

**`compiling _extractor_c.c failed`.** The spectrum extraction needs this compiled module. Install `build-essential`, which `install_ubuntu_deps.sh` adds, and run `setup_venv.sh` again. On Windows, install the Visual Studio Build Tools with the "Desktop development with C++" workload.

**`Backend process died during startup`, or the splash screen does not close.** Read the backend log in `~/.local/state/astrometrics/logs/run/`.

**A port is in use.** Run `./astrometrics.sh stop` to free the ports.

**Plate solving fails.** Siril 1.4 or newer and its star catalog are required. Run `./build/linux/setup_siril_catalog.sh --check` to see whether the catalog is present. An image with no position in its header also needs the astrometry.net API Key in Settings.

## Summary

- The app needs Git, uv with Python, Node.js, Siril and, for hardware control, INDI.
- The setup scripts install the packages, create the Python environment and download the Siril star catalog and the offline star catalogs.
- Four settings need a check before use: Library Path, astrometry.net API Key, Siril Executable and Stack Weight.
- The status command and the status dot in the status header confirm that the app runs.
- A new telescope computer needs a login once, and in Ekos its equipment profile, optical trains and filter names; Astrometrics sets up the rest.
- Updating repeats the setup script after `git pull`, and uninstalling removes the repository folder.
- On Windows, the installer puts the app in place without Python or Node.js; stacking also needs Siril, which the app finds.

## Sections

- [First session](Getting_Started.md)
- [Using the libraries](api/using_the_libraries.md)
- [Third-party notices](https://github.com/m1chae2/astrometrics/blob/main/THIRD_PARTY_NOTICES.md), the licenses of this software
