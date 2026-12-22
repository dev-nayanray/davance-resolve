# Phase 7: Agents 4–6. Plan

Branch `phase/07-agents-4-6`, from Phase 6 (`e4144e8`). Builds on the editing-plan agent (A03), the colour agent
(A04), the Resolve conform and render steps (Phase 4), the manual-work lock and version compare (Phase 3), and
Agents 1–3 (Phase 6). Nothing is removed.

Goal from the approved plan: **a real edited and graded timeline.** Acceptance from the plan: edit and grade the
Sendai sample; make a manual change, then rerun the agents. You accept the timeline, A-roll, B-roll, highlight,
correction and grade; manual changes survive; versions can be compared.

## What exists today

- **Agent 4** (code A03): up to three clips in order of score, each cut to at most 15 s, on one video track. No
  A-roll / B-roll, no story sections, no multi-camera, shorts, highlight or transitions.
- **Resolve timeline step**: writes one video and one audio track as OTIO and imports it. The timeline is always
  called `<project>_timeline`, and the controller reuses a timeline with that name, so **a changed edit never
  reaches Resolve on a rerun** (found in this survey).
- **Agents 5 and 6** (code A04): one frame per clip; one brightness number becomes a single CDL slope. White
  balance is measured but not corrected. No per-camera matching, no look, no node plan. The conform step (Phase 4)
  already sends a CDL and a conversion LUT per clip to Resolve.
- **Compare**: any two results of one step can be compared field by field. Nothing compares two edits as edits.

## Pieces

| # | Piece | What it does | Acceptance test |
|---|---|---|---|
| 1 | Agent 4: A-roll, B-roll, missing shots | A-roll = clips with speech (an audio rule: energy in the voice band that rises and falls at speech rhythm), B-roll = the rest; your tag on the Edit page overrides either. Each storyboard panel from Agent 1 is filled with clips; a panel without footage, or a section shorter than planned, goes on the missing-shot list. Matching a clip to what a panel asks for by **content** needs an AI provider or your tag; the rules do not pretend to | speech clip → A-roll, silent clip → B-roll; a panel with no clip is listed as missing |
| 2 | Agent 4: main timeline | Sections from Agent 1's plan, in order. A-roll on V1 with its sound; B-roll as cutaways on V2 over the A-roll (A-roll sound continues), or on V1 when there is no A-roll. Dissolves between sections, cuts inside them. Multi-camera: clips recorded at the same time (recording time and length from Agent 2) are grouped; the edit switches to the best-scored angle. Rejected and duplicate clips stay out (Phase 6) | the OTIO has two video tracks, the right roles and dissolves; two overlapping clips form one multi-camera group |
| 3 | Agent 4: highlight and short | A separate highlight of about 2 minutes from the best kept shots, and a vertical short (up to 60 s), each with its own timeline. If there is not enough usable footage, it says how much there is and makes a shorter one | highlight ≈ 120 s from enough footage; with 40 s of footage it is 40 s and says why |
| 4 | Timelines in Resolve, versioned | Each run imports **new** timelines named with the edit version (`…_main_v2`, `…_highlight_v2`, `…_short_v2`). An existing timeline is never changed, so whatever you changed by hand in Resolve stays. The stand-in learns several video tracks and dissolves (marked as assumptions until the probe runs on the Mac mini) | rerun after a change gives a v2 timeline; v1, with a manual change, is untouched |
| 5 | Your manual changes | An Edit page: for each clip, set the role (A-roll / B-roll / leave out), pin it to a storyboard panel, or set in and out points. Saved as versioned changes; every later run of Agent 4 applies them first. Reset removes a change | change → rerun → the new edit has the change; a later rerun keeps it |
| 6 | Agent 5: technical correction per camera | Per clip from several frames: exposure to a target, white balance by per-channel slope (grey world, limited), log footage through its conversion LUT. Clips from the same camera get the same base correction; other cameras are matched to the A-roll camera. Technical colour QC: the correction is applied to the sampled frames in code and measured again | a too-dark and a blue-tinted clip come out within tolerance after correction, measured |
| 7 | Agent 6: look, LUTs and nodes | A look per project (natural, warm documentary, cool, high contrast, or a creative LUT from your LUT folder), as a node plan: node 1 technical (Agent 5), node 2 look, node 3 creative LUT. Resolve's scripting can set a CDL or LUT on an **existing** node but cannot add nodes; where a clip has fewer nodes, the look is sent as a manual step rather than merged silently | node plan per clip; with one node the look is a manual step, not lost |
| 8 | Highlight and short export and QC | At the render step, the highlight and short are rendered with the main video and each gets the same post-render QC. Your final render approval covers all three; nothing is published | three files, three QC results, one approval |
| 9 | Compare versions | Edit versions compared as edits: clips added, removed, trimmed or moved, role changes, section lengths, total length, grade changes per clip | compare v1 and v2 shows the manual change and nothing invented |

End to end, in a real browser: a test project with a speech clip, B-roll clips, two overlapping angles and a
blue-tinted clip; Agent 4 builds the edit, highlight and short; the owner changes a clip's role on the Edit page
and reruns; v2 keeps the change; the compare view shows it; the timelines reach the Resolve stand-in as new
versions; correction and look reach it as CDLs; renders and QC for all three; the project waits at final render
approval.

**Not verified here:** your Sendai sample (I do not have it; test clips are generated), real Resolve (stand-in
only, until the probe runs on the Mac mini: multi-track OTIO import and dissolves are assumptions there), choosing
B-roll by content (needs an AI provider), audio-waveform sync for multi-camera (only recording time), smart
reframing for the short (a centre crop).

Owner rules kept: no paid service (FFmpeg, OpenCV, librosa and OpenTimelineIO are already installed); original
files only read; no new workflow stage; database changes only add; approvals and final export stay with you.
