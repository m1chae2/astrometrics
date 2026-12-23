# Astrometrics Agent Guidelines

Guidelines and rules for AI agents operating on the `astrometrics` repository.

## 1. Developer Workflow & Quality Assurance
- **Linting**: ALWAYS run `ruff check` (and `ruff format` if needed) after modifying Python code.
- **Testing**: ALWAYS run `pytest` to verify modifications.
- **Documentation**: Follow the conventions in [`documentation-style`](skills/documentation-style/SKILL.md) when editing files under `documentation/`. Everywhere else, follow [`code-documentation-style`](skills/code-documentation-style/SKILL.md) for README.md and similar prose docs.
- **Reading level**: high school level for the documentation site (`documentation/`), every README, and the comments and docstrings of the UI tier (`ui/`, `backend/`, `electron/`); first-year college engineering/science level for the comments and docstrings of everything else (`astrometricslib/`, `wayfindinglib/`, and other non-UI-tier code). READMEs use the same style and level of detail as the documentation site, usually 150 to 400 words. Plain vocabulary, short sentences, spell out unfamiliar terms on first use. Per-language structural conventions (numpydoc sections, JSDoc tags, naming) are unaffected — this is about vocabulary/complexity, not format.
- **UI controls**: Use the components in `ui/common/components/` (`Button`, `Badge`, `TextInput`, `NumberInput`, `Checkbox`, `Slider`, `FileInput`, `Tabs`, `PopoverSelect` and the others there) and never restyle them per screen; add a prop or variant instead. Raw `<button>`, `<input>`, `<select>` or `<textarea>`, hand-built `btn` classes and inline colors fail ESLint, and styling a shared control's classes outside its own stylesheet fails Stylelint. New colors, sizes and radii are tokens in `ui/common/styles/theme.css`.
- **Errors and notifications**: A telescope, PHD2 or observatory computer that is offline or not reachable is a status, not an error. Show it in a status chip. Do not show an error message, send a desktop notification or log it as `ERROR`. Show an error message only when an action the user asked for fails, or when something that was working breaks during a night (guiding lost, a download failing). Send a desktop notification only for something the user must act on, and never at startup. The app must produce no browser console errors and no failed requests; the TPM harness (`build/tpm/`) fails a run on any of these.
- **Environment**: ALWAYS use `.venv/bin/python` (Linux) or `.venv\Scripts\python` (Windows).
- **`# ruff: ignore[...]` / `# noqa` suppressions are debt markers, not permanent exemptions.** They were bulk-added (mainly `ANN001`/`ANN201`/`ANN202`/`ANN204`) to grandfather in the pre-existing codebase when those rules were enabled, not to bless the pattern going forward. If you edit a function or class that carries one of these suppressions, remove the suppression and satisfy the rule (e.g. add the missing type annotation) as part of that edit — don't leave a function you just touched still exempted. Do not add new blanket suppressions for code you write; only pre-existing violations you didn't touch should keep theirs.
- **Deprecation Markers**: Any deprecated code, parameter, fallback, or legacy compatibility shim MUST be marked with `# TODO: DEPRECATED - <description of deprecation and what to migrate to>` so that a single repository-wide search (`grep -rn "TODO: DEPRECATED"`) identifies all deprecated code and technical debt.

## 2. Architecture & Layering Rules
Maintain clean unidirectional dependency boundaries across layers:

### `astrometrics/` (Domain Library Layer)
- Pure math, algorithms, coordinate parsing, data transforms, and FITS processing.
- MAY import: stdlib, `astropy`, `numpy`, `scipy`, `Pillow`.
- ❌ NEVER import from `backend.services`, `backend.container`, `backend.routers`, or `backend.backend_schemas`.

### `backend/services/` (Application Service Layer)
- Stateful resource management, persistence, pipeline orchestration, job tracking.
- Receives dependencies via constructor injection.
- ❌ NEVER import from `backend.container` or `backend.routers`.

