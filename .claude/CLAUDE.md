# Astrometrics: rules for Claude Code

Rules for one part of the code are in `.claude/rules/` and load when you open a file there.

## Ask the user first

Propose it exactly, then wait for a clear yes. An agent you start needs the same rule in its task.

- **Any change on a screen** (desktop or phone): a control, text, badge, section, menu entry, or something moved. Say which control, where, its words, and what it replaces. Build only what was asked for: no extra hints, no second button for something that exists.
- **Any new, changed or removed public name of the libraries.** List each with its signature. This covers calls, options and fields that a script can read.
- **Commits, pushes, issues, pull requests and comments,** unless the user has just told you to, or has handed you the pull request.
- **Restarting the app, and anything that reaches the telescope** or the telescope computer.
- **Deleting or moving files in the library.** Captured frames are never deleted by a program.

## Never

- Force-push, amend, rebase, reset or rewrite history in any other way. Never merge a pull request.
- Write private details into the repository, which is public: the observing site, host names, e-mail addresses, tokens.
- Write to the real library, database or `astrometrics.config` from a test or a scratch script.

## Commands

- Python: `.venv/bin/python` (Windows: `.venv\Scripts\python`).
- After a Python change: `.venv/bin/ruff check`, `.venv/bin/ruff format`, and `.venv/bin/pytest <the affected test files>`.
- After a change under `ui/` or `electron/`: `npm run type-check` and `npm test`.
- After a change under `android/`: `./gradlew :indi:test :desktop:test :app:testDebugUnitTest :app:lintDebug`.
- After a change of `backend/public_interface.py`: `build/codegen/generate-types.sh`.
- Layers: `.venv/bin/lint-imports`. Documentation: `build/documentation/lint_docs.sh`.
- App: `build/linux/run_astrometrics.sh [start|stop|restart|status]`. Backend alone: `build/linux/run_backend.sh`. Use the scripts in `build/linux/` instead of your own commands.
- Checks and runs on real data: `build/agent_tools/` (`check.sh`, `realrun.sh`, `dbq.sh`). They work on a copy of the library. The full suites run on GitHub.

## Who may use whom

import-linter and ESLint check these.

- `astrometricslib` processes, catalogs and measures. `wayfindinglib` plans nights and runs the telescope, and builds on `astrometricslib`, never the other way round. Neither imports `backend` or `mcp_servers`.
- `backend`, `ui`, `electron` and `android` are one user interface over the two libraries. They use the libraries' public names only. The backend decides words, codes and colors; the screens show them.
- Use what a library or a standard package (Astropy, photutils, specutils, Siril) already offers. Never keep a second copy.

## Writing code

- Every file starts with a description block. Every class, function, method and test has a docstring.
- When you edit a function that carries `# ruff: ignore[...]` or `# noqa`, satisfy the rule and remove the comment.
- Open FITS files with `memmap=False` or `AstrometricsImage`. Cast NumPy and Astropy values with `.item()` or `.tolist()` before they go into an answer.
- Mark deprecated code with `# TODO: DEPRECATED - <what replaces it>`.
- A tuned value is a `TunedParameter`. Changing it or its method updates `status` and `measured_on`.
- Reading level: high school for `documentation/`, every README, and the comments of `ui/`, `backend/`, `electron/` and `android/`. First-year college science for the comments of everything else. US spelling.

## Answering questions

For how, why or where the software does something, follow the `answer-from-docs` skill: the documentation first (`llms.txt` is the topic map), then the code. When they disagree, the code is right. Say so and offer to fix the document.

If your MCP tools cannot do something, do not build a workaround. Say so, and report it with the `astrometrics-gaps` server.

## Commits, issues and pull requests

A hook or a bot rejects wrong ones. The full text is in `.github/CONTRIBUTING.md`.

- **Commit:** `doc:`, `refactor:`, `new:`, `fix:` or `maintenance:`, a short description, and the issue number, as in `fix: reject frames with no pointing data (#150)`. Stage files by name: others may be editing at the same time.
- **Issue title:** `type(scope): summary` with the same five words. Use the form in `.github/ISSUE_TEMPLATE/issue.yml` and set a subsystem, a component and a type label, and a display label for each screen it changes.
- **Ticket text:** short. One line per problem, then short checks that can be tested. Plans live in issues, never as files in the repository.
- **Before a pull request that closes an issue can merge,** the issue needs an `## Analysis and Plan` section, with a before and after diagram if boxes move. Close it with `Closes #123`.
- **Branch:** `<issue number>-<short-slug>`. One pull request at a time.
