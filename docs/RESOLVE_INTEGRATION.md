# RESOLVE INTEGRATION

**Phase 4: DaVinci Resolve Studio 20+ integration.** This replaces the
Phase 3 version of this page, which listed API methods that the published
Resolve scripting API does not have.

## Status

| Part | State | On a real Resolve? |
|---|---|---|
| Controller (`resolve_controller/controller/`) | Done, 24 commands, tested against the stand-in | **NOT VERIFIED** |
| Workstation probe (`resolve_controller/probe/verify_api.py`) | Done, passes on the stand-in | **NOT VERIFIED** |
| Conform before render (`backend/app/resolve/conform.py`) | Done, tested end to end with the stand-in | **NOT VERIFIED** |
| Manual-steps stop and Try again | Done, tested end to end and in the browser | Not Resolve-specific |
| Controller heartbeat and Resolve page | Done, tested in the browser | Not Resolve-specific |
| OTIO export (`backend/app/media/otio_export.py`) | Fixed (A1 is now an audio track) | **NOT VERIFIED** whether Resolve reads it as expected |

"NOT VERIFIED" means: the code calls only methods documented in the Resolve
scripting README, and a strict stand-in accepts the calls, but nobody has run
it on Resolve yet. The probe on the editing workstation is the test that
settles it. Until it passes there, the dashboard says so.

## Architecture

```
+----------------------------+       HTTPS (controller polls)     +------------------------------+
| Editing workstation        |  --> GET  /controller/pending_commands | Backend (FastAPI)          |
|  - DaVinci Resolve Studio  |  --> POST /controller/result       |  - controller_commands outbox |
|  - resolve_controller/     |  --> POST /controller/heartbeat    |  - workflow + render dispatcher|
|    (no inbound port)       |  <-- service token on every call   |  - conform plan               |
+----------------------------+                                    +------------------------------+
```

Rules the controller enforces:

- Polls the backend; never listens on a port.
- One Resolve command at a time; allow-listed commands only; **no delete**.
- Refuses to run until a probe report for the running Resolve version exists.
- Before a critical command: checks the open project (and timeline) is the
  expected one and makes a non-empty `.drp` backup.
- After a command that changes the project: checks identity again and saves.
- Every Resolve call is checked; `False`/`None` is a failure, never "done".

## Setup on the editing workstation

Full steps are in [`resolve_controller/README.md`](../resolve_controller/README.md).
Scripting environment per operating system:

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
(Leave the quotation marks off the paths on Windows.)

**Linux:**
```bash
export RESOLVE_SCRIPT_API="/opt/resolve/Developer/Scripting"
export RESOLVE_SCRIPT_LIB="/opt/resolve/Libraries/Fusion/fusionscript.so"
export PYTHONPATH="$PYTHONPATH:$RESOLVE_SCRIPT_API/Modules/"
```

Then:

1. `python -m probe.verify_api --test-clip /path/to/clip.mov` (see the README
   for what it checks). It writes `RESOLVE_API_VERIFIED.json` only on PASS.
2. Set `.env` (backend URL, service token, `PATH_MAP` if the backend sees
   other paths), then `python -m controller.main`.
3. Open the Resolve page of a project in the dashboard. It should say the
   probe passed and the controller is connected.

Run the probe again after every Resolve update; the controller refuses to work
on a version the probe did not pass on.

## What happens during a project

**Timeline stage.** One `open_project` command with `create_if_missing`
(frame rate from the footage, 1920×1080), then `import_media`, `import_otio`
and `save_project`. The OTIO file has the cuts on V1 and the camera sound on A1.

**Render stage.** First the conform, built from the approved plans:

| Step | Command | From |
|---|---|---|
| Grade | `apply_grade` | Colour plan CDL values for the clips used in the edit, plus the camera's conversion LUT if the file is in the LUT folder |
| Title | `insert_title` | Fusion plan title text, a 5 s Text+ title at the start (only if the edit is 6 s or longer) |
| Audio | `place_audio` | The cleaned WAV files, on a new audio track under their clips; A1 is switched off only if every cut is covered |
| Markers | `add_markers` | Audio plan notes, one marker per frame |

Anything the plan asks for that cannot be done this way becomes a manual step.
If there are manual steps, the render stops before anything is queued; the
owner does them in Resolve and presses Try again. See
[`RESOLVE_MANUAL_STEPS.md`](RESOLVE_MANUAL_STEPS.md).

Then `render_add_job` (H.264 MP4, never overwriting a file), `render_start`
and `render_status` until it finishes. The backend checks the file with
ffprobe, including that its length matches the edit (within 3 frames or 1 %).
The render then waits for the owner at FINAL_RENDER_APPROVAL.

