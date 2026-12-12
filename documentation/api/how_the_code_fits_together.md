# How the code fits together

Astrometrics consists of two Python libraries, a backend service, a desktop app, a set of servers for AI agents and a simulator. Each part has one job, and each depends only on the parts below it. This page names the parts and the rules that connect them. For the user's view of the same system, see [What Astrometrics does](../introduction/what_astrometrics_does.md).

## The layers

**astrometricslib** processes frames. It performs stacking, plate solving, photometry, spectroscopy and asteroid detection. It needs no telescope, so it can be used on archived frames. It never imports `wayfindinglib`, `backend` or `mcp_servers`.

**wayfindinglib** runs the observatory. It plans observations, controls the equipment through INDI and PHD2, runs a night and reviews the results. It uses `astrometricslib` for every image calculation. `astrometricslib` never uses it. It never imports `backend` or `mcp_servers`.

**backend** is a FastAPI service. It owns the database, the hardware drivers and the state that lasts between requests. The app calls it through one route, `/api/rpc`, and receives events through WebSockets. The backend serializes data and starts jobs. The calculations stay in the libraries.

**The desktop app** is a React and Electron client, in `ui/` and `electron/`. It uses only the interface that the backend declares. It cannot call the libraries directly.

**The MCP servers** (`mcp_servers/`) let AI agents call the libraries and read the state of the running backend. They use only the public names of the libraries. The backend server reaches the running backend through `/api/rpc`.

**The simulator** (`simulator/`) builds a simulated observatory that runs on one computer. It starts the backend as its child process. It uses only the public names of the libraries and `backend.public_interface`. No other part imports it.

## Dependencies

```{mermaid}
flowchart TD
    ui["Desktop app (ui, electron)"] -->|"/api/rpc, WebSockets"| backend
    backend --> wayfindinglib
    backend --> astrometricslib
    mcp["MCP servers"] --> wayfindinglib
    mcp --> astrometricslib
    mcp -->|"/api/rpc"| backend
    wayfindinglib --> astrometricslib
    sim["Simulator"] -->|"starts"| backend
    sim --> wayfindinglib
    sim --> astrometricslib
```

An arrow means that the source uses the target. No arrow points up from a library to the backend, the MCP servers or the simulator. An import-linter contract checks the rule about the simulator, and ESLint checks the rules about the app.

## Where to start reading

Each library exposes its package root and a few public modules. Everything else is private and sits in `_internal`. Only the owning library and the tests may import `_internal`.

| Package | Public modules |
| --- | --- |
| `astrometricslib` | The package root, `arguments`, `exceptions`, `reports`, `jobs`, `drivers`, `parameters` |
| `wayfindinglib` | The package root, `exceptions`, `reports`, `logs`, `drivers` (the PHD2 client only) |

