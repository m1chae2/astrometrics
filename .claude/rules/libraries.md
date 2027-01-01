---
paths:
  - "astrometricslib/**"
  - "wayfindinglib/**"
  - "simulator/**"
---

# The two libraries and the simulator

## Public names and `_internal`

- Each library offers its package root plus a few public modules. `astrometricslib`: `arguments`, `exceptions`, `reports`, `jobs`, `drivers`, `parameters`. `wayfindinglib`: `exceptions`, `logs`, and `drivers`, which exports only the PHD2 client. Everything else is private.
- Only the owning library, and the tests of either library, may import its `_internal`.
- Result models are private: read their fields, do not import the classes.
- When a public name is missing, ask the user for it. Do not reach around it.

## Layers in both libraries

Public API, helpers, the work, stored data, drivers. `models/` holds plain records that every layer may use. A public call only checks its input and passes it on. Only drivers reach outside the program.

## Targets

One `Target` is one object in the sky. It holds its pictures of every filter and every camera, and a list of stacks. Never make a second target for another filter.

## Folders of `wayfindinglib`

| Folder | What it does | May use |
| --- | --- | --- |
| `observation/planning` | decides the night | never control or a hardware driver, not even indirectly |
| `observation/execution` | hands the night to Ekos and follows it | planning, the observatory |
| `observatory/control` | reads and commands the equipment | performance |
| `observatory/performance` | how well the equipment did | never sends a command |
| `shared` | what observation and observatory both need | none of these four |
| `astronomy` | sky coordinates and limits, also for the drivers' safety checks | |
| `data_access` | settings, schedules and observations | |
| `drivers` | the outside world | none of these four |
| `api` | the public calls | nothing below it imports it |

The observatory never uses observation. Safety checks sit at the lowest layer, where a command is sent.

## Simulator

- The core (`astrometricslib`, `wayfindinglib`, `backend`, `mcp_servers`) never imports `simulator`.
- The simulator uses public names and `backend.public_interface`, plus the pinned internal calls through the library object (`astrometrics._internal`).
- `simulator.launch` builds the world and runs the backend as its child. The backend only reports the launch and saves the choice of source (`backend/launch_contract.py`).

## Astropy

`iers.conf.auto_download = False` and `iers.conf.auto_max_age = None` stay, so that nothing needs the internet.
