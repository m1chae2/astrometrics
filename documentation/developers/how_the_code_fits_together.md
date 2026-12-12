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

Start with the package root. Its main class is `Astrometrics` in one library and `Wayfinder` in the other. Each class groups its methods into sub-APIs, such as `astrometrics.processing`.

Each package has a README next to the code that describes its folders:

- [astrometricslib/api/README.md](https://github.com/m1chae2/astrometrics/blob/main/astrometricslib/api/README.md)
- [wayfindinglib/api/README.md](https://github.com/m1chae2/astrometrics/blob/main/wayfindinglib/api/README.md)
- [backend/services/README.md](https://github.com/m1chae2/astrometrics/blob/main/backend/services/README.md)
- [mcp_servers/README.md](https://github.com/m1chae2/astrometrics/blob/main/mcp_servers/README.md)
- [simulator/README.md](https://github.com/m1chae2/astrometrics/blob/main/simulator/README.md)

The backend lists everything that a client may call in [backend/public_interface.py](https://github.com/m1chae2/astrometrics/blob/main/backend/public_interface.py). The list holds the RPC methods, the events and the routes. The app's generated types follow this list.

For examples of library calls, see the [library quick start](../how_to/library_quick_start.md). For the signature of every public call, see the [API reference](../api/index.rst).

## Parameters

Every tuned value is a `TunedParameter`. It is declared next to the code that uses it. Each declaration records a `status` (Measured, Partly measured or Design estimate) and `measured_on`, the targets on which the value was measured. The [parameters page](parameters.md) lists all declarations and is generated from the code.
