# Contributing to Astrometrics

Thank you for helping. This page covers how to set up, check and submit a change. By taking part you agree to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Set up

Astrometrics needs Python 3.15 or newer. The setup script installs it with [uv](https://docs.astral.sh/uv/). The [installation guide](../documentation/Installation.md) lists the system packages. Then create the environment:

```bash
./build/linux/setup_venv.sh
```

The script creates `.venv`, installs the package with the versions pinned in `uv.lock` and copies the configuration template. After changing a dependency in `pyproject.toml`, run `uv lock` and commit `uv.lock` with the change; the setup script and CI refuse a lock file that no longer matches. Install the pre-commit hooks once per clone:

```bash
.venv/bin/pre-commit install
.venv/bin/pre-commit install --hook-type commit-msg
```

## Test and lint

Use the `.venv` interpreter for everything.

```bash
.venv/bin/ruff check
.venv/bin/ruff format
.venv/bin/pytest <affected test folder>
```

Every file starts with a description block, and every class, function, method and test has a docstring. For changes under `ui/`, also run `npm run type-check` and `npm test`. For the phone app, see [Build it yourself](../android/README.md#build-it-yourself).

Add the label `Extra CI` to a pull request to also run the slow checks: the live mount tests, the simulated evening, the Windows Python tests, and the check that stacks and solves the sample frames with the real Siril (`integration-pictures.yml`; on your computer, `./build/linux/run_picture_check.sh`). The first three also run once a week on `main`.

### Tests on Windows

Ubuntu is the main system, and every test runs there. The Python tests also run on Windows, in the `windows CI` workflow (`.github/workflows/windows.yml`) and on a Windows checkout set up with `build\windows\setup_windows.ps1`, which makes `.venv-win`:

```powershell
.venv-win\Scripts\python -m pytest -n auto -o addopts="" -m "not trio"
```

On a pull request and a push to main, the workflow runs only the tests marked `windows_sensitive`, which takes about 5 minutes. A pattern names code that does the Windows-relevant work itself (for example `Popen`, `os.replace`, `platformdirs`), not code that only uses a scratch folder or mocks `subprocess`. A weekly run (Monday, early morning UTC) and a manual start run the whole suite, which takes 25 to 40 minutes. A Windows problem outside the marked tests can stay unseen until the weekly run, so check that run. To start the whole suite on your branch, use `gh workflow run windows.yml --ref <branch>`. You do not add the marker by hand. The root `conftest.py` adds it to every test in a file whose text mentions something that works differently on Windows: the per-system modules, `sys.platform`, path separators, links, starting or stopping processes (`Popen`, signals), file replacement and locks, settings folders or line endings (`WINDOWS_SENSITIVE_PATTERNS`). A short list, `WINDOWS_SENSITIVE_EXTRA_TEST_PATHS`, adds files the patterns miss. To see which tests are marked, use `.venv/bin/pytest -m windows_sensitive --collect-only -q`. `backend/tests/test_windows_ci_selection.py` checks the workflow and the selection.

Windows leaves out the tests of parts that exist only on Linux. The root `conftest.py` holds the list, `LINUX_ONLY_TEST_PATHS`, with the reason for each folder or file: the simulator and the TPM harness, which Windows does not have, and Siril's Linux pipes and process cleanup, whose Windows versions have their own tests. The live tests of the mount run on Windows too, when `ASTROMETRICS_TEST_WSL` names a WSL system with INDI's simulators. A run on Windows names each left-out path at the top of its output.

A single test of Linux-only behavior carries the `linux_only` marker with its reason, and Windows skips it:

```python
@pytest.mark.linux_only("the test uses Linux mount points such as /mnt/nas")
def test_a_mounted_drive_passes(...):
```

Linux runs every test, marked or not. Before you mark a test, check whether it can run on both systems. Most tests that fail on Windows assume something about Linux:

- **A path written with `/`.** Compare with `Path(...).as_posix()`, or build the expected path with `os.path.join`.
- **A symbolic link.** Windows makes these only in Developer Mode. Stage a file with `file_staging.stage_file` (`astrometricslib/_internal/drivers/file_staging.py`), as the app does: a symbolic link on Linux, a hard link on Windows.
- **A fake program written as a script.** Windows does not run a script by its `#!` line. Put a `.cmd` file in front of it that starts the script with `sys.executable`.
- **`os.kill(pid, 0)` to see whether a process runs.** On Windows this ends the process. Use `psutil.pid_exists` there.
- **A Windows path in TOML.** Put it in single quotes (`path = 'C:\...'`). In double quotes, `\U` is read as an escape.

The library keeps the two systems alike. It uses libraries that already handle both (`platformdirs` for folders, `filelock` for locks, `psutil` for processes), and it tries an action and falls back rather than checking the system. The few rules that really differ have one module per system, chosen once at import: `astrometricslib/foundation/system.py` (with `_system_posix.py` and `_system_windows.py`) and the Siril pipes in `siril/core/pipes.py`. Code outside those modules does not check `sys.platform`. Test each module on its own system: skip a Windows-only test off Windows instead of patching `sys.platform`.

Frontend unit tests never reach a backend: `ui/setupTests.ts` mocks `fetch` and refuses `fetch`, `XMLHttpRequest` and `WebSocket` calls to the default backend port (5000). A few files need a real backend and carry the marker `@requires-test-backend`. They are skipped unless you set `ASTROMETRICS_LIVE_BACKEND_TESTS=1`. With it set, `ui/globalSetup.ts` starts a throwaway backend of its own (its own library, a random port, the INDI simulator), and the marked tests use only that one. Never point these tests at a backend that is connected to real hardware or the real library, and keep device commands, policy changes, library writes and ingestion starts out of them.

## UI controls

Build every screen from the components in `ui/common/components/` (`Button`, `TextInput`, `Checkbox`, `PopoverSelect`, `Tabs` and the others there), and never restyle them for one screen. If a control needs a new look or size, add a prop or variant to the component. ESLint rejects a raw `<button>`, `<input>`, `<select>` or `<textarea>`, a hand-built `btn` class and an inline color. Stylelint rejects a stylesheet that targets a shared control's classes (such as `.btn` or `.panel .btn`) outside the control's own stylesheet. New colors, sizes and radii are tokens in `ui/common/styles/theme.css`.

## Performance measures (TPMs)

`build/tpm/run_tpm.sh` measures how fast the app is and how many resources it uses (display switch times, blocking time, memory, CPU and backend calls) and compares the result with `build/tpm/tpm_baseline.json`. It runs only against a throwaway library and a throwaway backend on a random port, never your real backend or hardware. Run it before and after a change that could make the app slower or heavier. A **breached** TPM needs a fix or a stated reason in the pull request. Update the baseline only on purpose, with `--update-baseline`. [`build/tpm/README.md`](../build/tpm/README.md) explains a run, and `build/tpm/tpm_catalog.json` explains each measure.

## Moving a script function into the library

A script in VS Code (in the git-ignored `scripts/` folder) is the place to try an analysis idea, by hand or with a script the AI companion writes. A function that proves useful then moves into `astrometricslib`, so the app, scripts and the AI tools share one copy. Two rules make the move a lookup rather than a rewrite.

- *Every public method names its owner.* Each method of the public API is a thin wrapper of one internal function, its *owner*, and its docstring names it on an `Owner:` line. `help(astrometrics.targets.frames.query)` in the Interactive Window shows it. Library code may not call the public objects, so it calls the owners.
- *A script keeps its analysis in a function with explicit inputs.* The app client (`AstrometricsApp`) and printing appear only in a few driver lines at the end, so the function does not change when its inputs come from elsewhere.

A script that follows the convention:

```python
def count_night_stars(target, night):
    """Count the stars in each frame of one observing night."""
    frames = astrometrics.targets.frames.query(target, night=night)
    return [astrometrics.visualization.find_stars(frame.path).star_count for frame in frames]


print(count_night_stars(astrometrics.targets.get("M 31"), "2026-11-20"))
```

The same function in the library. Each public call is replaced with the owner its docstring names. The owner of `targets.frames.query` also takes the configuration, which the public object held, so it becomes an input:

```python
from astrometricslib.pipelines.stacking.building_blocks import find_image_stars
from astrometricslib.pipelines.stacking.frame_queries import query_frames


def count_night_stars(target, night, config):
    """Count the stars in each frame of one observing night."""
    frames = query_frames(target, config, night=night)
    return [find_image_stars(frame.path).star_count for frame in frames]
```

The driver lines stay in the script. The steps:

1. Write the prototype with public calls only, following the convention above. Do not copy library code into the script.
2. Move the function into `astrometricslib/pipelines/shared/` when several pipelines need it, or else into the package of the stage it serves, such as `pipelines/stacking/post_processing/`. Replace each public call with the owner named on its `Owner:` line.
3. Make each number you chose a `TunedParameter`. List a plain constant in the parameter inventory.
4. Write the tests and the docstrings: a description at the top of each file and a docstring on every function and test. Update the README of the package the function joins.
5. If a public method is wanted, add a thin wrapper on the sub-API whose work it matches, in `astrometricslib/api/`, whose docstring names the new function as its owner. It returns a typed result model with plain Python numbers. `astrometricslib/test/test_public_surface.py` checks its name, arguments and owner; describe it in `astrometricslib/api/README.md`. The [design guide](../astrometricslib/api/DESIGN_GUIDE.md) says how a name is chosen and approved.
6. Decide what the AI tools do with a new public method in `mcp_servers/inventory/tool_dispositions.py`. A public method with no decision fails a test. Then run `.venv/bin/python -m mcp_servers.inventory --write-runtime-manifests` and `.venv/bin/python build/mcp/generate_client_configs.py`.

## Documentation

The site has seven navigation groups: Introduction, Astronomy basics, Pipelines, Observatory, Desktop user guide, Tutorials and Python libraries. The reader is a person with a passing interest in astronomy, not an astronomer or a developer. Pages teach how to use the desktop app, how to use the Python libraries, and what each pipeline does and how it generally works. They do not describe the code: no module paths, internal names, configuration keys or tuning values. Pages have no word limit; keep to the scope line (see `CONVENTIONS.md`). The code and its docstrings are the reference.

- **Tuned values.** Each `TunedParameter` records its `status` and `measured_on`. Changing a value or its method means updating those fields.
- **Checks.** Run the documentation tests:

  ```bash
  .venv/bin/pytest astrometricslib/test/test_documentation_style.py astrometricslib/test/test_documentation_site.py -q
  ```

  Then lint the prose and Markdown with `build/documentation/lint_docs.sh` (Vale and markdownlint; Vale comes with the dev group, which `setup_venv.sh` installs, and markdownlint runs through `npx`). Use `--fix` to let markdownlint repair list and spacing issues. Finally build the site with warnings as errors: `bash build/linux/build_docs.sh`. The pre-commit hooks `documentation-rules` and `documentation-lint` run the tests and the linters on each commit.

## Commit messages

The first line starts with one of `doc:`, `refactor:`, `new:`, `fix:` or `maintenance:`, then a space and a short description, for example `fix: reject frames with no pointing data`. The `commit-msg` hook (`build/hooks/check_commit_message.sh`) rejects other messages. Git's own merge messages pass.

## Issues and pull requests

Open an issue before starting tracked work. Plans and design decisions live in the issue, not as files in the repository. Give it a subsystem, component and type label, and a display label (for example `Planetarium` or `Status Header`) for each part of the screen it changes. Before a pull request that closes an issue can merge, the issue must contain an `## Analysis and Plan` section: what you found investigating the problem and what the change will do. The `Issue Progress Required` workflow (`.github/workflows/issue-progress-required.yml`) checks for it. Close the issue from the pull request description with a keyword such as `Closes #123`. Fill in the checklist in the pull request template.