### `backend/routers/` (Delivery Layer)
- HTTP/WebSocket endpoints and serialization.
- Thin delivery layer delegating business logic to services.
- ❌ NEVER contain business logic or import directly from `astrometrics/`.

### `mcp_servers/` (MCP Server Layer)
- Hosts every Python MCP server (`astrometrics_core`, `wayfinding_core`, `backend`, `gaps`), the shared registry and server loop (`common`), and the tool inventory that writes the manifests limiting what an AI client may use (`inventory`; see section 5).
- `mcp_servers.backend` reaches the running backend only through `/api/rpc`. It imports nothing from `backend` except the guard functions `destructive_rpc_reason` and `check_agent_code`. `backend` never imports `mcp_servers`.
- ❌ NEVER recreate synthetic or duplicate domain library reflection wrappers (`backend_targets_*`). Domain math belongs in `astrometricslib-core` and `wayfindinglib-core`.

## 3. Data & Resource Safety
- **FITS Access**: ALWAYS use `memmap=False` (or `AstrometricsImage`) to prevent file handle / memory leaks.
- **Scientific Type Serialization**: Cast `numpy` / `astropy` types (`int64`, `float64`, `ndarray`) using `.item()` or `.tolist()` before binding to Pydantic models or JSON responses.
- **Target Multi-Modal Frame Support**: A single `Target` entity represents the celestial object and holds all light frame types (`L`, `R`, `G`, `B`, `Ha`, `SPEC`). Frame differentiation is handled at processing/stacking via `filter_type` and one list of stacks (`target.stacks`, each with its own filter), rather than creating artificial target entities.

## 4. Script Usage (MANDATORY)
ALWAYS prefer executing pre-existing lifecycle scripts under `build/linux/` instead of ad-hoc bash commands:
- **Backend Management**: `build/linux/run_backend.sh [start|stop|restart|status]`
- **Full Application / Electron UI**: `build/linux/run_astrometrics.sh [start|stop|restart|status]`
- **Builds & Packaging**: `build/linux/build_astrometrics.sh`
- **Environment Setup**: `build/linux/setup_venv.sh`

## 5. MCP Tool Usage Guidelines (MANDATORY)
The MCP servers give an AI tools that look things up, calculate and measure. An AI never changes configuration, commands a device (mount, cameras, focuser, filter wheel, enclosure), or runs code through MCP. It has three writes: `processing_stacking_run` stacks a target's frames as the app's Stack button does, then makes the stack's picture (choose `kind` imaging or spectral, a filter, a file or time range; a choice that matches no frame is refused before a job starts; it keeps one previous stack and sets bad frames aside without deleting them; when only a preview setting changed, use `processing_enhancement_run` to remake the picture without restacking), `observatory_remote_download_frames` brings a target's new frames, and `observatory_remote_download_logs` brings the guide and Ekos logs, from the telescope computer into the library. Those tools add files and records and never delete. Use it with `dry_run` true first, then false, and follow the job with `jobs_get`. `processing_astrometry_run` plate solves a stack and names its stars as its last step (an unchanged stack is skipped unless `force` is true); read the names with `target_query` and `fields` set to `["stacks.*.field_stars"]`. These writing tools are served by the `astrometrics-backend` server and start the same job as the app's own button, so the job shows in the app's job list and the app's backend must be running. Measure the frames with `quality_frames_measure`, look at one with `visualization_render`, and check whether guiding spoiled the frames of an observation with `planner_observations_query` (read its `performance`). Plan a night with `planner_sky_get_visibility`. Read the live telescope, guiding and INDI devices with `app_status`, list or describe targets with `target_query`, read a star's analysis with `star_query` and `detail` set to `analysis`, and judge raw spectrum frames with `quality_frames_measure` (a spectrum frame gets the spectrum check). A slow tool returns a job id: follow it with `jobs_get`. Every server offers one profile, `investigator`. It offers tools that look things up, calculate or measure, plus the frame ingest tool, `processing_stacking_run`, the tools that run the project's own tests and builds, and `terminal_add_script`. A tool that is not in a server's `tool_manifest.json` is not offered.

