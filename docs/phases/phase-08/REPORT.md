# Phase 8: Agents 7–9. Work report

Branch `phase/08-agents-7-9`, starting from `611a3f8` (Phase 7). Date: 2026-12-23. Plan: [PLAN.md](PLAN.md).

Status: **the acceptance test passed** on generated test clips, with a free text-to-speech voice, against the
Resolve stand-in. Not done:

- **Your listening review.** This is part of the plan's test. The mixes are on the Finish page.
- **The Sendai sample.**
- **Real DaVinci Resolve.**
- **A paid AI voice.** It is not set up; it needs your approval.

## What Phase 8 had to deliver

| Plan item | Result |
|---|---|
| Adaptive noise reduction and correct loudness per clip | Done. The background level and the voice's distance above it are measured on 50 ms frames. A clean recording (35 dB or more above its background) gets no reduction; otherwise the strength is 45 − distance, from 6 to 30 dB. The reduction is judged on its own: it is refused, with the reason, if it removes the voice or makes it less clear. Loudness follows, and is corrected again if more than 1 LU off |
| Music, ambient sound and effects from cleared files | Done. Only CLEARED / CLEARED_WITH_ATTRIBUTION files from `05_Stock_Media`. Music is chosen by mood (tempo and notes a second, measured) or named by you, or "none". It dips under the voice by side-chain compression, and the dip is measured on the music stem. Ambient sound plays only in pauses of 2 s or more. Effects play at section changes when you ask. A library file without a licence is listed as "not cleared, not used" |
| Mix of each cut | Done. Voice, music and effects stems plus a 24-bit mix per cut (main, highlight, short), at the target loudness with true peak ≤ −1 dBTP. The renderer uses the mix when its length matches the cut |
| Voiceover or your recording, pronunciation list | Done. Your recording is placed in a pause (your time wins); a free draft computer voice is marked as a draft. Choosing a paid AI voice is refused by the API (422) and by the agent, and nothing is sent. The pronunciation list shows where each word is heard, to check by ear |
| Subtitles, translation and sync | Done. Transcripts come from you (Finish page: SRT, WebVTT or text), a file beside the clip, or faster-whisper (installed after your approval, see the addendum). Subtitles follow the cut through the edit, with broadcast rules. Timing is checked per cue against the voice track of the finished mix. SRT and WebVTT downloads. Translation goes through the AI adapter; with the mock it is marked "not a real translation". Subtitles are burned into the cuts you choose (the short by default) |
| Thumbnails from real frames | Done. Frames come from the verified render: away from graphics, at least 0.6 s from cuts, and scored on sharpness, exposure and colour. Three different frames, with text in the calmer of the top and bottom bands; a panel is added when contrast is below 4.5:1. Each is JPEG ≤ 2 MB |
| Titles, lower thirds, maps and effects | Done, with one part left to you:<ul><li>Drawn title, name captions (people matched to their clip or camera), place cards with coordinates, and an end card with your credits and licence attributions.</li><li>Placed in the safe area, contrast ≥ 4.5:1, burned into the render.</li><li>In Resolve: on their own video track (stand-in).</li><li>**An animated map is not drawn.** It needs your Fusion template, and the page gives the time to put it in.</li></ul> |

## Acceptance test

The setup:
- **Stack**: the real backend, worker and frontend, in Chrome.
- **Database**: PostgreSQL, a copy of the Phase 7 scratch database, upgraded.
- **Providers**: `LLM_PROVIDER=mock`, `RENDER_MODE=mock`.
- **Clips**:
  - the guide talking, a Windows text-to-speech voice with white noise added (camera A);
  - the same voice clean (camera B);
  - two B-roll test patterns.
- **Narration**: a recording in `03_Audio/voiceover` (text-to-speech).
- **Library**:
  - two music tracks (68 and 150 beats a minute), licensed CC-BY-4.0 for the test;
  - harbour ambience (CC0);
  - an effect left **without** a licence.

