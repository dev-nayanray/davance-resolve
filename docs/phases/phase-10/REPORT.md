# Phase 10: the photo agents 13–18. Work report

Branch `phase/10-photo-agents`, starting from `8e1ee6b` (Phase 9). Date: 2026-12-23. Plan: [PLAN.md](PLAN.md).
Photo software: **DaVinci Resolve** (your choice).

Status: **the acceptance test passed** in a real browser with generated test photos, through the local engine and,
for the Resolve commands, the strict stand-in. Every approval in it is a **test approval in a throwaway database**.
Your own 16 photos were also run through every step on this PC. They were only read, never changed: all 16 have the
same SHA-256 and modified time as before Phase 10 began. Nothing made from them is in the repository.

Not done, and why:

- **Real Resolve.** The free Resolve 21.2.2 on this PC refuses outside scripts. Every way in was tried (see
  [logs/resolve_free_on_this_pc.log](logs/resolve_free_on_this_pc.log)). The Resolve side is proven against a strict
  stand-in that accepts only the published photo methods. The real check needs Resolve Studio on the Mac mini.
- **RAW.** No RAW files yet. The local engine refuses RAW, with the reason, and leaves it to Resolve. RAW is NOT
  VERIFIED.
- **Faces.** OpenCV 5 dropped the old face finder; the free replacement model (YuNet) is used when installed and
  `PHOTO_FACE_MODEL` points to it. You approved the download (decision 17, follow-up below). Without the model, faces
  are "not measured" and you mark a portrait yourself to have it retouched.

## What Phase 10 had to deliver

| Plan item | Result |
|---|---|
| A photo pipeline in the same workflow engine | Done. A project of type **photo** gets its own 12 steps (101–112). All your existing controls work for them: AUTO / MANUAL / HYBRID / CUSTOM, the approvals, Try again, Start again from a step, versions. The 24 video steps are unchanged, and the two lists never mix (tested both ways). |
| Agent 13: intake and plan | Done.<ul><li>Fingerprints every original (SHA-256) and checks it against the registered one.</li><li>Reads camera, lens, settings and date from the file.</li><li>Measures sharpness, exposure, white balance, noise and near-duplicates.</li><li>Plan per photo: keep, check or reject, with the reason and what it needs.</li><li>Groups photos into series (same camera, same hour).</li></ul> |
| Agent 15: colour | Done.<ul><li>Exposure and white balance are set from the measurements, in real light stops and as direct channel gains.</li><li>A series is matched, using its median.</li><li>Looks and crops as you choose. Noise reduction is a manual step.</li></ul> |
| Agent 14: retouching | Done, limited on purpose. Portraits only, natural strength, with a **texture check**: if too much skin texture is lost, it lowers the strength itself. Blemishes, eyes and hair, and portrait lighting are manual steps. |
| Agent 16: compositing | Done, only when you ask.<ul><li>Background: remove, white, a colour, or another of your photos. The cut-out matte is saved as its own layer.</li><li>Marked areas are filled.</li><li>Every layer stays a separate file, joined by a Fusion composition.</li></ul> |
| Agent 17: design | Done. The formats you choose (7 sizes, from Instagram to an A4 poster), with your text only. The text is checked against the safe area. |
| Agent 18: export and QC | Done.<ul><li>Exports only what you approved, to a new folder per version; it never overwrites.</li><li>QC checks format, bit depth, size, the sRGB profile, the match with the approved preview (colour, sharpness, noise), the retouching texture, the matte, and that **the originals are unchanged**.</li></ul> |
| Your control | Done. A new **Photos** page:<ul><li>every photo with its measurements, problems and a preview after each step;</li><li>your choices, for one photo or for all;</li><li>the three decisions (plan, edit, final), with revision and reject;</li><li>the exports, QC and delivery.</li></ul>Editors make choices; only you decide. The final approval is never given automatically, in any mode. Exported files are locked to everyone but you until then, and the delivery ZIP exists only after it. |
| Resolve | Built and tested against the stand-in. One album per project, and each revision is kept as a Resolve version ("davance-v1-color", "-retouch", ...). The edits are applied as CDL, crop, look, Face Refinement and Fusion compositions, then exported through Resolve's photo render. In Resolve, everything stays editable as versions, nodes and compositions. |

