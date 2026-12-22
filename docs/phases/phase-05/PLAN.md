# Phase 5: Research and documentary intelligence. Plan

Branch `phase/05-research`, from Phase 4 (`dbe2e40`). Builds on the existing AI client, agent runner, licence
rules and worker; nothing is removed.

Goal from the approved plan: **reports with sources you can check.** The blueprint's acceptance test:
accept a research brief; make a report with sources; keep facts and uncertain claims apart; check copyright
status; keep it in the research library; let the agents use the research.

## What exists today

- An AI client with a mock provider and an OpenAI adapter. It already refuses to run without a key. It has
  **no spending limit**, and an unknown model is silently priced as `gpt-4o`.
- A cost cap per agent and project, checked only before a step starts.
- No research code at all: Agent 1's Research and Fact-Checking sub-agents exist only as names in the catalog.

## Pieces

| # | Piece | What it does | Acceptance test |
|---|---|---|---|
| 1 | AI spending limit | `AI_MONTHLY_LIMIT_USD`. A real provider refuses to start without a key, without a limit, or without a known price for its model. Every call is estimated and reserved against the month's limit before it is sent, and settled afterwards, in a ledger (provider, model, purpose, project, tokens, cost, result). A call that would pass the limit is refused and the agent falls back to its built-in rules, with a warning. The Cost page shows the month: limit, spent, calls, failures, refusals | calls stop at the limit; two calls at once cannot both pass it; missing key / limit / price stops with the reason; ledger totals match |
| 2 | Source registry | Per project, every blueprint field: name, URL or reference, publisher / owner, research date, verification status, licence, usage restrictions, confidence / uncertainty notes, plus the source text used as evidence. Added by hand. Optionally fetched from Wikipedia (free, no key, off until switched on) with its licence filled in | all fields stored and shown; Wikipedia fetch records CC BY-SA and the page URL |
| 3 | Research | From a brief (topic, questions, focus: history, location, nature and wildlife, science) the report lists claims, each with the sources that support it and a quote. **Plain code checks every quote appears in that source's text**; a claim whose quote is not there is dropped and listed as rejected. Without a real AI provider, built-in rules pick the sentences (labelled as such) | a made-up quote is rejected; each claim names its sources |
| 4 | Fact, interpretation, legend, disputed | Each claim carries one of the four kinds. Fact checking: a fact needs a source; one source = "single source", two or more independent publishers = "supported"; the owner can mark a claim verified or wrong. A fact with no usable source is shown as uncertain, never as a fact | the report shows the four kinds apart, and uncertain claims separately |
| 5 | Copyright check | Per source, from its licence: may reuse / reuse with credit / reuse with credit and same licence / non-commercial only / reference only (facts may be used, the text and pictures may not be copied) / unknown (reference only until a licence is recorded). The report lists the credits that must appear | each licence gives the right answer; credits listed |
| 6 | Report generator and library | Reports are versioned, run by the worker, and kept with a snapshot of their sources, so an approved report never changes. Export as Markdown. Library → Research searches sources and approved findings across projects | report v1, v2; export; search across two projects |
| 7 | Agents use research | Only a report **you approved** is passed to the agents (editing plan, SEO). The SEO description gets the required source credits | agent input carries approved facts only; credits appear in the description |

End to end, in a real browser: the owner writes a brief, adds sources (one with an unknown licence), runs the
report, sees the four kinds and the copyright table, marks one claim wrong, approves; the SEO step then
carries the credits.

**Not verified here:** any real AI provider (none chosen; no paid call will be made). The Wikipedia fetch is
tested against recorded answers; one live fetch of a public article is the only outside call.

Owner rules kept: no paid service; nothing deleted (sources can be edited, reports are new versions);
approval stays with you; no new workflow stage, so the 24-stage pipeline is unchanged; Docker is not touched.
