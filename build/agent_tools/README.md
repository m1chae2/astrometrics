# Agent tools

Small scripts that AI coding agents (and people) use while they work on a checkout of this
repository. They give every agent the same few commands, so the commands can be allowed once, and
they keep two promises: heavy work never runs more than a set number of jobs at once, and
real-data scripts reach only copies of the library.

They were written during issue #94. The full test suites are left to continuous integration.

## Scripts

| Script | What it does |
| --- | --- |
| `check.sh <checkout> tests <targets...>` | Targeted `pytest -n 3` in a heavy-work slot |
| `check.sh <checkout> lint` | `ruff check` and `ruff format --check` of the changed Python files, then `lint-imports` |
| `check.sh <checkout> format` | `ruff format` and safe `ruff --fix` on the changed Python files |
| `check.sh <checkout> doctests` | The documentation tests only; quick, no slot |
| `check.sh <checkout> docs` | The documentation tests, then `build/documentation/lint_docs.sh` |
| `check.sh <checkout> golden` | The M 13 golden suite |
| `realrun.sh <checkout> <script.py> [args]` | Runs a real-data script against the copy config only |
| `set_aside_off.awk` | Used by `realrun.sh`: forces the stacking set-aside step off in the config a real-data run reads |
| `repoint_copy_paths.py <copy_config>` | Rewrites stored real paths inside a copy database so they point into the copy |
| `dbq.sh "<select ...>"` | Read-only SQL on the copy database |
| `validate_plate_solution_check.py` | Runs the plate-solution check on real frames with shifted solutions (run a copy of it through `realrun.sh`) |
| `benchmark_star_query.py [--stars N] [--points P]` | Builds a made-up star library in a temporary folder and times `stars.query()` (summaries), a count, a sky circle and `stars.get` of one star |
| `plate_solver_study/` | Compares solve-field (no longer in the app) with Siril's own plate solver on copies of library frames and judges each solution against Gaia DR3; writes only into a study folder given with `--study` (see its README) |
| `centering_exposure_study/` | Measures how few stars Siril's plate solver needs on weakened copies of library frames, and checks the centering exposure calculator against real frames and Siril; writes only into a study folder given with `--study` (see its README) |

`<checkout>` is the folder name of a checkout that sits beside this one, such as `astrometrics` or
a worktree named `astrometrics-<something>`. The full test suites are left to continuous
integration on the pull request.

## Heavy-work slots

`check.sh tests`, `docs`, `golden` and `realrun.sh` each wait for one of the shared slots, so at
most `ASTROMETRICS_AGENT_SLOTS` (default 2) such jobs run on the machine at a time. The lock files
live in `ASTROMETRICS_AGENT_LOCK_DIR` (default `/tmp/astrometrics-agent-locks`). A waiting job
prints a line and starts as soon as a slot frees.

## Copies for real-data checks

`realrun.sh` and `dbq.sh` need two environment variables:

- `ASTROMETRICS_SCRATCH`: a folder that holds the copies and the scripts.
- `ASTROMETRICS_COPY_CONFIG`: a copy of the config file inside that folder, whose `path` (the
  library) and `stacks_path` both point inside it.

`realrun.sh` refuses to run when the copy config's library or stacks folder points anywhere else,
so a mistaken config cannot write to the real library. Light frames may still be read from their
real location; scripts must not write there.

### The set-aside step is always off

A copy library still lists the real frame files, and the stacking set-aside step moves cloudy or trailed frames into an `_excluded` folder beside them, which would move real frames. So `realrun.sh` never lets a script read the copy config itself. It writes `<copy config>.realrun.toml` next to it, using `set_aside_off.awk`, with `set_aside_bad_frames_enabled = "false"` in `[Processing.Siril]` whatever the copy config says, and sets `ASTROMETRICS_CONFIG_PATH` to that file. It refuses to run if the key is not off in it. Do not point a script at the copy config directly. The test is in `backend/tests/test_copy_path_guard.py`.

### Runs that use Siril