## Acceptance test

The setup:
- **Stack**: the real backend, worker and frontend (`next start`), in Chrome.
- **Database**: PostgreSQL `p10_live`, a copy of the Phase 9 scratch database, upgraded to 0014.
- **Providers**: `LLM_PROVIDER=mock`, local photo engine.
- **Port**: your Docker stack holds port 8000, so the scratch backend ran on **8010**. Docker was not touched.

The project was made the way a person makes it: create a photo project, point it at a folder, set the licences.
The photos are 6 **generated** pictures, each with a known fault or none: good, blurred, dark, warm cast, a
portrait and a scene with an object to remove. Script: `live10.py` (in the scratch folder). Logs:
[logs/live10_setup.log](logs/live10_setup.log), [logs/live10_browser.log](logs/live10_browser.log), and the four
earlier runs (`*_first` to `*_fourth`), kept to show the faults they found.

Final run: **27 checks, all passed, no browser errors**:

1. **The owner opens Photos from the project page.** The plan waits for the owner. The blurred photo is marked
   reject ("blurred (sharpest part 1.2 < 12.0)"). Every preview shows. The delivery ZIP is locked.
2. **The editor makes choices.** Colour "neutral" and crop 4:5 for the warm photo; Instagram square and the text
   "Spring" for all; an area to remove on the object photo. The editor has no decision buttons. An invalid crop
   is refused with the reason.
3. **The owner asks for a revision of the plan, then approves it.** The edit then waits.
   - The warm photo's colour preview is cropped 4:5, with "white balance: 100 % of the way to neutral (a warm cast;
     your choice)".
   - The Instagram design was made.
   - The marked area is filled.
   - [screenshots/p10-03a-cast-original.png](screenshots/p10-03a-cast-original.png),
     [p10-03b-cast-colour.png](screenshots/p10-03b-cast-colour.png),
     [p10-03c-object-filled.png](screenshots/p10-03c-object-filled.png)
4. **The owner approves the edit.** The export and QC run. QC: PASS, 10 files, originals unchanged. For the viewer,
   the exported files are locked and the ZIP is refused (409). For the owner, the ZIP does not exist yet.
5. **The owner rejects the final files, with a reason.** The ZIP stays locked. The owner restarts the export.
6. **The owner gives the final approval** (TEST, throwaway database). The ZIP unlocks: 12 files with a manifest and
   the designs. The rejected photo is not in it.
7. **The viewer** sees everything but has no change or decision buttons. The viewer can download the approved ZIP.
8. **On a phone** (390 px): no sideways scrolling, every image shows, and no word is broken inside a table cell.
9. **The originals**: all 6 have the same SHA-256 as before.

Screenshots (generated photos only):
- [p10-01-plan-waiting.png](screenshots/p10-01-plan-waiting.png)
- [p10-02-editor-choices.png](screenshots/p10-02-editor-choices.png)
- [p10-03-edit-waiting.png](screenshots/p10-03-edit-waiting.png)
- [p10-04-final-waiting.png](screenshots/p10-04-final-waiting.png)
- [p10-05-delivered.png](screenshots/p10-05-delivered.png)
- [p10-06-viewer.png](screenshots/p10-06-viewer.png)
- [p10-07-phone.png](screenshots/p10-07-phone.png)

### Your own photos (on this PC only)

Your 16 photos in the folder you gave went through every step with the local engine. The script opened them for
reading only, and everything it made went to a scratch folder.

| Step | Result |
|---|---|
| Intake | 16 measured: 15 keep, 1 check, 0 reject |
| Colour | 8 corrected, 8 kept as shot |
| Retouching | none: faces are not measured without the model (decision 17), and no portrait was marked |
| Design | 16 Instagram portrait designs |
| Export | 16 photos and 16 designs, JPEG with an sRGB profile |
| QC | **32 of 32 pass** (after one fix, see "Found and fixed") |
| Originals | **16 of 16 unchanged** (SHA-256 and modified time, compared with the list taken before Phase 10 began); no file added to the folder |

