# Resolve Controller — Editing Workstation Service

This package runs on the editing workstation (the machine with DaVinci Resolve
Studio 20 installed). It is NOT part of the Docker Compose stack — it runs as a
local Python service and polls the backend over HTTPS using a service token.

## Architecture

```
+--------------------------+         HTTPS (poll)         +-----------------------------+
|  Editing workstation     |  ---------------------------  |  Backend (FastAPI)          |
|  - DaVinci Resolve 20    |  <-- service token header --  |  - Workflow engine         |
|  - DaVinciResolveScript  |  --> GET  /controller/         |  - ResolveControllerClient  |
|  - resolve_controller    |         pending_commands       |  - Postgres + Redis         |
|    (this package)        |  <-- POST /controller/result   |                            |
+--------------------------+                               +-----------------------------+
```

The controller does NOT expose an inbound port. It polls the backend for
commands and posts results back. The backend enqueues commands via
`ResolveControllerClient.enqueue()` (stored as `events` rows with
`event_type='controller_command'`).

## Hard rules (enforced by the controller)

- One Resolve command at a time.
- Allow-listed commands only (no delete, no publish).
- Before each **critical** command, verify project identity AND create a
  `.drp` backup in `14_Archive/`.
- After each command, save the project AND report the result.
- The API is silent on failure (returns `False`/`None`); every call is
  defensively checked and recorded as `ok=False` on failure.

## Phase 3 setup steps (run on the editing workstation)

### 1. Install Python + dependencies

```bash
# Python 3.10–3.12 (3.13 may fail with fusionscript; check Resolve's README).
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install requests loguru
```

### 2. Configure Resolve's scripting environment

Resolve does not put itself on `PYTHONPATH` by default. Set these env vars
(macOS paths shown; adjust for your OS — see RESOLVE_INTEGRATION.md for
Windows and Linux paths):

```bash
export RESOLVE_SCRIPT_API="/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
export RESOLVE_SCRIPT_LIB="/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
export PYTHONPATH="$PYTHONPATH:$RESOLVE_SCRIPT_API/Modules/"
```

Resolve must be running with a project open before the controller can connect.
External scripting requires Resolve Studio (the owner has Studio).

### 3. Run the probe (one-time)

The probe verifies which Resolve API methods are available on your installed
version and writes `RESOLVE_API_VERIFIED.json`. The controller stays in stub
mode (returns `ok=False, error='resolve-api-not-verified'`) until this file
exists.

```bash
python -m probe.verify_api
```

This:
- Connects to Resolve.
- Prints the version.
- Lists the methods on `Resolve`, `ProjectManager`, `Project`, `MediaPool`,
  `Timeline`, `Gallery`.
- Creates a test project, imports a test clip (you'll need to provide one or
  the probe will skip that step), creates a 1-clip timeline, adds a marker,
  exports a `.drp` backup to `14_Archive/`, closes the test project (you delete
  it manually — the controller has NO delete command).
- Writes `RESOLVE_API_VERIFIED.json` with the verified method names + return
  contracts.

### 4. Run the controller

```bash
python -m controller.main
```

The controller:
- Polls the backend's `/controller/pending_commands` endpoint with the
  service token.
- Picks up one command at a time.
- Verifies the command is in the allow-list (rejects anything else).
- If the command is marked `critical`, takes a `.drp` backup first.
- Executes the command via the verified Resolve API methods.
- Posts the result back to `/controller/result`.
- Sleeps 2 seconds between polls.

## Configuration

Copy `.env.example` to `.env` and edit:

```
BACKEND_URL=https://your-backend.example.com
CONTROLLER_SERVICE_TOKEN=<must match the backend's CONTROLLER_SERVICE_TOKEN>
POLL_INTERVAL_SECONDS=2
PROJECT_ROOT=/path/to/your/projects
```

## What the controller does NOT do

- Delete anything (no delete command in the allow-list).
- Publish anything (publishing is a separate Phase 6 PublisherWorker).
- Decide workflow state (the backend's Python state machine does that).
- Run more than one Resolve command at a time.
- Apply creative automation (full audio mix, transitions, tracking) that the
  API does not deterministically support. For each such operation, the
  controller offers a "stage the change in a test project + prompt the owner to
  apply manually" path.
