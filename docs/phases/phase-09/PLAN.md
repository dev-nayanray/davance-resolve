# Phase 9: Agents 10–12. Plan

Branch `phase/09-agents-10-12`, from Phase 8 (`da2e6dc`). It builds on the existing parts and removes none of them:

- the SEO agent (A10) and the platform package agent (A11);
- the two package gates (package approval and publish approval);
- the change-request path that makes a new version (Phase 3);
- the compare engine (Phase 3).

Goal from the approved plan: **publishing package, growth advice and full review.**

Acceptance from the plan: "SEO package and audience report are made; revision works; publishing without approval
is impossible." It is tested by requesting a revision, comparing versions, rejecting, then approving, and trying to
publish without approval.

No paid service is added. There is no keyword-volume service and no analytics account, so search volumes,
performance and engagement are shown as **unknown**, not guessed. The AI provider stays the free mock. Its text is
kept only as a marked suggestion and is never used as the real titles.

## What exists today

- **Agent 10** (code A10):
  - The titles are templates such as "{name} — Complete Guide (2026)". The mock AI's template titles were used as
    if they were real.
  - Tags and keywords are fixed lists for each project type.
  - The chapters are always three ("Intro", "Main", "Outro"), from the plan's timing. They do not follow YouTube's
    rules.
- **Agent 11** ("Viral & Audience Growth"): no code.
- **Agent 12**:
  - A change request makes a new version.
  - There is no review page, no structured revision, no comparison of packages and no manual override.
  - A change request on the package re-ran only the platform package (A11), so the SEO text could not be revised.
- **Gaps in export and publishing** found in the survey:
  - anyone with view access could download the delivery zip, which holds the video, before anything was approved;
  - the owner could mark the project "manually delivered" before the publish approval;
  - editors and viewers could download the final render before the final render approval.

## Pieces

| # | Piece | What it does | Acceptance test |
|---|---|---|---|
| 1 | Export and publish guards | The delivery zip downloads only after package approval of the current package. "Mark delivered" needs the publish approval. Before the final render approval, only the owner may download a render | download → 409 before approval, 200 after; mark delivered → 409 before publish approval; viewer render download → 409 before final approval |
| 2 | Real chapters | Taken from the edit's sections at their real times in the cut. They follow YouTube's rules: the first starts at 0:00, there are at least 3, each lasts at least 10 s. A short hook joins the next chapter. A name comes from the plan's section, with the place you gave for it. If the cut is too short, no chapters are shown and the reason is given | chapters start at 0:00 and match the section boundaries; a short cut reports "no chapters" with the reason |
| 3 | Keywords from the project | Taken from the project's own words: name, goal, script, subtitles, places, people and research. Each says where it came from. Search volume is "unknown, no keyword tool connected" | every keyword is found in the project's text; none has a number |
| 4 | Titles, description, tags | Built from the same content. Your title (Finish page) comes first. The description has the opening line, chapters, people, places and credits. YouTube limits are checked (title 100, description 5000, tags 500 characters). The AI text is a separate suggestion, marked "mock" | no template title; limits pass; the mock text is not in the titles |
| 5 | Audience report (Agent 11) | Estimates from the cut, each labelled "estimate": time to the first words, cuts in the first 15 s, long shots, long silences, long talk with no cutaway, highlight shots, and short-video ideas of whole sentences, 15–60 s. Performance and engagement are "not available" | the report is made; every item says estimate; risks carry timecodes |
| 6 | Revision (Agent 12) | You ask for a revision with words that titles must have or avoid, keywords to add or remove, chapter names, and a comment. It goes through the package gate as "changes requested". The SEO step runs again and applies it | the new version has the required word and no avoided word |
| 7 | Manual override | Your title, description, tags and chapter names. They are kept and used on every later run, until you clear them | an override survives a rerun; clearing it brings back the agent's text |
| 8 | Version comparison | Two versions of the package side by side: titles, description, tags, keywords, chapters | the revision shows the changed title and keyword |
| 9 | Review page | Package, audience report, your changes, revision, comparison, the decisions (approve, request changes, reject), and download or delivery, which stay locked until approved | owner, editor and viewer in Chrome; phone layout |

End to end, in a real browser, on a test project in the throwaway test database:
- **Setup:** a cut long enough for chapters. I give test approvals up to the final render, **in that database only**.
- **Package:** the package and the audience report are made.
- **Locked before approval:** download and delivery are tried and refused.
- **Revision:** I request one, then compare versions.
- **Decisions:** I reject, request again, then approve the package. The publish approval is tested the same way.
- **Your own project:** nothing is approved on it, and nothing is published or uploaded anywhere.