A run on a copy that starts Siril (stacking, astrometry, or any script that calls the Siril driver) can
change the real Siril settings. Siril keeps its private settings under `XDG_DATA_HOME`, and a run
saves them back when it ends. Set `XDG_DATA_HOME` to a folder inside `ASTROMETRICS_SCRATCH` for every
such run, so the copy's settings never reach the real settings file. Compare a checksum of the real
settings file before and after the first run to confirm that nothing leaked.

The Flatpak build of Siril cannot see `/tmp`. Keep any copy that Siril reads, such as copied frames or
a copied stack, out of `/tmp` (for example under your home folder). A run that starts Siril on a copy in
`/tmp` fails to find its files.

### Stored paths in the copy database

The code is in `simulator/path_guard.py`, which the simulator's library copy uses too. `copy_path_guard.py` is a thin wrapper around it, so `realrun.sh`, `repoint_copy_paths.py` and the TPM real snapshot work as before.

A copied database still holds the absolute paths of the real library (stack images, `inputs.json`,
subset folders) inside each target record. A script run on such a copy would write into the real
stacks folder. Before it runs a script, `realrun.sh` calls `copy_path_guard.py`, which opens the
copy's `astrometrics.db` (target records, in the library `path`) and `wayfinding.db` (every table, in `[Wayfinding Library] path`, or the `wayfinding` folder of the data folder when that is unset) read-only and tests
every stored string that is an absolute path. It refuses to run, and lists the targets, when a
path lies outside `ASTROMETRICS_SCRATCH`. The one exception is the copy config's `frames_path`,
which may stay at its real read-only place.

To fix a fresh copy, run `ASTROMETRICS_SCRATCH=... build/agent_tools/repoint_copy_paths.py
<copy_config>`. It rewrites paths that contain a `/lights/` folder to the copy's stacks folder, and
paths under the real data folder to the copy library folder. It edits only databases inside
`ASTROMETRICS_SCRATCH` and refuses otherwise. With `--mirror-outside`, it instead moves every stored path still outside the copy (for example an old stacks folder) to `ASTROMETRICS_SCRATCH/outside/<original path>`; `build/tpm/real_snapshot.py prepare` does this for its database copies. Tests are in `backend/tests/test_copy_path_guard.py`.

## Checking the plate-solution check on real frames

`validate_plate_solution_check.py` measures how the plate-solution check (`plate_solution_problem`) behaves on real data. The check calls a solution wrong when too few stars have their nearest catalog entry inside the match radius R, compared with the share that chance neighbors give at the field's catalog density.

1. The script picks plate-solved light frames from the copy library: by default 2 per target and camera, 12 in all (`--target`, `--frames-per-setup`, `--max-frames`).
2. For each frame it moves the solution's reference sky position (`CRVAL1`, `CRVAL2`) diagonally by 0, 0.5, 1, 2 and 5 match radii (`--shifts`), on an in-memory copy of the frame's sky map.
3. It names the stars with `identify_session_stars` (`trust_image_wcs=True`, `write_back=False`) inside the frame's parameter context, so R follows the frame's plate scale. A stand-in plate solver never solves, so a failed check keeps the shifted solution's own numbers.
4. It prints one tab-separated row per frame and shift: camera, plate scale (arcseconds per pixel), catalog density (Gaia stars per square degree over the image, or `unknown`), n (stars with a catalog entry within the search circle W), the share of those within R, the chance share s0, the limit, and the verdict.

An unshifted solution should pass, and a shift of 2 match radii or more should fail. The script reads frames and writes no file except the copy's Gaia and SIMBAD caches, which any naming run fills. `realrun.sh` runs only scripts inside `ASTROMETRICS_SCRATCH`, so copy the script there first:

```bash
cp build/agent_tools/validate_plate_solution_check.py "$ASTROMETRICS_SCRATCH"/
build/agent_tools/realrun.sh astrometrics "$ASTROMETRICS_SCRATCH"/validate_plate_solution_check.py --target "M 67"
```

The script refuses to run when `ASTROMETRICS_CONFIG_PATH` does not point at a config inside `ASTROMETRICS_SCRATCH`. The check and its limits are in `astrometricslib/pipelines/shared/session_identification.py`.