No file name, picture, screenshot or measurement of your photos is in the repository.

## Tests

| Check | Result | Log |
|---|---|---|
| Phase 10 tests (`test_phase10.py`: verdicts, choices, colour and series, retouching texture, layers, filled areas, designs, sRGB, QC, the one-pixel QC case, the whole flow through the API, AUTO never gives the final approval) | 14 passed | in the full runs below |
| Resolve commands against the strict stand-in (`test_photo_resolve.py`: the full pipeline as Resolve commands, refusal when the photo feature is not tested, no overwrite, comp copies) | 4 passed | in the full runs below |
| Full suite on SQLite | **721 passed**, 0 failed (the 9 PostgreSQL-only tests are deselected) | [pytest_sqlite_full.log](logs/pytest_sqlite_full.log) |
| Full suite on PostgreSQL (`p10_test`, built by `alembic upgrade head`), PostgreSQL-only tests included | **730 passed**, 0 failed | [pytest_postgres_full.log](logs/pytest_postgres_full.log), [pg_ci_alembic.log](logs/pg_ci_alembic.log) |
| Migration 0014 on PostgreSQL: up, down, up | passed | [migration_0014_up_down_up.log](logs/migration_0014_up_down_up.log) |
| Ruff (backend and controller) | clean | [ruff.log](logs/ruff.log) |
| TypeScript, ESLint, production build (frontend) | 0 errors, build succeeded | [frontend_checks.log](logs/frontend_checks.log), [frontend_build.log](logs/frontend_build.log) |

Earlier runs, kept as logs:
- **The first full SQLite run had 3 failures**
  ([pytest_sqlite_full_first.log](logs/pytest_sqlite_full_first.log)). All three were completeness checks that now
  see the photo steps and routes; see the next section. That run also left out `-m "not postgres"`, so the 9
  PostgreSQL-only tests stopped with "TEST_DATABASE_URL must point to PostgreSQL". They are not failures of the
  product.
- **The first PostgreSQL run had 2 failures** ([pytest_postgres_full_first.log](logs/pytest_postgres_full_first.log)).
  Both were "pg_dump and pg_restore are required": the PostgreSQL tools were not on this shell's PATH. With them on
  PATH, both pass.

Both final runs above were made after every fix in this report, the QC fix included. The browser acceptance run came
just before the QC fix. It passed QC either way, and the fix changes only how QC measures.

## Tests changed (intent kept)

- `test_workflow_integrity.py`: 24 video steps plus 12 photo steps; 7 video gates plus 3 photo gates.
- `test_agent_catalog.py`: the legacy agent list includes Agents 13–18.
- `test_resolve_controller.py`: the probe test now runs the photo feature check, on a generated JPEG, so every
  feature is still checked.
- `test_api_routes.py`: the six Photos routes were added to the route lists.
- `test_owner_control.py`: "every gate is owner-only or a creative gate" now includes the photo plan and edit gates.
  The final photo approval is owner-only.
- `test_production_integration.py`: "every step ran" now means every step **of the video pipeline**. It also checks
  that no photo step ran on a video project.

## Found and fixed during this phase

- **Measurements that were wrong on real photos** (found on generated photos and checked on yours):
  - A dark photo read as "soft": sharpness is now measured at a standard contrast.
  - A false green-yellow cast: the white balance now uses the picture's own mid-tones.
  - Noise was under-measured on a downscaled picture: it is now measured on a full-resolution crop.
- **The colour correction fell short.** A −23 % cast only reached −19 %, because the gains were gamma-converted
  twice. Exposure was also under-corrected (an encoded ratio was used, not light stops). Both now land on target,
  and the tests check it.
- **A photo matching several others** was marked a duplicate of the last one; it now keeps the first.
- **QC called good exports soft** (found on your photos): 3 of 32 were flagged at 0.58× the approved preview's
  sharpness. The cause was a rounding difference of one pixel (577 against 578 wide). The export was resampled to
  match, and that blurred it. Sharpness and noise are now measured on each picture as it is. A new test fails on the
  old code (0.72) and passes now, and a really softer export is still caught. Your photos then passed 32 of 32.
