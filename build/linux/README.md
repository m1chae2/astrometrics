# Linux scripts

This folder holds the scripts that install, run, build and check Astrometrics on Linux. Run each one from the top folder of the repository. Most scripts explain their options at the top of the file. The [installation guide](../../documentation/Installation.md) gives the steps for a first install.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Running the app

```bash
build/linux/run_astrometrics.sh [start|stop|restart|status]   # the whole app
build/linux/run_backend.sh [start|stop|restart|status|dump]   # the backend only
```

- The backend reads the Observatory source setting when it starts, and runs on the real telescope or in the [simulated observatory](../../simulator/README.md).
- `start` leaves a healthy backend running, because other programs may be using it. Use `restart` after a code change.
- `dump` prints what each part of a backend that stopped answering is waiting for.
- The backend has a memory limit, so that a large stack cannot bring down the desktop. If the limit was reached, `status` says so. Set `ASTROMETRICS_BACKEND_MEMORY_MAX` to a size such as `24G`, or to `off`, to change it.
- On a laptop with two graphics cards, set `ASTROMETRICS_GPU` to `intel`, `nvidia` or `auto`. A change takes effect at the next start.

## Installing

Run these as your own user, except the two that need `sudo`.

| Command | Purpose |
| --- | --- |
| `sudo build/linux/install_ubuntu_deps.sh` | Installs the system packages, Siril and INDI |
| `sudo build/linux/setup_wsl.sh` | Installs Node.js and build tools in Ubuntu on Windows, to develop there |
| `setup_wsl_simulator.sh` | Installs the simulator in Ubuntu on Windows. `build/windows/setup_simulator.ps1` runs it |
| `setup_venv.sh [--force]` | Makes the Python environment; `--force` starts again |
| `setup_siril_catalog.sh [--check]` | Downloads the star catalog for plate solving |
| `setup_offline_catalogs.sh [--check]` | Downloads the lists of star names, star types, variable stars, galaxies and nebulae |
| `setup_offline_catalogs.sh --gaia [--check]` | Downloads the Gaia star catalog. It takes hours and can be stopped and started again |
| `setup_siril_gpu.sh [--check\|--dry-run]` | Lets Siril's tools use an NVIDIA card. It asks you to accept NVIDIA's licenses first |
| `install_desktop_icon.sh` | Adds the app to the application menu |
| `install_backup_timer.sh` | Backs up the databases on this computer and uploads the image library to Google Drive |

With `--check`, a script reports what is missing and changes nothing.

## Building and checking

| Command | Purpose |
| --- | --- |
| `build_astrometrics.sh [--arch arm64] [--skip-backend]` | Builds the `.deb` package |
| `verify_deb.sh`, `test_install.sh` | Check the package, and install it |
| `run_tests.sh [suite]` | Runs the Python tests |
| `test_gui.sh <program>` | Checks that the app window opens |
| `verify_indi_client.sh` | Checks that the telescope connection is installed |
| `build_docs.sh [--clean]`, `serve_docs.sh` | Build and show the documentation site |
| `build_pdfs.sh [folder]` | Builds the documentation as PDF files |
| `execute_notebooks.sh [notebook]` | Runs the tutorial notebooks on a temporary library and saves their output |

## Other tools

| Command | Purpose |
| --- | --- |
| `clean_caches.sh [--dry-run]` | Deletes temporary files; `--dry-run` only lists them |
| `rclone_pending_uploads.sh` | Says whether files still wait to upload |
| `record_performance.py` | Records the load of the computer during a long run |
| `run_ai_companion.sh [--check]` | Starts the AI companion, which can only use the app's own tools |
| `start_indiserver_simulators.sh` | Starts simulated devices for a quick test |

## Other files

| File | Purpose |
| --- | --- |
| `backend_memory_limit.sh`, `watch_library_uploads.sh` | Used by the scripts above |
| `siril_gpu/`, `systemd/` | The graphics card setup, and the background services |
| `astrometrics-mime.xml`, `astrometrics-fits.thumbnailer`, `generate_fits_thumbnail.py` | Open FITS files with the app and show small pictures of them |

## Related pages

- [Performance measurements](../tpm/README.md)
- [Third-party notices](../../THIRD_PARTY_NOTICES.md)
