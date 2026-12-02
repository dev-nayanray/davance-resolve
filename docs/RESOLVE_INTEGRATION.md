# RESOLVE INTEGRATION

**Phase 3 — DaVinci Resolve Studio 20 integration**

## Status

| Component | Status | Verified on-station? |
|---|---|---|
| Resolve Controller package (`resolve_controller/`) | Code complete | **NO** — runs on the editing workstation |
| Probe script (`probe/verify_api.py`) | Code complete | **NO** — owner must run it on-station |
| Allow-list (generated from `RESOLVE_API_VERIFIED.json`) | Code complete | **NO** — depends on the probe |
| `.drp` backup before critical commands | Code complete | **NO** — depends on a verified Resolve |
| OTIO exporter (`media/otio_export.py`) | Code complete + tested | **NO** — Resolve's OTIO import is verified on-station |
| Backend Resolve Controller client (`resolve/client.py`) | Code complete | YES (unit-tested) |
| Controller router endpoints | Code complete + tested | YES |
| Media Engine (FFprobe/pHash/PySceneDetect/Whisper) | Code complete + tested | YES (on this sandbox) |
| Real A02/A03/A08 agents | Code complete + tested | YES (on this sandbox) |

Everything marked **NO** above is a Phase 3 deliverable whose code is complete
but whose runtime verification requires the editing workstation. The probe
script is the gate: until `RESOLVE_API_VERIFIED.json` exists, the controller
stays in stub mode (returns `ok=False, error='resolve-api-not-verified'` for
every command).

## Architecture

```
+--------------------------+         HTTPS (poll)         +-----------------------------+
|  Editing workstation     |  ---------------------------  |  Backend (FastAPI)          |
|  - DaVinci Resolve 20    |  <-- service token header --  |  - ResolveControllerClient  |
|  - DaVinciResolveScript  |  --> GET  /controller/         |  - workflow engine          |
|  - resolve_controller/   |         pending_commands      |  - Postgres + Redis         |
|    (this package)        |  <-- POST /controller/result  |  - Agents (A01–A11)         |
+--------------------------+                               +-----------------------------+
```

Hard rules (from the system prompt, enforced by the controller):
- The editing workstation polls the backend over HTTPS using a service token.
- The controller does NOT expose an inbound port.
- One Resolve command at a time.
- Allow-listed commands only. **No delete command.**
- Before each critical command, verify project identity AND create a `.drp`
  backup in `14_Archive/`.
- After each command, save the project AND report the result.
- The API is silent on failure (returns `False`/`None`); every call is
  defensively checked.

## The Phase 3 setup steps (run on the editing workstation)

### Step 1: install Python + dependencies

The owner's editing workstation needs Python 3.10–3.12 (3.13 may fail with
`fusionscript`; check Resolve's README). The controller package only needs
`requests` + `loguru` (no DaVinciResolveScript import until the probe runs).

```bash
cd resolve_controller/
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install requests loguru
```

### Step 2: configure Resolve's scripting environment

Resolve does not put itself on `PYTHONPATH` by default. Set these env vars
(macOS paths shown — adjust for your OS):

**macOS:**
```bash
export RESOLVE_SCRIPT_API="/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
export RESOLVE_SCRIPT_LIB="/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
export PYTHONPATH="$PYTHONPATH:$RESOLVE_SCRIPT_API/Modules/"
```

**Windows:**
```cmd
set RESOLVE_SCRIPT_API=%PROGRAMDATA%\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting
set RESOLVE_SCRIPT_LIB=C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll
set PYTHONPATH=%PYTHONPATH%;%RESOLVE_SCRIPT_API%\Modules\
```
(Leave the quotation marks OFF the paths on Windows — they break the connection.)

**Linux:**
```bash
export RESOLVE_SCRIPT_API="/opt/resolve/Developer/Scripting"
export RESOLVE_SCRIPT_LIB="/opt/resolve/Libraries/Fusion/fusionscript.so"
export PYTHONPATH="$PYTHONPATH:$RESOLVE_SCRIPT_API/Modules/"
```

Resolve must be running with a project open before the probe can connect.
External scripting requires Resolve Studio (the owner has Studio).

### Step 3: run the probe (one-time)

```bash
cd resolve_controller/
# Optional: pass a short test clip to run the test-project step.
python -m probe.verify_api --test-clip /path/to/a/short/clip.mp4
# OR skip the test project (just list the available API methods):
python -m probe.verify_api --skip-test-project
```

The probe:
1. Imports `DaVinciResolveScript` and connects to Resolve.
2. Prints the version.
3. Lists the methods on `Resolve`, `ProjectManager`, `Project`, `MediaPool`,
   `Timeline`, `Gallery`.
4. (Optional) Creates a test project, imports a test clip, creates a 1-clip
   timeline, adds a marker, exports a `.drp` backup, saves the project.
   The test project is left in Resolve — delete it manually from the Project
   Manager (the controller has NO delete command).
5. Writes `RESOLVE_API_VERIFIED.json` with the verified method names + a
   short return contract for each.