| Check | Result | Evidence |
|---|---|---|
| Noisy guide clip: 20 dB reduction. The voice went from 25.0 to 30.3 dB above the background, and the background from −40.5 to −45.9 dBFS | PASS | [finish log](logs/live8-finish.log) |
| Clean clip (75 dB above its background): no reduction, with the reason | PASS | [finish log](logs/live8-finish.log), [screenshot](screenshots/p8-04-clips-cleaned.png) |
| Every clip within 1 LU of its target | PASS | [finish log](logs/live8-finish.log) |
| Mixes on a −15 LUFS target: main −15.18, short −15.15, highlight −15.30, true peak −1.51 dBTP | PASS | [finish log](logs/live8-finish.log), [screenshot](screenshots/p8-03-mixes.png) |
| Calm mood: the 68-bpm cleared track was chosen. It dips 15.0 dB under the voice in the main cut (13.3 in the short, 12.7 in the highlight) | PASS | [finish log](logs/live8-finish.log) |
| Ambient sound only in a pause; the unlicensed effect not used | PASS | [finish log](logs/live8-finish.log) |
| Narration recording placed in a pause in the dialogue (24.75 s, 5.1 s long), with its own subtitles from the script | PASS | [finish log](logs/live8-finish.log) |
| Editor gave the guide's transcript and the choices (calm, narration script, Japanese, a person, a place, words, credits) on the Finish page | PASS | [browser log](logs/live8-browser.log), [screenshot](screenshots/p8-02-choices.png) |
| Only three voice choices offered, none paid. The API refuses `ai_voice` even for the owner (422) and a viewer's change (403). The editor sees no "run again" | PASS | [browser log](logs/live8-browser.log) |
| Main cut subtitles: 5 cues, timing **PASS** (5 of 5 in sync, median offset 0.0 s) | PASS | [finish log](logs/live8-finish.log), [screenshot](screenshots/p8-05-subtitles.png) |
| Short subtitles: timing **WARN** (3 of 5 in sync); see below. **With speech recognition: PASS, 12 of 12** (addendum) | WARN, then PASS | [screenshot](screenshots/p8-07-phone.png) |
| Japanese subtitle file made and marked as a mock translation | PASS | [finish log](logs/live8-finish.log) |
| Pronunciation list: "quay" heard at 27.05 s. "Matsushima" listed as not heard, because the main cut does not use that sentence | PASS | [finish log](logs/live8-finish.log) |
| Graphics: title, name caption (Aiko Sato — Harbour guide), place card (Matsushima Bay with coordinates), and end card with "calm_theme.wav — CC-BY-4.0" credited | PASS | [finish log](logs/live8-finish.log), [screenshot](screenshots/p8-06-graphics.png) |
| Render (test approvals of the audio and rights only): its loudness is the mix's (−15.05 vs −15.18 LUFS) | PASS | [finish log](logs/live8-finish.log) |
| The name caption is in the rendered frame, and the short's subtitle is burned into its frame | PASS | [frame](screenshots/p8-08-render-lower-third.png), [frame](screenshots/p8-09-render-short-subtitle.png) |
| The project waits at the final render approval. **Not approved** | PASS | [finish log](logs/live8-finish.log) |
| Thumbnails (Agent 9 run directly on the render, see below): three frames at 31.2, 25.8 and 16.1 s, none under a graphic. Text panel added (contrast 14–15:1). 87–212 KB | PASS | [finish log](logs/live8-finish.log), [thumbnail](screenshots/p8-10-thumbnail-v1.jpg) |
| Finish page: loudness and dips shown; cues listed; SRT downloads; graphics load; fits a phone (390 px) | PASS | [final look](logs/live8-final-look.log), [phone](screenshots/p8-07-phone.png) |
| No console errors or failed requests in the browser | PASS | browser logs |
| Migration 0012 on PostgreSQL: up, down, up. The Phase 7 database copy upgraded with its 60 projects and 726 tasks kept | PASS | [migration](logs/migration_postgres.log) |
| Full suite on SQLite: 616 passed; ruff clean | PASS | [log](logs/pytest_sqlite_full.log), [ruff](logs/ruff.log) |
| Full suite on PostgreSQL (CI style): 9 PostgreSQL tests passed; the rest 616 passed | PASS | [PostgreSQL tests](logs/pytest_postgres_marked.log), [full run](logs/pytest_postgres_full.log) |
| Frontend lint, type-check, production build (the Finish route is built) | PASS | [build](logs/frontend_build.log) |
| The dashboard test, tightened after the full runs (the mix comes first on the audio approval): 17 passed on SQLite and on PostgreSQL; with `test_phase8.py`, 35 passed | PASS | [SQLite](logs/pytest_sqlite_dashboard_phase8_final.log), [PostgreSQL](logs/pytest_postgres_dashboard_final.log) |

