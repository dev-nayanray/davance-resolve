# Phase 5: Research and documentary intelligence. Work report

Branch: `phase/05-research`, starting from `dbe2e40` (Phase 4).
Date: 2026-12-22. Status: **acceptance test passed with the built-in rules**. **No real AI provider has been
used**: none is chosen yet, and no paid call was made. The AI path is tested only with a stand-in, so it stays
NOT VERIFIED until you choose a provider and a monthly limit.
Plan: [PLAN.md](PLAN.md).

## What Phase 5 had to deliver

| Plan item | Result |
|---|---|
| 1. AI spending limit | Done. `AI_MONTHLY_LIMIT_USD`. A paid provider refuses to start without a key, a limit above 0 and a known price for its model (the old code silently priced any unknown model as gpt-4o). Every call is estimated, reserved against the month's limit before it is sent, and settled afterwards in a ledger (`ai_usage`). Two calls at once cannot both pass the limit (a lock, and a PostgreSQL advisory lock). A refused call makes the agent fall back to its built-in rules with a warning. The Costs page shows the month |
| 2. Source registry | Done. Every blueprint field per source: name, URL or reference, publisher / owner, research date, verification status (set only by people), licence, usage restrictions, notes, plus the source text used as evidence. Optional Wikipedia fetch (free, no key, **off by default**) records the page revision and CC BY-SA |
| 3. Research | Done. A brief (topic, questions, focus: history, location, nature, science) gives a report of findings, each quoting its sources. **Plain code checks every quote word for word** against the source text; a finding whose quote is not there is thrown out and listed. Without an AI provider, built-in rules pick the sentences, and the report says so |
| 4. Fact, interpretation, legend, disputed | Done. Four kinds shown apart, plus "uncertain". A fact backed by two independent publishers is "supported", by one "single source", by none (or only by a source you marked questionable) "uncertain". Findings can be marked correct or wrong (wrong needs a reason); wrong findings leave the report |
| 5. Copyright check | Done. Per source, from its licence: free / with credit / credit and same licence / credit, no changes / non-commercial only / check the terms / reference only / unknown (reference only until a licence is recorded). The report lists the credit lines a video must carry |
| 6. Report generator and library | Done. Versioned reports run by the existing worker when it is idle, with a snapshot of their sources, so a decided report never changes. Markdown export. On approval the report is saved to `01_Project_Brief/research/research_report_vNN.md` (never overwriting). Library → Research searches sources and approved findings across projects |
| 7. Agents use research | Done. Only the newest report **you approved** reaches the agents. The editing-plan agent (A03) gets it in its AI facts; the SEO agent (A10) adds the source credits to the video description and records which report it used |

No new workflow stage: the 24-stage pipeline is unchanged. Nothing is deleted: sources are edited, reports
are new versions.

## Acceptance test

The real backend, worker and frontend processes on PostgreSQL, `LLM_PROVIDER=mock`, in Chrome.
The sources are labelled test notes (example.org), not real publications.

| Check | Result | Evidence |
|---|---|---|
| Owner opens Research from the project page; Run report is disabled without sources | PASS | [browser log](logs/live_browser.log) |
| Owner adds three sources (CC BY 4.0, CC0, and one with no licence) and marks the blog questionable | PASS | [screenshot](screenshots/p5-01-sources.png) |
| The worker runs the report: facts, interpretations, legends, disputed and uncertain shown apart | PASS | [screenshot](screenshots/p5-02-report.png) |
| The founding date is "supported" by two publishers, quoting both word for word; the dragon story is a legend; what only the questionable blog says is uncertain; the unanswered question stays open | PASS | [browser log](logs/live_browser.log) |
| Copyright: the unlicensed blog may not be copied; the CC BY credit is listed | PASS | [screenshot](screenshots/p5-02-report.png) |
| Mark one finding wrong (with a reason) and one correct; approve; the report is saved to the project folder; the download equals the saved file | PASS | [screenshot](screenshots/p5-03-approved.png) |
| Viewer sees no forms; editor can write a brief but has no approve button | PASS | [browser log](logs/live_browser.log) |
| Library → Research lists approved findings, not the one marked wrong; search works across projects | PASS | [screenshot](screenshots/p5-04-library.png) |
| Costs page: no paid provider switched on, nothing refused | PASS | [screenshot](screenshots/p5-05-costs.png) |
| Phone (390 px): the page fits | PASS | [screenshot](screenshots/p5-06-phone.png) |
| No console errors and no failed requests in the browser | PASS | [browser log](logs/live_browser.log) |
| The project then runs to the SEO step: the description ends with "Sources: Test notes A, Test publisher A, CC BY 4.0" and the SEO result names report v1. The project waits at Package approval (not approved) | PASS | [run log](logs/live_drive.log) |
| Migration 0009 on PostgreSQL: up from empty, model matches, down, up again; also upgraded a copy of the Phase 4 database | PASS | [log](logs/pg_migration.log) |
| Full suite on PostgreSQL (CI style): 9 PostgreSQL tests, then 555 passed, 1 skipped (the SQLite backup test, which hands over to the PostgreSQL ones) | PASS | [log](logs/pg_suite.log) |
| Full suite on SQLite; ruff | PASS | [log](logs/sqlite_final.log), [ruff](logs/ruff.log) |
| Frontend lint, type-check, production build | PASS | [log](logs/frontend_checks.log) |

