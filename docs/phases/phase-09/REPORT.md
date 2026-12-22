# Phase 9: Agents 10–12. Work report

Branch `phase/09-agents-10-12`, starting from `da2e6dc` (Phase 8 and its speech-recognition follow-up). Date:
2026-12-23. Plan: [PLAN.md](PLAN.md).

Status: **the acceptance test passed** in a real browser, on the Phase 8 test project (generated test media), in a
throwaway copy of the scratch database. Every approval in it is a **test approval in that throwaway database**. No
platform account is connected and no publisher worker ran, so nothing was uploaded anywhere. Not done:

- **Real search volumes.** No keyword tool is connected, so search volume is shown as unknown.
- **Performance and engagement data.** No analytics account is connected, so these show as "not available".
- **Real AI wording.** Only the free mock provider runs, and its text is shown apart, marked, and never used.
- **Live chapters.** The test project's cut is 45 s, so on the live run the page honestly shows "no chapters" with
  the reason. Real chapters are proven by the tests on a realistic 86 s cut.

## What Phase 9 had to deliver

| Plan item | Result |
|---|---|
| Agent 10: titles, description, keywords, real chapters | Done. Everything comes from the project itself:<ul><li>**Titles** come from your title, the place and person you named, the project's strongest phrase, its first spoken words and its name. Each says where it came from. The old template titles ("— Complete Guide (2026)") are gone.</li><li>**The description** is made from the plan's goal or your topic, what is said, the chapters, people, places, credits and hashtags.</li><li>**Keywords** are words and phrases found in the project's own text, each with where it was found. Search volume is "unknown", not an "estimated" placeholder.</li><li>**Chapters** are the edit's sections at their real times, checked against YouTube's rules: they start at 0:00, there are at least 3, and each lasts at least 10 s. A short hook joins the next chapter. The name comes from the plan's section and the place you tied to it, or the first words said there. If the cut is too short, there are no chapters and the reason is given.</li><li>**Limits** are checked: title 100, description 5000, tags 500 characters.</li></ul> |
| Agent 11: hooks, retention and shorts ideas, labelled as estimates | Done. The audience report is part of the package:<ul><li>time to the first words, picture changes in the first 15 s, and a suggested opening line;</li><li>where viewers may leave, with timecodes: long shots, long gaps in speech, long talk with no cutaway;</li><li>highlights (one moment from each of the best-scored clips);</li><li>short-video ideas made of whole sentences, 15–60 s.</li></ul>Every item says "estimate". Performance and engagement are "not available": no analytics account is connected |
| Agent 12: review, revision, comparison and override | Done. The Publishing page became **Publishing & Review**:<ul><li>**Your changes** (title, description, tags, chapter names, words titles must have or avoid, keywords to add or leave out) are kept and used on every later run until cleared.</li><li>**A revision** (owner) saves them and records "changes requested". The SEO step and then the platform packages run again as a new version.</li><li>**Compare** shows two versions side by side.</li><li>**The decisions** are approve or reject, first for the package, then for publishing.</li></ul> |
| Export only after approval | Done. Three gaps found in the survey were closed:<ul><li>Anyone with view access could download the delivery zip, which holds the video, before anything was approved. It now needs the package approval.</li><li>The owner could record "manually delivered" before the publish approval. That now needs the publish approval.</li><li>Editors and viewers could download the final render before the final render approval. Now only the owner can, until that approval.</li></ul>The publisher queue now only hands out packages the owner approved for publishing, as they were approved |

## Acceptance test

The setup:
- **Stack**: the real backend, worker and frontend (`next start`), in Chrome.
- **Database**: PostgreSQL, `p9_live`: a copy of the Phase 8 scratch database, upgraded to 0013.
- **Providers**: `LLM_PROVIDER=mock`, `RENDER_MODE=mock`. No platform account, no publisher worker.
- **Port**: your Docker stack was running and holds port 8000, so the scratch backend ran on **8010**. Docker was
  not touched.

The project is the Phase 8 test project (generated pictures, Windows text-to-speech voices, generated music). It was
waiting at the final render approval. Script: `live9.py` (in the scratch folder). Logs:
[logs/live9_before.log](logs/live9_before.log), [logs/live9_browser.log](logs/live9_browser.log),
[logs/live9_after_fixes.log](logs/live9_after_fixes.log).

**Part A, through the API** (23 checks, 22 passed at first; the failed one was a fault in the test script, see
"Found and fixed"):

1. **Render download before the final render approval**: viewer 409, editor 409, owner 200 (67 MB).
2. **TEST approval of the final render** in the throwaway database. After it, the viewer can download (200).
3. **The package was made**. It has four titles from the project ("Matsushima Bay: Boats", "We come down to the bay
   every morning before the boats go out", ...) and four keywords, each saying where it was found (place, person,
   project name, "what is said ×2"). No keyword has a number. The mock AI's "Phase 8 Bay Morning 013912 — Complete
   Guide (2026)" is kept apart, marked, and not used.
