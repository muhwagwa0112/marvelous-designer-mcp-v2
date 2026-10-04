# Architecture

## Data flow

```text
MCP client
  -> stdio / JSON-RPC
  -> marvd_mcp.server
  -> guard + transaction + capability registry
  -> signed atomic request in %LOCALAPPDATA%\MarvD\MCP\v2
  -> UI Automation invokes "MarvD MCP Dispatcher"
  -> one-shot in-app Python dispatcher
  -> official Marvelous Designer Python API
  -> signed atomic response
  -> common MCP result envelope
```

The in-app code never listens on a port, creates a background polling thread,
or executes caller-supplied Python. A plug-in invocation claims one request,
executes one allow-listed operation, writes one response, and returns to the
Marvelous Designer event loop.

## Execution routes

- `python_api`: any public runtime-discovered callable from `export_api`,
  `import_api`, `pattern_api`, `fabric_api`, `utility_api`, or `rest_api`.
- `workflow`: reviewed adapters for scene inspection, manifests, checkpointing,
  project open/save, pattern listing, and fabric listing.
- `ui_automation`: catalogued Qt/UIA controls and explicit normalized canvas
  gestures with before/after screenshots.
- `local`: process discovery, dependencies, jobs, confirmations, and transaction
  state that do not call Marvelous Designer.

## Concurrency and failure semantics

An inter-process file lock serializes all dispatches from every stdio server
process. Each request has a UUID and deadline. A missing response is
`unknown_outcome`, not an automatic retry. The dispatcher moves expired or
unreadable requests to `failed/` without running them, so a dropped trigger
cannot leave later calls one request behind. The caller must inspect the scene
fingerprint or project state before deciding whether another mutation is safe.

## Version drift

The tracked official manifest is generated from the current Marvelous Designer
developer documentation. The in-app `runtime_manifest` probe is authoritative
for the installed build. New functions become `version_changed` capabilities;
documented functions missing from the runtime become unavailable and fail the
coverage gate.