**Why Agent 9 was run directly.** Its step comes after the final render approval, and I do not give that
approval. So I ran Agent 9 on the rendered main video with the project's edit and graphics. This is the same code
the step runs. Choosing the thumbnails through the workflow is covered by the tests, not by this live run.

**The short's subtitle timing (WARN).** The guide's transcript was given as plain text, without times. Text is
spread over the measured sound by length, which is an estimate. In the short, two sentences landed where the voice
pauses, and the check flagged them (17 % and 26 % of the cue has sound under it).

The check did its job. To get every cue right:
- give the transcript as SRT or WebVTT (with times); or
- approve installing faster-whisper (free, about 1 GB of model files), which gives word times.

**Every approval in the test was a test approval.** They were given with the test owner account, in the throwaway
database only: the editing plan, the colour, the audio (twice, before and after a rerun) and the final rights.
The final render was not approved. Your projects were not touched.

New tests: `test_phase8.py` (18):
- sound found on frames;
- noise reduction by recording (a forced reduction is either kept or refused, never both);
- library clearance and mood;
- the mix (dip, ambient only in pauses, loudness);
- narration placement and your time;
- SRT, WebVTT and text transcripts;
- subtitles through the cut and the rules;
- timing against the sound, including speech without pauses;
- the mock translation;
- graphics, safe area and contrast;
- thumbnails from frames away from graphics;
- end to end, the audio step to the render (the mix's loudness and the name caption in the rendered frame);
- the Finish API by role, with the AI voice refused;
- the AI voice sending nothing;
- Resolve tracks for graphics and stems, twice without change;
- the pronunciation list;
- a missing transcript as a warning only when subtitles were asked for;
- burned subtitles inside the frame.

## Tests changed (intent kept)

- `test_resolve_conform.py`: the test's stand-in for `build_conform_plan` takes the new `kind` argument (which cut
  the conform is for). Only the signature changed. The test still checks that missing audio is reported.
- `test_api_routes.py`: the five new Finish routes are in the smoke lists. A test cut name (`kind=main`) was added
  for the subtitle download route.
- `test_dashboard_api.py`: the audio approval preview is now checked to start with a cut's mix, with its loudness.

## Found and fixed during this phase

- **AUTO mode stopped at the audio approval for a message, not a problem.** "No transcript, so no subtitles" was a
  warning, and any warning holds AUTO for your look. `test_owner_control.py` caught it.
  - It is now a note (shown on the Finish page) unless you asked for subtitles.
  - When you did ask, it stays a warning and still stops AUTO.
- **Subtitle timing showed a false −0.5 s offset.** This happened for a cue that starts while speech runs on
  without a pause. The live run showed it on every cue. Such a cue now counts as in sync when sound covers it, and
  the row says "within speech". A test covers both cases.
- **Burned subtitles were wider than the 9:16 frame.** Seen by eye on the rendered short; the pixel check had
  passed. Every line is now measured as drawn: the font gets smaller (down to 70 %), then the text is wrapped again.
  A test checks the drawn pixels against the 5 % margins at three frame sizes.