4. **Chapters**: none. "The cut (45 s) makes 1 chapter(s) of at least 10 s; YouTube needs 3". The hook (4.5 s) and
   closing (6.8 s) are too short, so both join the main part.
5. **The audience report**: 3 highlights and 1 short idea of 19 s, every item "estimate"; performance and engagement
   "not available".
6. **Nothing leaves before approval**:
   - delivery zip: viewer 409 and owner 409;
   - "manually delivered": 409;
   - publish approval (Approvals API): 422, the gate does not exist yet;
   - publish decision (Review API): 409;
   - no publishing step exists;
   - the publisher queue holds nothing of this project.

**Part B, in Chrome** (28 checks, all passed, no browser errors):

| Step | What happened | Screenshot |
|---|---|---|
| B1 | The owner opens Publishing & Review from the project page. The page shows the audience report as estimates, "search volume is unknown", the mock suggestion marked, and why there are no chapters. Download and "delivered" are locked | [p9-01](screenshots/p9-01-review-first-version.png) |
| B2 | The editor sets the title "Morning on Matsushima Bay" by hand. The editor has no decision or revision buttons | [p9-02](screenshots/p9-02-editor-change.png) |
| B3 | The owner asks for a revision: every title must have "Matsushima", add the keyword "oyster rafts", plus a comment. The SEO step and the platform packages ran again. The new version uses the editor's title, every title has "Matsushima", the keyword was added, and the platform packages carry the new title | [p9-03](screenshots/p9-03-after-revision.png) |
| B4 | Compare: 15 changes from rev5 to rev6, including the title, the keyword, tags and hashtags | [p9-04](screenshots/p9-04-compare.png) |
| B5 | The owner rejects, with a reason. The zip stays locked | [p9-05](screenshots/p9-05-rejected.png) |
| B6 | "Make a new version of the package": the hand-set title survives. The owner approves the package. The zip downloads (6 files) and holds the approved title. "Delivered" is still locked, and the publisher queue still holds nothing of this project | [p9-06](screenshots/p9-06-package-approved.png) |
| B7 | The viewer sees the package without change or decision controls and can download the approved zip. The API refuses the viewer's change (403) | [p9-10](screenshots/p9-10-viewer.png) |
| B8 | Phone (390 px): no sideways scrolling | [p9-07](screenshots/p9-07-phone.png) |
| B9 | **TEST approval of publishing** in the throwaway database. "Recorded as delivered by hand" now works. The publisher queue holds this project's approved package for 3 platforms; no publisher worker runs, so nothing was uploaded | [p9-08](screenshots/p9-08-delivered.png) |

After looking at the screenshots myself, I fixed some wording (see "Found and fixed") and took
[p9-09](screenshots/p9-09-owner-after-fixes.png).

## Tests

| Check | Result | Log |
|---|---|---|
| Phase 9 tests (`test_phase9.py`: chapters, keywords, package, revision, audience report, compare, the full review flow, approvals) | 12 passed | in the full runs below |
| Full suite on SQLite | **644 passed**, 0 failed | [pytest_sqlite_full.log](logs/pytest_sqlite_full.log) |
| Full suite on PostgreSQL (`p9_ci`, built by `alembic upgrade head`) | **644 passed**, 0 failed | [pytest_postgres_full.log](logs/pytest_postgres_full.log), [pg_ci_alembic.log](logs/pg_ci_alembic.log) |
| PostgreSQL-only tests | 9 passed | [pytest_postgres_marked.log](logs/pytest_postgres_marked.log) |
| Migration 0013 on PostgreSQL: up, down, up; data in the Phase 8 database kept (61 projects, 157 files) | passed | [migration_0013_pg.log](logs/migration_0013_pg.log) |
| Ruff (backend) | clean | [ruff.log](logs/ruff.log) |
| TypeScript, ESLint, production build (frontend) | 0 errors, build succeeded | [frontend_checks.log](logs/frontend_checks.log), [frontend_build.log](logs/frontend_build.log) |

The first full SQLite run had **1 failure**: [pytest_sqlite_full_first.log](logs/pytest_sqlite_full_first.log). A
Phase 5 test expected the research credits at the end of the description under "Sources:". My new description
called them "Credits:", put the hashtags after them, and left them off a description you write yourself. That would
have lost credits that a licence requires. Fixed (see below), and the Phase 9 test now checks it. Both full runs above
were made after the fix.

## Tests changed (intent kept)

- `test_thumbnail_seo_social.py`: three tests asserted the old keyword labelling. It called the keyword source a
  "web_lookup", "Estimated", although no lookup happens. They now assert what is true: the volume is `None`, the
  source is `unknown`, and the reason is "no keyword tool is connected". The search suggestions are now the
  project's own keywords "to check by hand", not template queries such as "how to {name}". The intent is the
  same: no search volume is ever invented.