The probe does NOT delete anything.

### Step 4: configure the controller

Copy `.env.example` to `.env` and edit:

```
BACKEND_URL=https://your-backend.example.com
CONTROLLER_SERVICE_TOKEN=<must match the backend's CONTROLLER_SERVICE_TOKEN>
POLL_INTERVAL_SECONDS=2
PROJECT_ROOT=/path/to/your/projects
RESOLVE_API_VERIFIED_PATH=./RESOLVE_API_VERIFIED.json
ARCHIVE_FOLDER=/path/to/your/projects/14_Archive
```

### Step 5: run the controller

```bash
python -m controller.main
```

The controller:
- Polls `GET /controller/pending_commands` with the service token every
  2 seconds.
- Picks up ONE command at a time.
- Verifies the command is in the allow-list (rejects anything else).
- If the command is marked `critical`, takes a `.drp` backup first.
- Executes the command via the verified Resolve API methods.
- Posts the result back to `POST /controller/result`.
- Sleeps and repeats.

If `RESOLVE_API_VERIFIED.json` is missing, the controller logs an error and
stays in stub mode: every command returns `ok=False, error='resolve-api-not-verified'`,
the backend records the failure as an `events` row, and the workflow engine
moves the task to FAILED (and after 2 correction rounds, NEEDS_REVIEW).

## The allow-list (17 commands, no delete)

The controller's allow-list (`controller/adapter.py`):

| Command | Purpose | Critical? | Category (Gap C) |
|---|---|---|---|
| `ping` | health check | no | API |
| `open_project` | open an existing project by name | no | API |
| `create_project` | create a new project by name | no | API |
| `save_project` | save the current project | no | API |
| `export_drp` | export a `.drp` backup | yes | API |
| `import_media` | import media files into the media pool | no | API |
| `create_bin` | create a bin (folder) in the media pool | no | API |
| `import_otio` | import an OTIO file as a timeline | yes | File-based |
| `create_timeline_from_clips` | fallback: create a timeline clip-by-clip | yes | API |
| `add_marker` | add a marker at a frame | no | API |
| `apply_lut` | apply a LUT (TEST PROJECT ONLY) | n/a | API |
| `render_add_job` | add a render job | yes | API |
| `render_start` | start the render queue | yes | API |
| `render_status` | poll render status | no | API |
| `close_project` | close the current project | yes | API |
| `audio_cleanup` (Gap D) | ffmpeg afftdn + loudnorm on copies in `03_Audio/processed/` | no | File-based |
| `render_proxy` (Gap E) | ffmpeg 720p H.264 proxy to `08_Proxy_Media/` | no | File-based |

There is **NO delete command** in the allow-list. The controller rejects
any command not in this list (defense in depth — the backend also enforces
its own allow-list in `resolve/client.py`).

## Capability matrix — API / file-based / manual-assisted (Gap C)

The proposal (section 7.1) classifies each Resolve operation into 3 categories.
This table is the explicit record. Confirm each API method against the scripting
README that ships with your Resolve 20 install (Help → Documentation → Developer).

| Operation | Category | How |
|---|---|---|
| Open / create / save project | **API** | `ProjectManager.CreateProject`, `LoadProject`, `SaveProject` |
| Import media, build bins | **API** | `MediaPool.AddSubFolder`, `MediaPool.AddClipsToMediaPool` (folders 02–06) |
| Build timeline from editing blueprint | **File-based** (recommended) | Convert blueprint to OTIO or FCPXML, then `MediaPool.ImportTimelineFromFile`; supports cuts, tracks, simple dissolves |
| Build timeline (fallback) | **API** | `CreateEmptyTimeline` + `AppendToTimeline` with start/end frame, track, record frame per clip |
| Markers (notes for editor, chapters) | **API** | `Timeline.AddMarker` / `TimelineItem.AddMarker` |
| Transitions, J/L cuts, speed ramps | **Manual-assisted** | Agent writes markers with instructions; editor applies in Resolve |
| Color: LUT and primary correction | **API** | `TimelineItem.SetLUT`, `TimelineItem.SetCDL`, or apply a saved grade with `Timeline.ApplyGradeFromDRX` |
| Color: windows, tracking, secondaries | **Manual-assisted** | Plan + markers; colorist finishes in Resolve; owner approves |
| Fusion titles, lower thirds | **API** | `Timeline.InsertFusionTitleIntoTimeline` or `TimelineItem.ImportFusionComp` with tested templates |
| Audio clean-up, normalising | **File-based** (Gap D) | `ffmpeg -af afftdn,loudnorm` on copies in `03_Audio/processed/`, then import |
| Audio mix, music ducking, Fairlight FX | **Manual-assisted** | Audio plan as markers + level sheet; editor mixes in Fairlight |
| Render queue and export | **API** | `LoadRenderPreset`, `SetRenderSettings`, `AddRenderJob`, `StartRendering`, poll `GetRenderJobStatus` |
| Proxy preview for browser | **File-based** (Gap E) | `ffmpeg` 720p H.264 proxy to `08_Proxy_Media/`; served by the backend |
| Project backup | **API** | `ProjectManager.ExportProject` to `.drp` in `07_Resolve_Project` |
| Status reporting | **API** | Controller heartbeat + result JSON to the backend |