- **The audio step called a clean recording's skipped reduction "removed the recording itself".** It now warns
  only when a reduction was tried and refused, with the real reason.
- **Direct calls without a project folder wrote into the current folder.** The graphics agent and the finish step
  now use the system's temporary folder. A test run had left three title images in `backend/`; they were removed.
- Earlier in the phase:
  - FFmpeg's noise reduction with "track noise" removed almost nothing (−34.0 → −34.5 dB); the measured floor is
    now given to it instead (−34 → −50 dB).
  - Noise reduction was judged together with loudness, which blamed it for the compression.
  - The music dip was too strong (21.7 dB).
  - The installed OpenCV has no face finder, so faces are optional in the thumbnail score.

## What changed

- **Backend, new**:
  - `app/media/activity.py`;
  - `app/sound/` (library, mix, finish);
  - `app/voice/` (transcripts, subtitles, narration, translate, stored transcripts);
  - `app/graphics/` (cards, plan, thumbnails);
  - `app/routers/finish.py`;
  - migration `0012_transcripts`.
- **Backend, changed**:
  - `a05_real.py` (graphics), `a06_real.py` (mixes, subtitles, narration), `a09_real.py` (frames from the render);
  - `app/media/audio_cleanup.py` (adaptive);
  - `app/render/` (the mix and overlays into the render);
  - `app/resolve/conform.py` (graphics track, stems, SRT manual step);
  - `app/media/preview.py` (mixes first on the audio approval);
  - the mock AI (translation);
  - the agent catalogue.
- **Resolve controller**: `place_graphics` and `place_mix` commands. Each reuses its own track on a second run;
  `place_mix` switches the camera sound track off.
- **Frontend**: `app/projects/[id]/finish` (Sound, Subtitles & Graphics), with a link on the project page.
- **Agent catalogue**:
  - VERIFIED, each naming its test: Noise Reduction, Music Selection, Ambient Sound, Audio Mixing, Subtitle
    Generation, Pronunciation Review, Caption Synchronization, Thumbnail Design, Visual Composition, Typography,
    Motion Graphics.
  - PARTIAL: AI Voiceover, Speech Recognition, Translation, Fusion, Map Animation.
  - DONE: Sound Effects.
  - Not started: Voice Enhancement, Branding, VFX.

## Known limits

- **A file licensed after the start is still listed as "not cleared" by the audio step.** The audio step reads the
  rights report made at intake. The final rights review checks the current licences. To use the file, run the steps
  again from rights intake.
- **The final rights review blocks the render while any project file is PENDING, even one that is not used.** This
  is unchanged from before. In the test, the unlicensed effect stopped the render until its licence evidence was
  given. I kept it, because loosening a rights gate is your decision.
- The name caption and the place card can be on screen at the same time, in different corners.
- Thumbnail text is always left-aligned in the top or bottom band. It does not move to a calmer left or right side (in the test it sat on the busy side, made readable by its panel).
- Plain-text transcripts are placed by an estimate (see the short above).

## Not verified (honest list)

- **Listening by ear**, as the plan asks: please play the three mixes on the Finish page.
- **The Sendai sample**: footage not available to me.
- **Real DaVinci Resolve**: the graphics track, the stem tracks, switching the camera sound off, and importing the
  SRT were tested against the stand-in only.
- **A paid AI voice**: not set up (needs your approval).
- **faster-whisper** on CI: the extra is not installed there, so its test skips. It is tested on this machine (addendum).
- **A real translation provider**: only the mock was used.
- **Your own recordings**: noise reduction and the music dip were tuned on a text-to-speech voice and generated
  noise and music.
- The Docker stack with the changes (database not backed up yet), and GitHub CI (billing lock).

## Rollback

1. `alembic downgrade 0011_edit_changes` drops `transcripts`. The transcripts you gave are lost.
2. Check out `phase/07-agents-4-6`.

The mixes, subtitles, graphics and thumbnails in `06_AI_Assets` and `10_Thumbnails` can be deleted. Nothing else
depends on them.

