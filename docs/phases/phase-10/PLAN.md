# Phase 10: the photo division, Agents 13–18. Plan

Branch `phase/10-photo-agents`, starting from `phase/09-agents-10-12`. The photo software is **DaVinci Resolve**, your
choice, made on 2026-12-23.

## What Resolve can do for photos (read from the installed scripting API, version 21.2)

Resolve 21 added a Photo page, and from 21.1.2 the Photo page can be scripted. I read the API definition that comes
with Resolve (`DaVinciResolveScript.pyi`, 11 Dec 2026), not a summary of it.

| Need | Resolve's scripting API | So the agent… |
|---|---|---|
| Bring photos in | `MediaPool.ImportMedia`, `CreatePhotoAlbumFromPhotos` | makes one album per project |
| RAW | Resolve develops RAW itself (Canon, Fujifilm, Nikon, Sony, iPhone ProRAW, according to Blackmagic) | asks Resolve for a developed preview (`ExportFrame`) to analyse; this computer needs no RAW reader |
| Exposure, white balance, colour | `SetCDL`, `GetNodeGraph().SetLUT`, `ApplyGradeFromDRX`, `ApplyAutoColor` | sets a measured grade per photo (Agent 15) |
| Crop, straighten, looks | `SetProperties` (crop, ratio presets, rotation, Resolve's 10 look presets) | crops for each format (Agents 15 and 17) |
| Compositing and design | a Fusion composition per photo (`ImportFusionComp`): text, shapes, masks, placing another image | builds layouts and composites as editable Fusion compositions (Agents 16 and 17) |
| Retouching effects | `AddEffect` adds a ResolveFX effect, for example Face Refinement, but **cannot set its sliders** | adds it where it is available; the fine-tuning is a manual step |
| Versions | `AddVersion`, `LoadVersionByName` | keeps each revision as a version, so earlier ones stay |
| Export | Deliver: JPEG, PNG, TIFF, HEIC (macOS); 8 or 16 bit; alpha; size; resolution; metadata | exports only what you approved |

Three limits, which I report plainly rather than work around:

1. **Layered files.** Resolve does not save layered files (no PSD). Your edits stay editable *in Resolve*, as nodes,
   Fusion compositions and versions; the delivered files are flat. The plan's "layers stay editable" is therefore
   checked as "every edit can still be opened and changed in Resolve".
2. **ICC profiles.** The export settings have no ICC option, and colour comes from the project's colour management.
   Agent 18 reads each exported file and reports whether a profile is embedded. It never claims one that is not
   there.
3. **Resolve Studio.** External scripting needs Studio. The free Resolve 21.2 installed on this PC cannot be driven
   by the controller. As in Phase 4, the real check runs on the Mac mini; here, a strict stand-in that accepts only
   the published photo methods is used.

## The photo pipeline

It is a second list of steps in the **same** workflow engine, chosen when a project's type is `photo`. Every control
you already have therefore works for photos too: AUTO / MANUAL / HYBRID / CUSTOM, approvals, the work-by-hand lock,
Try again, Start again from a step, versions and compare. The 24 video steps do not change.

As built (the steps are numbered 101–112 so they never collide with the 24 video steps). The first draft had a
separate album step and a separate analysis step; both are now part of the intake, because the intake must measure
every photo before the plan can say what each one needs, and the album is made by the engine when a step first
needs Resolve.

| Step | Who | What |
|---|---|---|
| 101 Intake and plan | Agent 13 | fingerprints every original (SHA-256), reads metadata, measures sharpness, exposure, white balance, noise, faces (when a detector is available) and duplicates; plan per photo: keep, check or reject, and what each needs |
| 102 Rights | Agent 8 (existing) | the same licence check as for video |
| 103 Plan approval | **you** | gate (in AUTO it passes on its own only when no photo needs a look) |
| 104 Colour | Agent 15 | measured exposure and white balance, a look, a crop; a series (same camera, same hour) is matched |
| 105 Retouching | Agent 14 | portraits only; natural and limited, with a texture check; the rest is a manual step |
| 106 Compositing | Agent 16 | only what you chose: background (remove, white, a colour, another of your photos) and areas to fill, as separate layers and a Fusion composition |
| 107 Design | Agent 17 | the formats you chose, with your text only |
| 108 Edit approval | **you** | gate: colour, retouching, compositing and design together, with a preview after each step |
| 109 Export | controller | exports the approved versions to 09_Exports/photos/<version>; never overwrites |
| 110 QC | Agent 18 | format, bit depth, size, ICC, matches the approved preview, retouching texture, matte, **originals unchanged** |
| 111 Final approval | **you** | gate; never given automatically, in any mode |
| 112 Delivery | — | a ZIP with a manifest, made and downloadable only after your final approval |

Nothing is generated or invented: no AI image generation, no stock, no made-up text. Agent 17 uses your words, your
logo and your photos only.

## How it is tested

- Unit tests per agent, each on images with known faults (blur, under-exposure, colour cast, noise, a duplicate,
  an over-smoothed face) where the right answer is known.
- The stand-in Resolve gains the photo methods, exactly as in the API definition. It refuses anything else, and it
  applies the CDL and crop to real pixels so that QC measures real files.
- Live in the browser as owner, editor and viewer, on desktop and phone: a photo project from intake to approved
  delivery, with one revision and one rejection, and an attempt to download before approval.
- Originals: SHA-256 of every original before and after the whole run.
- The full suite on SQLite and PostgreSQL; migration up / down / up.

## Accepted when

The pipeline runs from intake to approved delivery, and the originals are unchanged. Each edit can still be opened
and changed in Resolve, the stand-in shows that the commands are correct, and you can accept or reject the
retouching, colour, compositing, design, export and QC.

## Needs you (not blocking the build)

- **Real RAW photos from your cameras** (a few per camera), for the plan's own test. Until then, RAW is NOT VERIFIED.
- **The Mac mini** with Resolve Studio 21.2 or later, to run the photo probe. Until then, the real Resolve is NOT
  VERIFIED, as for video.
