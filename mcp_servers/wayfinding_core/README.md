# Wayfinding MCP server

This folder holds the `wayfindinglib-core` server. It gives an AI assistant the reading side of the observatory library: planning a night, how the equipment did on past nights, and the files on the telescope computer. It offers no tool that commands a device or changes a plan or a setting.

## What the tools cover

- **Observatory.** How the equipment did on past nights, its usual limits, and the files on the telescope computer.
- **Planning.** When a target is up, the star catalogs, and the stored observations and packages, with the suggestions and their reasons. An observation is one target, planned and photographed. A package holds the observations of one night.

The tools that read the live equipment, and those that copy frames or logs from the telescope computer, are on the [backend server](../backend/README.md). Only the running app is connected to the equipment.

## Files

| File | What it does |
| --- | --- |
| `definition.py` | Turns the public methods of the library into tools |
| `__main__.py` | Starts the server |
| `tool_manifest.json` | The reviewed list of tools, written by a script. Do not edit it by hand |
| `test/` | The tests, including one that checks that no command reaches the equipment while the app only watches |

## Links

- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [MCP servers](../README.md), which explain how a tool call works and how to change the list of tools
- [Tool inventory](../inventory/README.md)
