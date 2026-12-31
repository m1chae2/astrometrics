# Backend services

This folder holds the services of the backend, the program behind the desktop app. A service answers the requests of the screens, runs slow work in the background and tells the app when something changed. The science and the control of the telescope are in the two libraries. A service only passes a request on and puts the answer in the form that the screens read.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Folders

| Folder or file | Purpose |
| --- | --- |
| `data/` | Targets with their stacks and frames, stars, images, links to a textbook, the constellation lines, and copies of deleted records |
| `processing/` | Adding frames, stacking, the calibration frames, quality measurements, the signal and exposure chart and the warning names of a stack, and the job list |
| `analysis/` | Runs astrometry, photometry and spectroscopy as one job |
| `observatory/` | The telescope, cameras, guiding, night plan, cloud forecast, advice and automatic downloads |
| `infrastructure/` | Settings, messages to the app, security, backups, downloads from the telescope computer, and the order of the work |
| `subject_resolver.py` | Finds the target, star or camera that an id names |
| `rpc_protocol.py` | The form of requests and answers |
| `error_logging.py` | Logs a caught error at the level the error asks for |
| `coordinate_text.py` | Reads and writes sky positions as text |

## How the parts work together

- **Requests.** The [router](../routers/rpc_router.py) sends each request to one service. A service never imports the router or the container, the part that builds the services. So each one can be tested alone.
- **Jobs.** Slow work runs as a job with progress and a log. The AI tools start the same jobs as the buttons of the app. Cancelling a job also stops the programs it started. One watcher reads the job list that all programs share. It tells every open window once when a job ends, and nothing else looks for that. The names of the jobs, which of them a list shows and the one sentence for a failure are decided here, so the desktop and the phone say the same.
- **Luminance before spectra.** Spectra take their star positions from a solved Luminance stack. So a request to stack both runs two jobs in order, and the second solves the Luminance, stacks the spectra and measures them. A cancel of the first cancels the second. When the Luminance cannot be solved, the spectra are still measured and the job says so.
- **Keeping the app quick.** Only a few slow requests run at once, so that quick ones are not held up.
- **Preparing answers.** After a start, the backend reads the past nights and the plan before you ask. This work has its own place in the queue and never delays a request of the user.
- **News.** After a change, the services tell every open window, which then reads its data again.
- **Words and colors.** The backend picks the words and the color of a status, such as "Interrupts M 45" in red, and sends them with a fixed code. So the desktop app and the phone show the same.
- **Alerts.** The backend decides when the user must act, such as when guiding is lost during pictures, a mount axis stops while it should track, a mount is not at its park position, the mount stops following the sky during a session, the telescope computer's clock is wrong, a device drops out while in use, or the guiding program warns that it cannot correct the mount. It checks each time it reads the telescope, with or without an open window. The desktop app and the phone only show the alert. The list of alerts is always in the system state and is empty when all is well. It is null only until the telescope was read once after a start; null means change nothing.
- **Observing session.** The backend works out the state of tonight's session and which of Start, Pause, Next target, Stop and Park are on, so the desktop app and a phone show the same. While a session runs, every other telescope and camera command is refused, except connecting a device that dropped out. Park and Stop are never refused.
- **Suggestions.** New measurements lead to new suggested observations. Many changes in a row give only one or two updates.
- **One writer.** Only one program may change the library. If another one does so already, the backend only reads and shows this as a status. Scripts send their changes through the open app.
- **Security.** A request must come from the app itself: the address and a secret token are checked. Only this computer can ask for the token. The backend opens only files inside the library's own folders.
- **Phones.** A phone has its own key, made in [Settings](../../documentation/user_interface/manual/settings.md#phone). The phone uses the desktop's own events and calls. It gets all of them except log lines, requests meant for the desktop window, script calls and the calls about its own key. From another computer the backend answers only the phone's two connections, from the local network and with the key. They are not encrypted.
- **A new telescope computer.** The library sets it up by itself. For a step that needs your password, the settings offer a button that opens a terminal on the computer that runs the backend.
- **Changing the telescope source.** Switching between the real and the simulated telescope restarts the backend. It is refused while work is running.

## Related pages

- [Public interface of the image library](../../astrometricslib/api/README.md) and [of the observatory library](../../wayfindinglib/api/README.md)
- [Simulated observatory](../../simulator/README.md)
- [MCP servers](../../mcp_servers/README.md), the AI tools
- [Settings](../../documentation/user_interface/manual/settings.md)
