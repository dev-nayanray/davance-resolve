# What Resolve does automatically, and what you do by hand

This page is for the person running renders. It explains which Resolve steps the
system does on its own, which ones it leaves to you, and what to press when a
render stops and asks for hand work.

## The short version

1. The Render step builds the Resolve project first: grades, title, audio and
   markers. This is called the *conform*.
2. If something in the plan cannot be done automatically, **nothing is
   rendered**. The Render step stops with the status FAILED and a list that
   starts with *"Manual steps needed in Resolve before this render:"*.
3. Open the project in Resolve and do each listed step.
4. Press **Try again** on the Render step. If the list is the same as before, the
   system takes that as your confirmation that the steps are done, and renders.
5. The finished render still waits for your approval at *Final render approval*.
   Nothing is exported or published without it.

If the list changes between attempts (for example because the plan was
changed), the new list is shown and the render stops again.

## Always by hand

These have no reliable scripting command, so they are always on the list when
the plan asks for them:

| Plan item | What you do in Resolve |
|---|---|
| Lower thirds | Edit page: add the named lower third template at the time given in the list. |
| End card (outro) | Edit page: add the named end card over the last seconds. |
| Title on a very short edit | The title is 5 s long. If the edit is shorter than 6 s, the title is not inserted; add it by hand and trim it to the edit. |
| Conversion LUT that is not in the LUT folder | Color page: apply the named LUT to the clips listed. Or put the `.cube` file into the LUT folder and press Try again. |

Creative LUT suggestions in the colour plan are only suggestions; they are not
put on the list.

## Done by hand when this Resolve did not pass the probe for it

The workstation probe tests four optional features. If one did not pass on
your Resolve version, the controller refuses it and the step goes on the list
instead, with these instructions:

| Feature | What you do in Resolve |
|---|---|
| CDL (primary grade) | Color page: for each clip, set the primary wheels from the approved colour plan (slope = Gain, offset = Lift, power = Gamma, saturation = Sat). |
| LUT | Color page: right-click the clip's first node, choose LUT, and pick the conversion LUT named in the colour plan. |
| Fusion title | Edit page: Effects > Titles > Fusion Titles, drag *Text+* to the start of the timeline on a track above the picture, and type the project name in the Inspector. |
| Audio placement | Edit page: import the cleaned WAV files from `03_Audio/processed`, place each one under its clip on a new audio track at the same position, then switch off track A1. |

The Resolve page in the dashboard shows which features passed.

## Always by hand, never touched by the system

Transitions, J/L cuts, speed ramps, windows and tracking, secondaries, the
Fairlight mix and effects. The plan writes markers on the timeline where it
wants these; the controller does not try them.

## If Resolve quits or restarts during a render

The render is marked **NEEDS_REVIEW** with a message like *"Resolve can no
longer confirm render job ... (was Resolve restarted?) ... nothing was
re-queued."* The system does not add the job again on its own, so a render
is never made twice by accident.

What to do:

1. Open Resolve and look at the Render queue.
2. If the job finished, check the file in `09_Exports`.
3. If it did not, press **Try again** on the Render step. A new version is
   rendered (for example v03); the old file is never overwritten.

A job that was added but never started can stay in Resolve's render queue.
The controller never deletes jobs; remove it in Resolve if you do not want it.

## If the controller is not connected

The Resolve page shows *"verified but not connected"* with the reason. The
usual causes are: Resolve is not running, a different Resolve version is
running than the one the probe passed on (run the probe again after every
Resolve update), or the PATH_MAP does not cover a folder the server uses.
Commands wait in the queue until the controller is back; a render that was
waiting goes to NEEDS_REVIEW rather than being guessed.