## Next phase

Phase 9, Agents 10–12.

## Decisions needed from you

1. Listen to the mixes on the Finish page: is the music level, the dip and the cleaning right?
2. A paid AI voice (for example ElevenLabs): yes or no, and the monthly limit. Until then, your recording or the
   free draft voice is used.
3. ~~May I install faster-whisper?~~ You said yes; done (addendum).
4. A real translation provider: it comes with the AI provider decision from Phase 5.

## Addendum: speech recognition, after your approval (2026-12-23)

You approved installing faster-whisper. It runs on this computer, is free, and sends nothing anywhere.

**What changed**
- **Install and model:**
  - `pip install .[transcription]` installs faster-whisper. It was installed in the test environment.
  - The model is the new setting `WHISPER_MODEL` (default `small`). It is downloaded once, about 480 MB (650 MB
    on disk with its files), into the shared Hugging Face cache, and loaded once per process.
  - The audio is decoded with FFmpeg: faster-whisper's own decoder failed with the installed PyAV 19.
- **Your words, accurate times.** When you give plain text, **your words are kept** and each sentence takes the
  times of the words speech recognition heard. Recognition alone wrote "Matsuzima" and "200" for "Matsushima" and
  "two hundred". If any sentence cannot be matched to heard words, the whole transcript falls back to the estimate.
  A recording with no transcript is transcribed by recognition itself.
- **Only where speech was found.** Recognition runs only on A-roll sound and narration. B-roll and library sound
  are never sent to it, because on noise or music it invents words. A test checks this.
- **Tests stay predictable.** Recognition is switched off in tests unless a test is marked `whisper`, so results do
  not depend on whether the extra is installed.

**Results**
- On the same live project, with the sound step run again:

  | Cut | Subtitle timing |
  |---|---|
  | Main | PASS, 8 of 8 in sync |
  | Short | PASS, 12 of 12 (was WARN, 3 of 5) |
  | Highlight | PASS, 10 of 10 |

- The two B-roll clips were not transcribed.
- The render's loudness still matches the mix: −15.05 vs −15.18 LUFS.
- The final render approval was again left to you. Logs: [rerun](logs/live8-rerun-whisper.log),
  [finish](logs/live8-finish-whisper.log).
- New tests:
  - your words matched to heard words (misheard name, digits, an unspoken sentence counted as missing);
  - on a real computer voice with a 2.5 s pause, the second sentence starts within 0.3 s of where its sound starts;
  - B-roll is never sent to recognition (in the end-to-end test).
- Full suites:
  - SQLite: 618 passed ([log](logs/pytest_sqlite_full_whisper.log)). The catalogue file was run again after the Speech Recognition entry changed: 45 passed ([log](logs/pytest_catalog_whisper.log)).
  - PostgreSQL: 9 + 619 passed ([PostgreSQL tests](logs/pytest_postgres_marked_whisper.log), [full run](logs/pytest_postgres_full_whisper.log)).
  - The `whisper` test on its own: [log](logs/pytest_whisper_marked.log). Ruff clean.

**Seen in the live run: a sentence subtitled twice.** In the main cut, "In winter the water is very clear." appears
twice. The cause is my test clips. The second angle carries a recording time 2 s later, but its sound is the same
recording, not shifted. So the edit, which joins angles by recording time, used the same sentence twice.

With real cameras the sound is shifted too, so this should not happen. But angles are joined by camera clocks, not
by sound (a Phase 7 limit). **A camera whose clock is off by a few seconds would repeat or skip words at an angle
change.** Joining angles by their sound would fix that, but it is not built.

The catalogue now lists Speech Recognition as VERIFIED, naming its test. That test skips where the extra is not
installed.

The Docker image does not include the extra, so a Docker worker has no speech recognition. I left Docker
unchanged, because its database is not backed up. Setup steps: `docs/DEPLOYMENT_GUIDE.md`, section 5b.
