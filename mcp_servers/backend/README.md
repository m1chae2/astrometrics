# Backend MCP server

This folder holds the `astrometrics-backend` server. It connects an AI assistant to the running app. Only the running app is connected to the equipment, and only the app can start its own jobs, so tools that need either one are here.

Start the backend first with `build/linux/run_backend.sh start`. When it is not running, a call fails with a message that says so. The server does not do the work itself, because the job would then not belong to the app. To reach a backend at another address, set `ASTROMETRICS_API_BASE`.

## What the tools do

- **Status.** One tool reports the health of the app, the telescope, guiding, the devices and the running jobs. Others read the equipment and the night in progress in more detail.
- **View.** One tool opens a view of the app on a chosen target or star, or saves a picture of the window.
- **Documentation.** One tool reads a documentation topic.
- **Jobs.** These tools stack a target, run astrometry, photometry or spectroscopy, make a preview again, copy frames or logs from the telescope computer, and cancel a job. Each starts the same job as the app's own button, with the same progress and log.
- **Scripts.** One tool writes a new Python script into the `scripts/` folder. It never replaces a file and cannot run the script. The user opens the script, reads it and decides whether to run it.

The server does not offer the tool that can call every backend method, because that would bypass the review of each tool.

## Files

| File | What it does |
| --- | --- |
| `definition.py` | The tools for status, view, documentation and scripts |
| `app_jobs.py` | The tools that start or cancel a job in the app |
| `live_status.py` | The tools that read the equipment and the current night |
| `mcp_http.py` | Sends a request to the backend |
| `__main__.py` | Starts the server |
| `tool_manifest.json` | The reviewed list of tools, written by a script. Do not edit it by hand |
| `test/` | The tests |

## Links

- [Working with the running app](../../documentation/api/using_the_libraries.md#working-with-the-running-app)
- [MCP servers](../README.md), which explain the rules for offering a tool
- [Moving a script function into the library](../../.github/CONTRIBUTING.md#moving-a-script-function-into-the-library)
- [Backend services](../../backend/services/README.md)