## What the controller does NOT do

- Delete anything (no delete command).
- Publish anything (publishing is a separate Phase 6 PublisherWorker).
- Decide workflow state (the backend's Python state machine does that).
- Run more than one Resolve command at a time.
- Fully automate audio mixing, transitions, tracking, or other creative
  operations that the API does not deterministically support. For each such
  operation, the controller offers a "stage the change in a test project +
  prompt the owner to apply manually" path (Phase 4+).

## Known public Resolve API issues the controller defends against

- **`AddRenderJob()` may produce green/all-zero frames with HEVC Main10
  sources** (publicly reported). Post-render QC (Phase 4–5) samples the
  first/middle/last frames and the audio waveform; a zero-frame render is
  rejected. Consider ProRes master as a safer intermediate.
- **The API returns `False`/`None` silently on failure.** Every controller
  call returns a `Result{ok, value, error, method, version, duration_ms}`;
  `ok=False` is NOT "done". The backend records the failure as an `events`
  row and the workflow engine retries with backoff.

## UNKNOWNs (must be verified on-station before Phase 3 passes Gate A)

These are the Phase 3 prerequisites the owner must supply:

1. **The exact installed Resolve version** (Help → About DaVinci Resolve).
2. **The OS** of the editing workstation (Windows / macOS / Linux) — affects
   path separators, env-var syntax, and some method names.
3. **The exact Python version** that Resolve's `fusionscript` library was
   built against (3.10–3.12 expected to work; 3.13 may fail).
4. **The exact filesystem paths** to `DaVinciResolveScript.py`, the
   `Modules` folder, and the `fusionscript` library.
5. **The exact required environment variables** and their values.
6. **Whether OTIO import is natively supported** in the installed version
   (yes / no / partial). If not, the controller falls back to
   `create_timeline_from_clips`.
7. **Whether the editing workstation has network access** to reach the
   backend over HTTPS (the controller polls, so it needs outbound HTTPS).
8. **A small set of real raw footage** (3–10 short clips) for the Gate A
   test (a real project produces an approved editing plan + a correct
   Resolve timeline).

Until the probe runs and produces `RESOLVE_API_VERIFIED.json`, the
controller's allow-list stays empty and every command returns
`ok=False, error='resolve-api-not-verified'`. This is intentional — the
system refuses to call Resolve methods it has not verified against the
installed version.

## Phase 3 exit criteria — Gate A

A real project with real raw footage produces:
1. An approved editing plan (owner clicks APPROVE in the Approval Inbox).
2. The Resolve Controller, on the editing workstation, creates a Resolve
   timeline that matches the approved plan (clip count + duration verified).
3. The Resolve project is saved and a `.drp` backup exists in `14_Archive`.

The owner approves Gate A sign-off after the above are demonstrated on a
real project.

## Files in this Phase 3 deliverable

### Backend (`backend/`)
- `app/media/engine.py` — Media Engine (FFprobe, PySceneDetect, pHash, Whisper, proxies).
- `app/media/otio_export.py` — OTIO exporter (editing blueprint → .otio file).
- `app/agents/a02_real.py` — real A02 Footage Analysis agent.
- `app/agents/a03_real.py` — real A03 Editing & Storytelling agent.
- `app/agents/a08_real.py` — real A08 Copyright & Rights agent.
- `app/agents/synthetic.py` — updated to use the real A02/A03/A08 agents.
- `app/resolve/client.py` — backend-side Resolve Controller client.
- `app/resolve/__init__.py`.
- `app/routers/projects.py` — added `/media_intake`, `/assets`, `/assets/{id}` endpoints.
- `app/routers/workers.py` — updated `_build_agent_input` to pass real data.
- `app/routers/misc.py` — added `/controller/pending_commands`, `/controller/result`.
- `app/tests/test_phase3.py` — 18 Phase 3 tests (FFprobe, pHash, scene detection, A02, A03, A08, OTIO, end-to-end).
- `app/tests/fixtures/clip_a.mp4`, `clip_b.mp4`, `clip_c.mp4` — sample test media.

### Editing workstation (`resolve_controller/`)
- `README.md` — setup instructions for the editing workstation.
- `.env.example` — controller configuration.
- `probe/__init__.py`, `probe/verify_api.py` — the one-time API verification probe.
- `controller/__init__.py`, `controller/adapter.py` — the Resolve adapter with the allow-list + `.drp` backup.
- `controller/main.py` — the polling service.

### Frontend (`frontend/`)
- `app/projects/[id]/assets/page.tsx` — Assets & Rights page (media intake + rights states).
- `lib/api.ts` — added `listAssets`, `mediaIntake`, `updateAssetRights` API calls.
- `app/projects/[id]/page.tsx` — added a link to the Assets & Rights page.

### Documentation (`docs/`)
- `RESOLVE_INTEGRATION.md` — this file.