- `test_api_routes.py`: the five new Review routes were added to the route lists.

## Found and fixed during this phase

- **Three ways out before approval** (see the table above). Each has a test.
- **Research credits** (found by the full test run): the credits a source's licence requires are again under
  "Sources:", last, on every description, including one you write yourself.
- **The mock AI's template titles were used as if they were real.** They are now a marked suggestion only.
- **A change request on the package re-ran only the platform packages**, so the SEO text could not be revised.
  `record_approval` now takes the step to redo. It must be a step the package is built from; otherwise it is
  refused.
- **An empty description** on a project with no goal, topic or speech made the SEO step fail as "incomplete". That
  stopped the end-to-end test. The description now uses your topic from the brief, and as a last resort the title,
  with a note asking for your own.
- **A title that repeated the place**, "Matsushima Bay: Bay Morning": the topic phrase now skips phrases that share
  a word with the place.
- **Weak keywords**: words said once and found nowhere else ("decides", "bigger") are no longer keywords. People
  are no longer hashtags.
- **Highlights**: these were three moments of one clip; they are now one moment from each of three clips. A short
  idea no longer repeats a doubled subtitle line.
- **Found by looking at the screenshots**:
  - The "Your title" hint showed your own title as "the agent's title".
  - Statuses showed in raw form (WAITING_APPROVAL), with labels stacked under the values.
  - "Youtube: approved" read as if it were published. It now says "approved for publishing; not uploaded (no
    publisher is connected)".
  - The summary listed internal names ("add_keywords"). New runs use plain words; the saved version in the
    screenshot predates the fix.
- **In the test script, not the product**: the publisher-queue check looked at the whole queue. That queue
  legitimately holds 24 entries from 8 older scratch projects, which were test-approved in earlier phases. The check
  now looks at this project only, and was repeated (nothing of this project in the queue).

## What changed

New:
- `app/publishing/`:
  - `guards.py`: what may leave the system, and when;
  - `chapters.py`, `keywords.py`, `package.py`: Agent 10;
  - `growth.py`: Agent 11;
  - `changes.py`: your changes;
  - `compare.py`: version comparison.
- `app/routers/review.py`.
- `alembic/versions/0013_package_changes.py`: one new table; nothing existing is changed.
- `app/tests/test_phase9.py`.
- `docs/phases/phase-09/`.

Changed:
- Agent 10 (`a10_real.py`) and the A10 schema (new fields with defaults; `KeywordRow.found_in`).
- `input_builder` passes your package changes to the SEO step.
- `machine.record_approval` takes an optional `redo_stage`.
- `publishing.py`: zip, "delivered" and the publisher queue are behind the approvals.
- `renders.py`: render download.
- `main.py`: the Review router.
- The catalog: Agents 10, 11 and 12.
- Frontend: the Publishing page became Publishing & Review, with new API calls in `api.ts`.

## Known limits

- **Titles are assembled from the project's words.** They are accurate but plain: "Matsushima Bay: Oyster Rafts".
  Better wording needs a real AI provider (decision 6), and it would stay a suggestion that you accept.
- **Words a title must have are put in front** of titles that lack them ("Matsushima: …"). This is mechanical; you
  can set your own title.
- **The audience report uses rules of thumb**, not viewer data: 8 s for one picture, 6 s without words, 20 s of talk
  with no cutaway, the first words after 8 s.
- **A rejected package** needs "Make a new version" (an owner restart of the SEO step) before it can be decided
  again. This is the same as the other gates.
- **Thumbnails cannot be chosen** on this page; the first one is used, as before.

## Not verified (honest list)

- Real keyword search volumes: no keyword tool is connected (a paid service; your decision).
- Real performance and engagement: no analytics account (your decision).
- Real AI wording: only the free mock (decision 6).
- Publishing to YouTube, Facebook or Instagram: no platform account is connected, and the publisher worker was not
  run. Nothing was uploaded.
- Chapters on a real long project: proven by tests on a realistic 86 s cut with four sections. The live test project
  is too short.
- The Docker stack with these changes: not started (its database is not backed up). It was running during this
  phase; it was not touched.
- GitHub CI: billing lock.

## Rollback

1. `alembic downgrade 0012_transcripts` drops `package_changes`. Your package changes are lost; nothing else is
   affected.
2. Check out `phase/08-agents-7-9`.

## Next phase

Phase 10, the photo agents 13–18. It needs your choice of photo software (decision 7).

## Decisions needed from you

1. (Checklist decision 14) A keyword tool for search volumes (paid): yes or no. Until then, volume shows as unknown.
2. (Checklist decision 15) An analytics connection (for example YouTube Analytics) for performance and engagement: yes or no. It needs
   access to your channel.
3. The AI provider (decision 6): it would also suggest titles and descriptions, always as suggestions you accept.
