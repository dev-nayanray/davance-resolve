# Phase 4: DaVinci Resolve integration. Plan

Branch `phase/04-davinci-resolve`, from Phase 3 (`a2e252b`). Builds on the existing controller, probe and command
queue; nothing is removed.

## What the audit of the existing Resolve code found

The command queue on the server is sound (one command at a time, exact results, no delete or publish command,
backup before risky commands). But the controller on the Mac and its acceptance probe call several methods that
are not in Resolve's published scripting API, so **neither could ever work on a real Resolve**:

| Existing call | Published API (Resolve scripting README) |
|---|---|
| `ProjectManager.OpenProject(name)` | `ProjectManager.LoadProject(name)` |
| `Project.ExportProject(path, withMedia=False)` (the .drp backup) | `ProjectManager.ExportProject(projectName, filePath, withStillsAndLUTs)` |
| `MediaPool.AddClipsToMediaPool(files)` | `MediaPool.ImportMedia([paths])` |
| `Project.ImportOTIO(path, name)` | `MediaPool.ImportTimelineFromFile(path, {"timelineName": …})` |
| `Folder.AddSubFolder(name)` | `MediaPool.AddSubFolder(folder, name)` |
| `Project.AddRenderJob(settings)` | `Project.SetRenderSettings(settings)` then `Project.AddRenderJob()` |
| `TimelineItem.SetCDL({"slope": 1.2, …})` | `SetCDL({"NodeIndex": "1", "Slope": "1.2 1.2 1.2", "Offset": …, "Power": …, "Saturation": "1.0"})` |
| `InsertFusionTitleIntoTimeline(name, frame, fields)` | `InsertFusionTitleIntoTimeline(name)`, at the playhead |
| `ProjectManager.CloseProject()` | `ProjectManager.CloseProject(project)` |
| `apply_lut` | was a stub that always failed |

The existing tests passed only because their stand-in Resolve objects copied the same invented methods.
The controller also accepted only Resolve 20 (the current release is 21) and sent the server's own file paths to the Mac.

## Pieces

| # | Piece | What it does | Acceptance test (here, against the stand-in) |
|---|---|---|---|
| 1 | Published API | Controller and probe rewritten against the published calls above. A strict stand-in Resolve (`resolve_controller/fake_resolve.py`) offers **only** published methods and fails on anything else | all controller commands and the probe pass on the strict stand-in; the old calls are refused by it |
| 2 | Your installed version | Resolve 20 or later. The controller runs only on the exact version the probe passed on; after a Resolve update it stops and asks for the probe again | 20 and 21 accepted; 19 refused; 20.1 verified but 21.0 running → refused with "run the probe again" |
| 3 | Capability matrix | The probe tries each feature in a disposable project (import, timeline, marker, CDL, LUT, title, audio placement, save, .drp backup, render, cancel) and records PASS/FAIL per feature. The controller refuses a feature the probe did not pass and says which manual step to do instead. `RESOLVE_CAPABILITY_MATRIX.md` is generated from the probe report; the controller reports it to the dashboard's Resolve page | matrix generated; a failed feature is refused with its manual step; the Resolve page shows the matrix |
| 4 | Shared paths | `PATH_MAP` on the Mac (`server folder => Mac folder`) translates every file path in a command, and the media paths inside the OTIO timeline (a translated copy; the original is not touched) | paths translated both ways; OTIO copy points at Mac paths; a path outside the map is refused |
| 5 | Colour, titles, markers, audio | Before rendering, the approved plans are sent: CDL per source clip, the camera's log-to-Rec.709 LUT when that file is in the LUT folder, a title card with the project name, the audio mix notes as markers, the cleaned audio on its own track lined up with the picture. Each is sent once (safe to retry). A feature the probe did not pass is skipped and listed as a manual step on the render, so you see it before approving | each piece reaches the stand-in timeline with the right values; retry does not duplicate; unsupported → manual step listed |
| 6 | Render, verify, recover | The rendered file is checked against the plan (length, picture size, frame rate, sound present when expected). If Resolve closes during a job: the job is marked for review, never repeated blindly, and the controller reconnects when Resolve is back | wrong length refused; Resolve "closed" mid-render → NEEDS_REVIEW; next command after restart works |
| 7 | Manual steps | `docs/RESOLVE_MANUAL_STEPS.md`: what to do by hand for each feature the API cannot do (creative look LUTs, Fusion templates other than Text+, Fairlight mix, colour space transform) | written |

End-to-end acceptance here: the real server, worker and controller processes, with the strict stand-in in place of
Resolve, take a project from footage to the final render approval in `RENDER_MODE=resolve`, and the render is
checked against the plan. Then the stand-in is "closed" during a render to test recovery.

**What cannot be verified here:** everything on a real Resolve. That needs one probe run on your Mac mini
(instructions in the report). Until it passes there, Resolve stays NOT VERIFIED.

Owner rules kept: no delete or publish command; a .drp backup before every risky command; original footage is never
written; the final render still needs your approval; no paid service; Docker is not touched.
