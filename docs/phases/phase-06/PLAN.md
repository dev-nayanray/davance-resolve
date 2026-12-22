# Phase 6: Agents 1–3. Plan

Branch `phase/06-agents-1-3`, from Phase 5 (`e6e4a9b`). Builds on the existing agents A01 and A02, the media
engine, camera profiles (Phase 3) and research (Phase 5); nothing is removed.

Goal from the approved plan: **from brief and footage to a plan and a true shot list.** Acceptance from the plan:
the brief becomes a production plan; footage is imported and analysed; black and blurred clips are rejected;
data passes between agents. You label about 100 of your own shots good or bad, and Agent 3 is compared with your
labels.

## What exists today

- **Agent 1** (code A01, project intake) copies the brief and writes one status line. No direction, script,
  storyboard or schedule.
- **Agent 2** (code A02 at the media-scan step) reads duration, size, frame rate and audio tracks. The camera and
  its picture profile are read only later, by the colour step. Proxy files are never made.
- **Agent 3** (code A02 again, at the footage-analysis step) finds scene cuts and compares **one frame per clip**
  for duplicates. Focus, exposure, shake and motion are not measured. The best-shot score is always empty in the
  real agent, but the mock AI invents one from the file name (0.7 if the name contains "clip_a").
- The editing plan (A03) orders clips by length; it cannot avoid a black or blurred clip.

## Pieces

| # | Piece | What it does | Acceptance test |
|---|---|---|---|
| 1 | Agent 1: production plan | From the brief and the approved research: direction (goal, audience, tone, length), a script outline whose factual lines come only from approved research findings (each line names its finding), a storyboard (one panel per section, with the shots it needs), and a schedule (steps with the approvals you give). Built-in rules without an AI provider; the AI path may only rephrase and add creative lines, never new facts | a brief gives all four parts; with no approved research the script says so instead of inventing facts |
| 2 | Agent 2: camera and metadata | At the media-scan step: camera make and model, picture profile (log / HDR / Rec.709 / **unknown**, never guessed), codec, bit depth, chroma, colour primaries and transfer, timecode, recording date, rotation | each field carries where it came from; an unmarked file says "unknown" |
| 3 | Agent 2: proxies | A small H.264 proxy per video in `08_Proxy_Media` (originals only read), reused when it exists; the analysis reads the proxy | originals unchanged (fingerprint before and after); second run makes no new proxy |
| 4 | Agent 3: measured quality | From frames sampled across each clip (OpenCV): focus (sharpness), exposure (brightness and clipped highlights / shadows), black frames, shake (frame-to-frame jitter), motion, near-duplicates (several frames per clip, not one) | test clips: black, blurred, shaky, over-exposed and a good one are each named correctly |
| 5 | Replace the false best-shot score | A score from the measurements, with the reasons ("soft focus", "18 % clipped highlights"); verdict **keep / check / reject**; black and blurred clips are rejected. The mock AI no longer invents a score from file names | the score is reproducible from the measurements; the editing plan leaves out rejected clips and says why |
| 6 | Your labels | A Shots page per project: each clip with a frame, Agent 3's verdict and reasons, and your good / bad label. An agreement report compares the two (how often Agent 3 agrees with you, and the clips where it does not) | labels saved and versioned; the report counts match |
| 7 | Data between agents | Agent 2's camera data and Agent 3's verdicts reach the editing plan; Agent 1's plan reaches the editing plan | the editing plan's input carries all three |

End to end, in a real browser: a project with a good clip, a black clip, a blurred clip and a near-duplicate;
the shot list rejects the black and blurred ones and marks the duplicate; the editing plan uses only the good
clips; the owner labels the clips and sees the agreement report.

**Not verified here:** agreement with your judgement on your own footage. The thresholds start from published
rules of thumb and test clips; they can only be tuned with your ~100 labelled shots. Camera identification on
your cameras' real files (only FFmpeg-tagged test clips here).

Owner rules kept: no paid service (OpenCV and FFmpeg are already installed); original files only read; no new
workflow stage; every measured number carries its source; approvals stay with you.