- **"Start again from a step" refused the photo steps** (it allowed steps 1–24 only). It now accepts the steps of
  the project's own pipeline, and refuses a photo step on a video project.
- **File links broke on paths with spaces or "&"**: they are now encoded.
- **The previews could not show in the page**, because a plain image link cannot carry the login. The page now
  gets the same short-lived signed links the other pages use. They are given only for files the person may see.
- **Found by looking at the screenshots:**
  - On a phone, the change history (settings shown as raw JSON) made the page scroll sideways. It now reads
    "format: jpeg, quality: 92, …" and wraps.
  - Short table cells broke words ("succ/eed/ed"). The phone check now looks for exactly that.
- **In the test script, not the product:** images below the fold load only when scrolled to (lazy loading). The
  check now scrolls, as a person would. A second project with the same name was correctly refused, so each run uses
  its own name.

## What changed

New:
- `app/photo/`:
  - `analysis.py`: the measurements;
  - `recipe.py`: the edit recipe and the local renderer;
  - `choices.py`: your choices;
  - `fusion.py`: Fusion compositions;
  - `engine.py`: the local engine and Resolve engine;
  - `design.py`, `qc.py`;
  - `runner.py`: export and delivery.
- `app/agents/photo_agents.py`: Agents 13–18.
- `app/routers/photos.py`: the Photos API.
- `alembic/versions/0014_photo_pipeline.py`: one new table (`photo_choices`) and three approval types. Nothing
  existing is changed.
- Frontend: `app/projects/[id]/photos/page.tsx`.
- Tests: `test_phase10.py`, `test_photo_resolve.py`.

Changed:
- Workflow:
  - the photo steps (`stages.py`, `machine.py`, `modes.py`, `execution.py`);
  - the input builder;
  - the restart check (`projects.py`).
- The catalog: Agents 13–18 with honest sub-agent statuses (PARTIAL or NOT STARTED where true). Permissions.
- Resolve controller:
  - five photo commands (`adapter.py`, `paths.py`, `client.py`);
  - the stand-in (`fake_resolve.py`), with the published photo API only;
  - the probe gains a photo check (`verify_api.py --test-photo`).
- Frontend:
  - new API calls (`api.ts`) and step names 101–112 (`workflow.ts`);
  - a photo project shows Photos, Assets & Rights and Workspace;
  - "Photos" is a project type on the New Project page.

## Known limits

- **Resolve can't do everything by script**, and each gap is a manual step shown on the page:
  - Face Refinement can be added but its sliders cannot be set;
  - Patch Replacer positions cannot be set;
  - designs are exported by hand in Resolve.
- **No layered files.** Resolve saves no PSD. The layers stay separate files joined by a Fusion composition, and
  remain editable in Resolve.
- **ICC from Resolve**: the photo render has no ICC setting. QC reads each file and reports what is really embedded.
- **Retouching is deliberately light**, with no AI generation of any kind.
- **Noise reduction** is a manual step: there is no local denoise.

## Not verified (honest list)

- **The real Resolve photo API**: the free edition here refuses outside scripts. It needs Studio 21.2 or later on the
  Mac mini (decision 4). Proven only against the stand-in, so the following are still assumptions:
  - **Crop edges**: they are given as pixels cut from each edge of the upright picture;
  - **Export file order**: exported files are matched to photos by the album's sorted order;
  - **Fusion compositions in Resolve**: written to Resolve's format, but not yet loaded by a real Resolve.
- **RAW**: no RAW files yet (decision 16).
- **Faces**: checked on your 16 photos on this PC only (see the follow-up); not yet on the Mac mini or in Docker,
  where the model must be installed and `PHOTO_FACE_MODEL` set.
- **The Docker stack** with these changes: not started (its database is not backed up). It was running during this
  phase and was not touched.
- **GitHub CI**: billing lock.

## Rollback

1. `alembic downgrade 0013_package_changes` drops `photo_choices`. Your photo choices are lost; nothing else is
   affected.
