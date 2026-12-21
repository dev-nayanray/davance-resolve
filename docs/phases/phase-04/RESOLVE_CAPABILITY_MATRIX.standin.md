# Resolve capability matrix

Probe result: **PASS**  
Run at: 2026-12-21T17:38:35.373387+00:00  
Resolve: 20.2.3.6 (DaVinci Resolve Studio STAND-IN (not real Resolve))  
Platform: Windows-11-10.0.26300-SP0

> **This run used the test stand-in, not DaVinci Resolve.** It shows the probe and controller work; it says nothing about a real Resolve.

## Required (the controller runs nothing unless all pass)

| Check | Result | Detail |
|---|---|---|
| Python version Resolve can load | PASS | Python 3.12.8 |
| DaVinciResolveScript module imports | PASS | DaVinciResolveScript imported |
| Connects to the running Resolve | PASS | connected |
| Resolve 20 or later | PASS | 20.2.3.6 (needs 20 or later) |
| Studio edition (needed for external scripting) | PASS | 'DaVinci Resolve Studio STAND-IN (not real Resolve)' |
| Creates a throwaway test project | PASS | DavanceProbe_20261221_233835 |
| Sets the timeline frame rate and size | PASS | timelineFrameRate=30, timelineResolutionWidth=1280, timelineResolutionHeight=720 |
| Imports media (MediaPool.ImportMedia) | PASS | 1 clip(s) |
| Imports the edit as OTIO (MediaPool.ImportTimelineFromFile) | PASS | 2 cuts on V1, 2 on A1, source in-points read back |
| Adds and reads back a timeline marker | PASS | added, read back, and a repeat left one marker |
| Saves the project | PASS | saved |
| Writes a .drp backup (ProjectManager.ExportProject) | PASS | DavanceProbe_20261221_233835_20261221_233835_probe000.drp |
| Queues, renders and finishes a job | PASS | job finished, 755309 bytes |
| Stops a running render | PASS | stopped; Resolve reports 'cancelled' |

## Optional features (a feature that did not pass becomes a manual step)

| Feature | Result | If it did not pass | Detail |
|---|---|---|---|
| Colour plan applied as CDL (TimelineItem.SetCDL) | PASS | - | CDL set on 2 cut(s) |
| Camera conversion LUT on node 1 (TimelineItem.SetLUT) | PASS | - | LUT set on 2 cut(s) |
| Title card with the project name (Text+) | PASS | - | Text+ at the start reads 'Davance probe' |
| Cleaned audio placed under the picture | PASS | - | 2 cut(s) on A2 |
