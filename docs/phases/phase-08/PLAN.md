# Phase 8: Agents 7–9. Plan

Branch `phase/08-agents-7-9`, from Phase 7 (`611a3f8`). It builds on the existing parts and removes none of them:

- the audio agent (A06), the Fusion plan agent (A05) and the thumbnail agent (A09);
- the mock renderer and the Resolve conform step (Phase 4);
- the rights report (A08);
- the edit with its three cuts (Phase 7).

Goal from the approved plan: **finished sound, voice, subtitles, thumbnails and graphics.**

Acceptance from the plan: "Clean audio, music, voice, synced subtitles, thumbnail and graphics appear in the final
video." It is tested by measuring loudness and subtitle timing, and you listen and review.

Need from the plan: a voice provider is approved, if one is used. A paid AI voice (for example ElevenLabs) is **not**
set up in this phase. It needs your approval and costs money. Your own recording costs nothing.

## What exists today

- **Agent 7** (code A06): each clip is run through one fixed chain (noise reduction, then loudness to a target), and
  one loudness number is measured.
  - There is no mix of the cut.
  - There is no music, ambient sound or effects under the edit.
  - Nothing reaches the render: the renderer uses the camera sound.
- **Agent 8**: does not exist. There are no transcripts, subtitles, translations or narration.
- **Agent 9** (code A09): three thumbnails drawn as coloured panels with text, not taken from the video.
- **Fusion plan** (code A05): template names and times only. Nothing is drawn and nothing reaches the picture.

## Pieces

| # | Piece | What it does | Acceptance test |
|---|---|---|---|
| 1 | Adaptive noise reduction | Measures each clip's background and how far the voice stands above it. A clean recording gets none; a noisy one gets more. The reduction is judged on its own and refused if it makes the voice less clear. Then loudness, corrected again if the result is more than 1 LU off | noisy clip: the voice stands out more and the background is lower; clean clip: no reduction; both within 1 LU |
| 2 | Music, ambient sound, effects | Only files the rights report has CLEARED. Music is chosen by mood (tempo and note density, measured) or named by you, or none. It dips under the voice, and the dip is measured. Ambient sound plays only in pauses of 2 s or more. Effects play at section changes, only if you ask | the cleared calm track is chosen; the dip is at least 6 dB; ambient only in pauses; an unlicensed file is not used |
| 3 | Mix of each cut | Voice, music and effects stems, then a mix at the target loudness with true peak ≤ −1 dBTP. The renderer uses this mix | each mix within 1 LU of the target; the render's loudness equals the mix's |
| 4 | Narration | Your recording in `03_Audio/voiceover`, placed in a pause in the dialogue (your own time wins). Or a free draft computer voice, marked as a draft. A paid AI voice is refused and nothing is sent | the recording sits in a pause; choosing the AI voice is refused (422) |
| 5 | Transcripts and subtitles | A transcript comes from you (SRT, WebVTT or text on the Finish page), a file next to the clip, or faster-whisper if installed. Subtitles follow the cut through the edit, with broadcast rules (42 characters, 2 lines, 1–7 s, 17 characters a second). Timing is checked against the measured voice track of the finished mix | main cut subtitles PASS the timing check; SRT and WebVTT download |
| 6 | Translation | Through the AI adapter, times kept. With the free mock provider the file is marked "mock, not a real translation" | the Japanese file is made and marked mock |
| 7 | Burned-in subtitles | For the cuts you choose (the short by default), drawn inside the safe area | the subtitle is in the short's rendered picture |
| 8 | Pronunciation list | Your words, with where each is heard in the cut, to check by ear | a word in the cut is found at its time; a word not in the cut says so |
| 9 | Titles, name captions, place cards, end card | Drawn PNGs in the safe area, contrast at least 4.5:1, timed from the edit and burned into the render. Name captions match people to their clip or camera. Place cards show coordinates. The end card credits licences that need attribution. An animated map needs your Fusion template (a manual step) | the name caption is in the rendered picture; CC-BY music is credited |
| 10 | Resolve | Graphics go on their own video track and the three stems on new audio tracks, with the camera sound track switched off. The subtitle SRT is imported by hand (a manual step) | the stand-in gets two video and four audio tracks; a second run changes nothing |
| 11 | Thumbnails from real frames | Frames from the verified render, away from graphics and cuts, scored on sharpness, exposure and colour. Three different frames, with text that meets 4.5:1 contrast, under 2 MB | three frames from the render, none under a graphic |
| 12 | Finish page | Mixes to listen to, cleaned clips, narration, subtitles (cues, timing, downloads), pronunciation, transcripts, graphics and thumbnails. Your choices: music mood or file, narration voice and script, subtitle languages, burned cuts, people, places, words, credits, thumbnail text. Owner-only "run again" for sound, graphics and thumbnails | owner, editor and viewer in Chrome; phone layout |

End to end, in a real browser, on a test project:
- **Clips**:
  - a guide talking (a Windows text-to-speech voice) with added noise;
  - a clean second angle;
  - two B-roll clips.
- **Narration**: a recording in `03_Audio/voiceover`.
- **Library**: two music tracks and an ambient file, with test licences. One effect is left without a licence.

Then:
- The editor gives a transcript and the choices.
- The owner runs the sound and the graphics again.
- I give test approvals of the audio and the rights.
- The render carries the mix, the graphics and the short's subtitles.
- The project waits at the final render approval.

The thumbnail step comes **after** the final render approval, which I may not give. So Agent 9 is run directly on
the rendered file.

**Not verified here:**
- real DaVinci Resolve (stand-in only);
- a paid AI voice (needs your approval);
- faster-whisper (not installed);
- a real translation provider;
- the Sendai sample;
- listening by ear.

Owner rules kept:
- No paid service: FFmpeg, librosa, pyloudnorm, Pillow and OpenCV are already installed.
- Original files are only read.
- No new workflow stage.
- Database changes only add: one new table, `transcripts`.
- Approvals and the final export stay with you.