### When your tools cannot do something
Stop. Do not look for a workaround: do not chain tools to imitate a missing one, do not use `curl`, `sqlite3` or `python -c` against the live backend or databases, and do not write a script that touches the live databases or the telescope. Call `report_capability_gap` on the `astrometrics-gaps` server (call `list_capability_gaps` first so you do not report the same gap twice). Say what you tried and what tool would help. Then tell the person you cannot do it with the current tools. The person decides what to build, and reviews the reports with `.venv/bin/python -m mcp_servers.gaps.review list`.

### Two ways to run
- **Companion**: `build/linux/run_ai_companion.sh` starts Claude as the `investigator` agent. It has only MCP tools, no shell and no file access. For Gemini, `.gemini/settings.json` lists the same tools in `includeTools`.
- **Developer**: a normal session that edits the repo. It uses `.mcp.json`. It still cannot write data or command devices through MCP. Test code against a scratch configuration (`ASTROMETRICS_CONFIG_PATH`), never the live library.

Run `.venv/bin/python build/mcp/generate_client_configs.py` after a tool manifest changes. It writes `.mcp.json`, `.claude/companion.mcp.json`, `.claude/agents/investigator.md`, `.gemini/settings.json` and `ui/mcp/src/profileRules.ts`. Do not edit those files by hand. `.venv/bin/python -m mcp_servers.inventory --write-runtime-manifests` writes the manifests from the table in `mcp_servers/inventory/tool_dispositions.py`. A new public library method needs a row in that table, or `mcp_servers/inventory/test/test_served_tools.py` fails.

### Server Selection Hierarchy
- `astrometricslib-core`: Read-only lookups and calculations on targets, stars, calibration, stacks and frames.
- `wayfindinglib-core`: Read-only observatory status, equipment state, past-night analysis, remote listings and observation planning. No device commands.
- `astrometrics-backend`: Backend health, documentation, and changing the app's view or showing a notification.
- `astrometrics-gaps`: Reporting what the tools cannot do.
- `astrometrics-ui`: UI tests, type check, build and accessibility checks.

### Common Invocations Cheat Sheet
Each server's `tool_manifest.json` is the source of truth for which tools it offers.
- **List targets**: `call_mcp_tool(ServerName="astrometricslib-core", ToolName="target_query", Arguments={})`
- **Get a target**: `call_mcp_tool(ServerName="astrometricslib-core", ToolName="target_query", Arguments={"target_id": "<id>", "detail": "full"})`
- **Check backend health**: `call_mcp_tool(ServerName="astrometrics-backend", ToolName="app_status", Arguments={})`
- **Report a gap**: `call_mcp_tool(ServerName="astrometrics-gaps", ToolName="report_capability_gap", Arguments={...})`
- **Run UI tests**: `call_mcp_tool(ServerName="astrometrics-ui", ToolName="ui_run_tests", Arguments={})`

## 6. Scripts and Analysis
- **NEVER** spawn ad-hoc scripts (`python -c "..."`, shell scripts, SQL) against the live databases, the live backend or the telescope. `backend_call_rpc` is not offered to an AI.
- When an analysis needs something the tools do not offer, file a gap report and discuss the tool with the person. Do not write a one-off script to get the number.
- Tests and scripts that you write while changing code must use a scratch library and configuration, as the test suite does.
- A script saved with `terminal_add_script` goes in the repository's `scripts/` folder and uses only the public `astrometrics` and `wayfinder` calls. Put the analysis in a function with explicit inputs (for example `def measure_night(target, night): ...`) and use `app` (`AstrometricsApp`) and printing only in a few driver lines at the end that call it, so a useful function can move into the library by replacing each public call with the owner its docstring names (`CONTRIBUTING.md`, section "Moving a script function into the library").