If Resolve restarts during a render, the backend cannot confirm the job any
more; the render goes to NEEDS_REVIEW and nothing is re-queued.

## The allow-list (24 commands, no delete)

The backend (`backend/app/resolve/client.py`) and the controller
(`resolve_controller/controller/adapter.py`) hold the same list.

| Command | What it does | Resolve API used |
|---|---|---|
| `ping` | health check | `GetVersion` |
| `open_project` | open a project, or create it with settings if asked | `ProjectManager.LoadProject`, `CreateProject`, `Project.SetSetting` |
| `create_project` | create a project with settings, read them back | `CreateProject`, `SetSetting`, `GetSetting` |
| `save_project` | save | `ProjectManager.SaveProject` |
| `export_drp` | `.drp` backup | `ProjectManager.ExportProject` |
| `import_media` | import files into the media pool | `MediaPool.ImportMedia` |
| `create_bin` | make a media pool folder | `MediaPool.AddSubFolder` |
| `import_otio` | build the timeline from the OTIO file (skips if it exists) | `MediaPool.ImportTimelineFromFile` |
| `create_timeline_from_clips` | fallback timeline | `MediaPool.CreateTimelineFromClips` |
| `add_marker`, `add_markers` | timeline markers (skips ones already there) | `Timeline.AddMarker`, `GetMarkers` |
| `apply_cdl`, `apply_lut`, `apply_grade` | primary grade and LUT on node 1 | `TimelineItem.SetCDL`, `SetLUT` |
| `insert_title` | Text+ title with the project text | `Timeline.InsertFusionTitleIntoTimeline`, Fusion `SetInput("StyledText")` |
| `place_audio` | cleaned audio on its own track | `MediaPool.AppendToTimeline`, `Timeline.AddTrack`, `SetTrackEnable` |
| `render_add_job` | one render job for the whole timeline | `SetCurrentRenderFormatAndCodec`, `SetRenderSettings`, `AddRenderJob` |
| `render_start` | start exactly that job | `StartRendering([job], False)` |
| `render_status` | poll it | `GetRenderJobStatus` |
| `render_cancel` | stop rendering | `StopRendering`, `IsRenderingInProgress` |
| `close_project` | close the project | `ProjectManager.CloseProject` |
| `audio_cleanup` | ffmpeg noise reduction and loudness on copies | (ffmpeg, not Resolve) |
| `render_proxy` | ffmpeg 720p proxy for the browser | (ffmpeg, not Resolve) |
| `validate_template` | always reports "not verified" | none |

`apply_cdl`, `apply_lut`, `apply_grade`, `insert_title` and `place_audio`
depend on optional features; if the probe did not pass a feature, the
controller answers `unsupported:` with the hand instructions instead.

## Capability matrix

| Operation | How | Verified on real Resolve |
|---|---|---|
| Open / create / save project, settings | API | NO |
| Import media, OTIO timeline | API, file-based | NO |
| Markers | API | NO |
| Primary grade (CDL) and conversion LUT | API, optional feature | NO |
| Text+ title | API, optional feature | NO |
| Cleaned audio placement | API, optional feature | NO |
| Render queue, status, cancel | API | NO |
| `.drp` backup | API | NO |
| Audio clean-up, proxies | ffmpeg | yes (no Resolve involved) |
| Lower thirds, end cards | by hand, listed as manual steps | n/a |
| Transitions, speed ramps, secondaries, tracking, Fairlight mix | by hand, markers only | n/a |

The probe writes the same table for the workstation it runs on
(`RESOLVE_CAPABILITY_MATRIX.md`). The stand-in result is in
[`phases/phase-04/`](phases/phase-04/).

## Things to check on the real Resolve (NOT VERIFIED)

1. That `ImportTimelineFromFile` reads our OTIO with the right in-points
   (we set `available_range` to the used range of each clip).
2. That `AppendToTimeline` honours `trackIndex` and `recordFrame`.
3. CDL and LUT both go on node 1. In Resolve a node's LUT is applied after
   its grade, so check that log clips look right.
4. The render codec name: the controller picks it from `GetRenderCodecs`.
5. A job that was added but never started stays in the render queue; the
   controller never deletes jobs.
6. Known public issue: renders from HEVC Main10 sources can come out green
   or black. Post-render QC samples frames and rejects a blank render.

## Testing without Resolve

`resolve_controller/fake_resolve.py` is a strict stand-in: it accepts only
the documented calls, with the documented argument shapes, and renders with
ffmpeg. It stores grades and titles but does not burn them into the pixels.
It names itself "STAND-IN (not real Resolve)" and the dashboard never counts
it as verified. Tests: `backend/app/tests/test_resolve_controller.py` and
`test_resolve_conform.py`.