2. Check out `phase/09-agents-10-12`.

## Next phase

Phase 11, integration.

## Decisions needed from you

1. (Decision 4) Run the Resolve probe on the Mac mini with Studio 21.2 or later, now with `--test-photo <a photo>`.
   This is the real check of everything above.
2. (Decision 16) A few RAW files from each of your cameras, for the RAW check.
3. ~~(Decision 17) The YuNet face model~~: approved and installed on this PC (follow-up below). Install it on the Mac
   mini too and set `PHOTO_FACE_MODEL` (see `.env.example`).
4. Resolve is still open on this PC (I started it for the probe). You can close it.

## Follow-up: the face model (decision 17, approved)

You said "download if need anything", so:

- **Downloaded** OpenCV's YuNet face model `face_detection_yunet_2023mar.onnx` (MIT licence, 232,589 bytes) from the
  opencv_zoo repository into a folder outside the repository. Its SHA-256 `8f2383e4…2552fa4` matches the checksum the
  repository publishes. It is not committed; `.env.example` says where to get it and how to set `PHOTO_FACE_MODEL`.
- **Your 16 photos with the model, on this PC, read-only:** one face found in 15 photos (confidence 0.92 to 0.95),
  none in the remaining photo. Retouching then ran on the 15 portraits without you marking them. Export: 16 photos and
  16 designs; QC 32/32 pass; originals 16/16 unchanged (SHA-256 and modified time); no new files in their folder.
  Nothing of them is committed.
- **Found and fixed:** `test_intake_fingerprints_measures_and_never_touches_originals` assumed the model is never
  installed, so it failed on a PC that has it. It now removes `PHOTO_FACE_MODEL` for itself (it tests the "not
  installed" case on purpose). A new test, `test_the_installed_face_model_loads_and_finds_no_face_in_a_scene_without_people`,
  runs where the model is installed and is skipped elsewhere (CI).
- **Tests:** test_phase10 plus test_photo_resolve: 19 passed with the model; 18 passed and 1 skipped without it.

## Follow-up: golden-hour light is kept by default (owner approved)

You tried the system on one of your photos (a portrait taken at 16:10 in October). The automatic colour step treated
its warm late-afternoon light as a colour fault and moved it half way to neutral, so the photo came out cooler and
flatter. You agreed to change the default.

- **Rule (Agent 15, colour "balanced", the default):** warm light is kept exactly as shot when the photo was taken
  early or late in the day (05:00-08:59 or 15:00-18:59 by the camera's clock) and the warmth is moderate (blue at
  most 40 % under green). The photo's reasons say so: "warm light kept as shot: taken at 16h …". Otherwise nothing
  changed: warm light at night (lamps) or very orange light is still corrected half way, and your choice wins:
  "neutral" corrects golden-hour light too, "as shot" keeps any light. One decision per series (same camera, same
  hour), so photos side by side still match.
- **Limit:** the hours are the camera's local clock, not the sun's real position (that needs the place). A photo
  without a "taken" time keeps the old behaviour.
- **Summary fixed:** "N changed" now counts photos whose colour really changed, and says how many kept their
  golden-hour light (before, a photo with only an explanation counted as changed).
- **Also fixed:** the retouch mask built two full-size integer grids (about 190 MB for a 12-megapixel photo); one
  export of your 16 photos ran out of memory while the full test suite ran beside it. It now uses a row and a column
  that broadcast; the mask is identical pixel for pixel (checked at 1200x900 and 3008x4000).
- **Test:** `test_golden_hour_light_is_kept_by_default_and_lamp_light_is_not` (generated photos: 16:30 kept, 21:00 and
  very orange corrected, "neutral" on request corrects). It fails on the old code (the 16:30 photo was corrected).
- **Your photos (this PC, read-only, nothing committed):** of the 16, the 6 taken at about 16:05-16:10 now keep their
  light; 2 evening photos are still corrected. QC 32/32 pass; originals 16/16 unchanged; no new files in the folder.
- **Tests:** full SQLite run 722 passed, 1 skipped (the face-model test, model not set in that run); photo tests with
  the face model 20 passed; ruff clean.