New tests: `test_research.py` (30) and `test_ai_budget.py` (12), including: a made-up quote is rejected; the
same publisher twice is not independent; four threads with room for one call: exactly one passes; a failed call
keeps its estimated cost; a missing key, limit or price stops with the reason; a rejected report never reaches
the agents.

To reach the SEO step, I approved the test project's steps up to its final render with the test owner account,
in the throwaway database only. Your projects were not touched.

## Found and fixed during this phase

- The old AI client priced every unknown model as gpt-4o and had no monthly limit. Now an unknown price stops
  the provider, and there is a limit.
- The research page showed its "done" message before it had reloaded, so for a moment it said "marked wrong"
  next to the old state. The browser test caught it; the message now appears only after the reload.
- The research routes were missing from the route smoke test, which fails on purpose for any route not listed.
  Added, with unknown-id and no-sign-in checks.
- On a phone the "Checked" dropdown was cut off; the summary said "1 legends". Fixed.
- First browser runs failed on my own test script, not the product: a legend sentence that shared no word with
  the brief (the rules rightly skipped it), a reused project name, and 720p test clips that pre-render QC rightly
  blocked in a 1080p project. Each was fixed in the script and the whole run repeated.

## What changed

- Backend: `app/ai/budget.py` (limit and ledger), `app/ai/client.py` (no default price; budgeted provider),
  `app/research/` (copyright, Wikipedia, claims and checks, report), `app/routers/research.py`, migration
  `0009_research_and_ai_spending`, worker runs research when idle, A03 and A10 use approved research, the Costs
  endpoint reports the month.
- Frontend: `app/projects/[id]/research`, a Research link on the project page, Library → Research,
  the AI month on the Costs page.
- Settings (all off or zero by default): `AI_MONTHLY_LIMIT_USD`, `LLM_PRICE_INPUT_PER_MTOK`,
  `LLM_PRICE_OUTPUT_PER_MTOK`, `RESEARCH_WIKIPEDIA_ENABLED`, `RESEARCH_WIKIPEDIA_LANGUAGE`,
  `RESEARCH_RUN_TIMEOUT_SECONDS`. Documented in [DEPLOYMENT_GUIDE.md](../../DEPLOYMENT_GUIDE.md).

## Not verified (honest list)

- **Any real AI provider.** The AI path (prompt, structured answer, quote check, budget) ran only with a stand-in.
  Quality of AI-made findings is unknown until a provider is chosen.
- **A live Wikipedia fetch.** Tested against recorded answers only; the switch is off and I made no outside call.
- The editing-plan agent receives the research, but with the built-in rules it does not change the plan; that
  needs a real AI provider.
- Docker stack with the changes (database not backed up yet); GitHub CI (billing lock).
- The PostgreSQL suite ran before two small last fixes (the plural in the summary and the dropdown width); the
  SQLite suite, ruff, the frontend build and the whole browser test ran after them.

## Known limitations

- The built-in rules find sentences that share words with the brief; they do not understand meaning. They tag
  the kind from wording ("legend", "disputed", "scholars believe"). Good enough to file and check sources by hand,
  not a substitute for an AI provider or a researcher.
- "Independent" means a different publisher name. Two outlets copying one press release count as two.
- Research never searches the web by itself: it reads only the sources you add (and Wikipedia, if switched on).

## Rollback

`alembic downgrade 0008_controller_heartbeats` drops the three new tables (research sources, reports and the AI
ledger, so their data is lost), then check out `phase/04-davinci-resolve`. Nothing else in the database changes.

## Next phase

Phase 6, Agents 1–3: from brief and footage to a plan and a true shot list (direction, script, storyboard and
schedule; camera identification, metadata and proxies; focus, exposure, shake, motion and near-duplicates,
replacing the current best-shot score). Its acceptance test needs about 100 of your own shots labelled good or bad.

## Decision needed from you

Which AI provider, which model, and what monthly limit in US dollars? Until then everything runs on the free
built-in rules.