Start with the package root. Its main class is `Astrometrics` in one library and `Wayfinder` in the other. Each class groups its methods into sub-APIs, such as `astrometrics.processing`. The section [The Python API](#the-python-api) lists them.

Each package has a README next to the code that describes its folders:

- [astrometricslib/api/README.md](https://github.com/m1chae2/astrometrics/blob/main/astrometricslib/api/README.md)
- [wayfindinglib/api/README.md](https://github.com/m1chae2/astrometrics/blob/main/wayfindinglib/api/README.md)
- [backend/services/README.md](https://github.com/m1chae2/astrometrics/blob/main/backend/services/README.md)
- [mcp_servers/README.md](https://github.com/m1chae2/astrometrics/blob/main/mcp_servers/README.md)
- [simulator/README.md](https://github.com/m1chae2/astrometrics/blob/main/simulator/README.md)

The backend lists everything that a client may call in [backend/public_interface.py](https://github.com/m1chae2/astrometrics/blob/main/backend/public_interface.py). The list holds the RPC methods, the events and the routes. The app's generated types follow this list.

For examples of library calls, see the [library quick start](../how_to/library_quick_start.md). For the signature of every public call, see the [API reference](../api/index.rst).

## The Python API

Both libraries follow one pattern. A script builds one entry object, which has no methods of its own. It has one attribute for each sub-API, and each sub-API groups related methods. All sub-APIs of one entry object read and write the same storage.

The entry class of `astrometricslib` is `Astrometrics`.

| Attribute | What it does |
| --- | --- |
| `targets` | Creates, reads, changes and deletes targets. Its child `frames` selects, adds, scans and deletes the frames of a target. |
| `stars` | Reads and changes star records, runs catalog queries and searches light curves for periods. |
| `processing` | Holds one object for each pipeline: `stacking`, `enhancement`, `astrometry`, `photometry`, `spectroscopy` and `asteroids`. |
| `calibration` | Tracks the darks, biases and flats, judges each set and holds the noise profile of each camera. Its child `frames` adds, rescans and measures the files. |
| `quality` | Reads stored quality measurements (`records`) and measures raw frames (`frames`), stacks (`stacks`) and single images (`blocks`). |
| `visualization` | Draws frames and stacks as pictures and plots results. |
| `jobs` | Reads the history of running and finished jobs. |
| `observatories` | Keeps the equipment configurations, each a set of equipment used together. |

The entry class of `wayfindinglib` is `Wayfinder`. It holds an `Astrometrics` object as `astrometrics`.

| Attribute | What it does |
| --- | --- |
| `control` | Operates the devices through the children `mount`, `imaging`, `guiding`, `safety`, `equipment` and `remote`. |
| `planning` | Decides what to observe, through `sessions` (night plans), `packages` (imaging requests), `sky` (visibility and tonight's ranking) and `catalogs`. |
| `execution` | Runs an observing session, recovers it after a fault and reconciles it with the captured frames. |
| `review` | Reports how past and current nights went, through `nights`, `targets`, `guiding`, `performance` and `alignment`. |

### How results come back

- A method that builds an answer returns a result object with typed fields. Read the fields by name. The result classes are private and are not imported.
- A query returns a `Page` with the fields `items`, `total` and `next_offset`. It returns every match unless `limit` is given.
- Every pipeline run records a job. Reads record none.
- A call itself waits until it ends. `astrometricslib.jobs.run_as_background_job` runs a slow call in a thread. It answers with the result, or with a job id if the call is still running after a grace period. The backend and the MCP servers use it. `astrometrics.jobs` reads the job later.

### Public modules

| Module | Contents |
| --- | --- |
| `astrometricslib.arguments` | Argument types and checks that both libraries share, such as `Page` and `FrameChoice`. |
| `astrometricslib.exceptions` | The errors a script catches, and helpers that turn an error into a plain record and back. |
| `astrometricslib.reports` | The quality reports and row shapes that checks return. |
| `astrometricslib.jobs` | The job store, the context tools that record work as a tracked job, and `run_as_background_job`. |
| `astrometricslib.drivers` | The data store and file tools that other programs share. |
| `astrometricslib.parameters` | The tuned-parameter declaration and the resolver for its values (see [Parameters](#parameters)). |
| `wayfindinglib.exceptions` | The errors of this library. |
| `wayfindinglib.reports` | The states and levels that results report, such as `RunState` and `PackageStatus`. |
| `wayfindinglib.logs` | Readers for the Ekos analyze log. |
| `wayfindinglib.drivers` | The PHD2 client. |

### Example

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
target = astrometrics.targets.get("M 13")
frames = astrometrics.targets.frames.query(target)
result = astrometrics.processing.stacking.run(target, frames)
print(frames.total, result.stacked_path)
```

`targets.get` returns `None` when the target does not exist. For more examples, see the [library quick start](../how_to/library_quick_start.md).

## Pipelines

- [Stacking](../pipelines/stacking.md): combines the light frames of a target into one stack.
- [Astrometry](../pipelines/astrometry.md): solves where a stack points and names its stars.
- [Photometry](../pipelines/photometry.md): measures star brightness and light curves.
- [Spectroscopy](../pipelines/spectroscopy.md): extracts and classifies star spectra.
- [Asteroid detection](../pipelines/asteroid_detection.md): finds moving objects across frames.
- [Observatory](../pipelines/observatory.md): plans, runs and reviews a night.

## Parameters

Every tuned value is a `TunedParameter`. It is declared next to the code that uses it. Each declaration records a `status` (Measured, Partly measured or Design estimate) and `measured_on`, the targets on which the value was measured. The [parameters page](parameters.md) lists all declarations and is generated from the code.
