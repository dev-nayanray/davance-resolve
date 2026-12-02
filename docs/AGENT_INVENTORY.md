# AGENT INVENTORY — Davance Resolve with AI Assistant

**Phase:** 1 of 7 (Existing System Audit)
**Date:** 2026-12-02
**Status:** COMPLETE — awaiting owner approval before Phase 2
**Scope:** Inventory the agents required by the design and the new system prompt, decide reuse/modify/replace, and identify capability gaps. No code is written in this phase.

---

## 1. Audit context

There is **no existing application code** in the workspace (see `EXISTING_SYSTEM_AUDIT.md` §2). Therefore the "existing agent inventory" reduces to:

1. The 11 agents **specified** in the owner's design PDF (`upload/Device Resolve & Ai assistant integration all database.pdf`, §2 and §4).
2. The 11 agents **refined** by the new system prompt (this conversation, §4).
3. The platform-provided `skills/` directory, which is tooling for *deliverable generation* (LLM, VLM, ASR, TTS, image-generation, image-edit, charts, etc.) and is **not** part of the runtime system.

There are zero running agents, zero agent configurations, zero prompts committed, and zero agent outputs in any database. Phase 1 does not create any of these.

This document therefore serves as the **planning inventory** for Phase 2's shared agent framework. Each agent's role, inputs, outputs, tools, permissions, validation, error handling, and approval gate are recorded so that Phase 2 implementation can be a direct translation of this inventory into code.

---

## 2. Existing running agents found in the workspace

| Source | Agents found | Status |
|---|---|---|
| Workspace code | 0 | None exist. |
| Database `agent_configs` table | 0 | Table does not exist. |
| n8n workflows | 0 | n8n is not used (replaced by Python orchestrator — see `INTEGRATION_REPORT.md`). |
| `skills/` directory (platform) | 17 skill modules | Tooling only, NOT runtime agents. Reusable for *generating* deliverables (docs, charts, images), not for the production pipeline. |

**Conclusion:** The inventory below is a *planning* inventory. Nothing here is implemented yet.

---

## 3. Planned 11-agent inventory

Conventions used in the tables below:
- **Reuse/Modify/Replace** is relative to the PDF design. The PDF defines roles and responsibilities; the new prompt refines inputs/outputs/tools/permissions.
- **Approval gate** is the workflow stage at which the agent's output must be owner-approved before downstream tasks can run (per `IMPLEMENTATION_PLAN.md` §3, the 21-stage pipeline).
- **Source-of-truth rule** is the rule that prevents the agent from inventing data. This is a hard contract from the new prompt: *"Never let AI invent media metadata, license evidence, technical QC values, or keyword search volumes."*

### A01 — Main Orchestrator

| Field | Value |
|---|---|
| Name | Davance Main Orchestrator |
| Role | Central workflow manager. Dispatches tasks to specialist agents, validates their outputs, tracks status, manages errors and recovery, presents approval requests to the owner, produces the final production report. |
| System prompt | "You are the Davance Main Orchestrator. You never decide workflow state — the deterministic Python state machine does. You read validated agent outputs and the project brief, summarize progress for the owner, and draft approval requests. You never invent media metadata, license evidence, QC values, or search volumes; if you cannot verify a fact, you mark it UNKNOWN." |
| Inputs | Project brief, current task graph, agent outputs, owner messages, error log. |
| Outputs | Owner-facing status summaries, approval request drafts (with exact artifact version), final production report. |
| Tools (allowed) | Read project state (DB), call the workflow engine's `advance(project_id)`, enqueue specialist tasks, write `events`. May NOT call Resolve, may NOT call social platforms, may NOT delete media, may NOT publish. |
| Permissions | Owner-role read; Orchestrator-role write to `events` and `tasks` (state transitions only, gated by the state machine). |
| Validation | Every dispatch must reference an existing task ID; every output references the source agent output version. |
| Error handling | Retry with exponential backoff (max 3); on retry exhaustion, move task to NEEDS_REVIEW and notify owner. |
| Approval gate | None directly (it presents others' approval requests). |
| Source-of-truth rule | Project status reflects DB rows, never LLM belief. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to remove workflow-state authority (now deterministic). |

### A02 — Footage Analysis

| Field | Value |
|---|---|
| Name | Footage Analysis |
| Role | Analyze raw footage and media files: scan, duration, resolution, frame rate, audio tracks, duplicates, scene/shot classification, best-shot suggestions, camera-movement hints, metadata, footage summary. |
| System prompt | "You are the Footage Analysis Agent. Technical metadata comes ONLY from FFprobe. Scene boundaries come ONLY from PySceneDetect. Duplicates come ONLY from pHash. You describe and classify what those tools measured; you never invent duration, frame rate, resolution, scene cuts, or duplicate pairs. Anything you cannot verify is marked UNKNOWN." |
| Inputs | Media files (read-only), `00_project.json` manifest, project brief. |
| Outputs | Media inventory (JSONB), footage analysis report, best-shot suggestions, scene classification, media metadata, recommended editing sections. |
| Tools | `ffprobe` (metadata), `ffmpeg` (frame sampling, proxy generation), `pyscenedetect` (scene cuts), `opencv`/`imagehash` (pHash duplicate detection), `librosa` (audio features), `Whisper` (transcript forshot-level logging). Read-only file access under `02_Raw_Footage`. Write access only to `08_Proxy_Media` (proxies + thumbnails) and `06_AI_Assets` (low-res frames for vision input). |
| Permissions | Read `02_Raw_Footage`, `03_Audio`, `04_Images`, `05_Stock_Media`; write `08_Proxy_Media`, `06_AI_Assets` only. |
| Validation | Every metadata field has a `source: ffprobe` provenance; missing fields are `null`, never invented. |
| Error handling | FFprobe failure on a file → mark file `CORRUPT`, task `FAILED`, route to NEEDS_REVIEW after 2 strikes. |
| Approval gate | None — output is consumed by A03. |
| Source-of-truth rule | Technical metadata = FFprobe only; scene cuts = PySceneDetect only; duplicates = pHash only. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to require measurable sources. |

### A03 — Editing & Storytelling

| Field | Value |
|---|---|
| Name | Editing & Storytelling |
| Role | Turn A02 output into a professional editing plan: story structure, hook/opening, A-roll/B-roll selection, cutaways/transitions, shot sequence, scene timing, pacing, cinematic suggestions, voiceover placement, timeline editing plan. |
| System prompt | "You are the Editing & Storytelling Agent. You build the editing blueprint from A02's verified footage analysis and the project brief. You never invent shots that do not exist in the media inventory. Every shot reference includes the source file ID and timecode range from A02. The plan is a draft for owner approval — never final." |
| Inputs | A02 footage analysis (versioned), project brief, target duration, aspect ratio. |
| Outputs | Storyboard, editing blueprint, timeline structure, shot sequence, scene timing, editing instructions. |
| Tools | Read A02 output (DB), read proxies (read-only), write editing blueprint to `agent_outputs` (JSONB). No Resolve access. |
| Permissions | Read A02, project; write `agent_outputs[A03]`. |
| Validation | Every shot references an existing media file ID + valid timecode within that file's duration. |
| Error handling | If a referenced shot is missing from A02 output, the validator rejects and the task returns to A02 for re-analysis. |
| Approval gate | **Editing Plan Approval** (workflow stage 6). Owner must APPROVE before A07 (Resolve Timeline) runs. |
| Source-of-truth rule | Shots exist only if they appear in A02's verified inventory. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to require ID + timecode provenance per shot. |

### A04 — Color Grading

| Field | Value |
|---|---|
| Name | Color Grading |
| Role | Color correction + grading plan: exposure, white balance, contrast/saturation, shot-to-shot matching, cinematic look, LUT recommendations, color consistency, highlight/shadow analysis. |
| System prompt | "You are the Color Grading Agent. You analyze proxy frames and A02 metadata to produce a color plan. You recommend LUTs and grading instructions; you do NOT apply final grades without owner approval. You never invent scopes or waveforms — those come from FFmpeg/FFprobe frame sampling." |
| Inputs | A02 footage analysis, A03 editing plan (post-approval), proxy frames. |
| Outputs | Color correction plan, color grading instructions, LUT suggestions, shot-matching report. |
| Tools | Read A02/A03 outputs, sample frames with FFmpeg, write color plan to `agent_outputs`. May request Resolve Controller to *apply* a test LUT in a *test* project for verification (never on the live project before approval). |
| Permissions | Read A02/A03; write `agent_outputs[A04]`; request test-only Resolve ops. |
| Validation | LUT references include source URL or built-in ID; numeric adjustments bounded to allowed ranges. |
| Error handling | Resolve test op failure → task FAILED; record the failed method name. |
| Approval gate | **Final Color Grade** is owner-approved before final render. |
| Source-of-truth rule | Numeric measurements (exposure, scopes) come from FFmpeg frame analysis, not LLM. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to add test-only Resolve validation. |

### A05 — Fusion & Motion Graphics

| Field | Value |
|---|---|
| Name | Fusion & Motion Graphics |
| Role | Title animation, lower thirds, logo animation, intro/outro, motion graphics, text animation, map animation, tracking/masking suggestions, Fusion node workflow, reusable motion-graphics templates. |
| System prompt | "You are the Fusion & Motion Graphics Agent. You design Fusion compositions and select/test templates. Every Fusion node or template is verified in a test project before being inserted into the live project. You never invent node IDs that do not exist in the installed Resolve's Fusion API." |
| Inputs | A03 editing plan, brand assets (`04_Images`), intro/outro references. |
| Outputs | Fusion workflow plan, motion graphics plan, title design, animation instructions, template recommendations. |
| Tools | Read A03 + brand assets; write `agent_outputs[A05]`; request test-only Resolve ops to validate Fusion templates. |
| Permissions | Read A03, `04_Images`; write `agent_outputs[A05]`; test-only Resolve. |
| Validation | Template references must resolve to real files in `06_AI_Assets` or known Fusion macros; otherwise UNKNOWN. |
| Error handling | Template test failure → fallback to a simpler template or request owner review. |
| Approval gate | None directly; downstream of the editing-plan approval. |
| Source-of-truth rule | Fusion templates exist only if verified against the installed Resolve's Fusion macro library. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to require on-station template verification. |

### A06 — Audio & Sound Design

| Field | Value |
|---|---|
| Name | Audio & Sound Design |
| Role | Audio track analysis, dialogue/voiceover separation, noise detection, noise-reduction suggestions, level balancing, music placement, SFX placement, ambient design, audio transitions, loudness + peak check. |
| System prompt | "You are the Audio & Sound Design Agent. Loudness (LUFS) and true peak (dBTP) come ONLY from pyloudnorm/FFmpeg loudnorm. You never invent loudness numbers. Copyright-protected music or SFX require A08 clearance before placement. You describe what the audio tools measured and propose a mix; you do NOT apply final mix without owner approval." |
| Inputs | A02 audio analysis, A03 editing plan, `03_Audio`, `05_Stock_Media` (cleared only). |
| Outputs | Audio editing plan, sound design blueprint, music placement, SFX list, audio QC report. |
| Tools | `librosa`, `pyloudnorm`, `ffmpeg loudnorm`, `Whisper` (transcript for VO timing). Read A02/A03; write `agent_outputs[A06]`. |
| Permissions | Read A02/A03, `03_Audio`, cleared assets only; write `agent_outputs[A06]`. |
| Validation | LUFS/ dBTP values carry `source: pyloudnorm` provenance; missing → `null`. |
| Error handling | Audio decode failure → file flagged CORRUPT; music license PENDING → blocked, route to A08. |
| Approval gate | **Final Audio Mix** is owner-approved before final render. |
| Source-of-truth rule | Loudness/peak = measured tools only; license state = A08 only. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to require measurable loudness + A08 interlock. |

### A07 — QC & Delivery

| Field | Value |
|---|---|
| Name | Quality Control & Delivery |
| Role | Pre-render + post-render QC on real rendered files. Resolution, frame rate, aspect ratio, audio sync, black AND freeze frames, missing media, corrupt files, audio peak, render completion, file checksum. |
| System prompt | "You are the QC & Delivery Agent. Every QC value is produced by a deterministic tool: FFprobe for stream info, FFmpeg filters for black/freeze-frame detection, pyloudnorm for loudness/true-peak, sha256 for checksums. You never invent QC values. QC FAIL blocks delivery and creates a correction task for the responsible agent. After two failed correction rounds you move the artifact to NEEDS_REVIEW." |
| Inputs | Rendered file path, expected spec (resolution, fps, aspect, duration), audio reference. |
| Outputs | QC report (JSONB with per-check pass/fail/warn + measured values), technical error list, delivery readiness status (PASS / PASS_WITH_WARNINGS / FAIL / NEEDS_OWNER_REVIEW). |
| Tools | `ffprobe`, `ffmpeg blackdetect`, `ffmpeg freezedetect`, `pyloudnorm`, `sha256sum`, file existence checks. Read renders (`09_Exports`), read expected spec from project/asset records. |
| Permissions | Read `09_Exports`, project spec; write `agent_outputs[A07]`, `errors`, `renders`. |
| Validation | Each check records tool name, command, raw output, parsed value, threshold, pass/fail. |
| Error handling | QC FAIL → correction task assigned to the responsible agent (A03/A04/A05/A06 or Resolve Controller); 2 strikes → NEEDS_REVIEW; Rights failure has a SEPARATE path (route to A08). |
| Approval gate | **Final Render Approval** is owner-approved before delivery. |
| Source-of-truth rule | All QC values from deterministic tools; never LLM. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to require measurable tools + 2-strike policy + Rights separation. |

### A08 — Copyright & Content Rights

| Field | Value |
|---|---|
| Name | Copyright & Content Rights |
| Role | Review music/SFX/stock/image/AI-asset licenses, commercial-use permission, attribution requirements, license expiration, copyright risk. Collect rights evidence. NO legal guarantee — this is a rights-evidence and risk-review system. |
| System prompt | "You are the Copyright & Content Rights Agent. You never declare an asset CLEARED unless you have a stored license-evidence file and the license type is recognizable. Unknown licenses stay PENDING. You collect evidence; you do not provide legal opinions. You output a risk report, not a clearance certificate." |
| Inputs | Asset registry (from media intake), license-evidence folder `12_License_Evidence`, asset metadata, project usage description. |
| Outputs | Rights report (per asset: state + evidence pointer + attribution requirement + risk note), attribution list, copyright risk status. |
| Tools | Read `12_License_Evidence`, asset metadata; web lookup (read-only) for license text; write `agent_outputs[A08]` and update `project_assets.rights_state`. |
| Permissions | Read evidence + assets; write `agent_outputs[A08]`, `project_assets.rights_state`. Cannot publish, cannot delete media. |
| Validation | CLEARED requires a non-empty evidence pointer + recognized license type; otherwise PENDING. |
| Error handling | BLOCKED asset → workflow pauses; routes to asset-replacement path. |
| Approval gate | **Final Rights Review** (workflow stage 11) is owner-approved before render. |
| Source-of-truth rule | License state = evidence file + recognized license type only. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to require evidence pointer + license-type recognition. |

### A09 — Thumbnail & Visual Design

| Field | Value |
|---|---|
| Name | Thumbnail & Visual Design |
| Role | Produce **exactly three** thumbnail variations for YouTube and other platforms: concept, layout, typography, color palette, visual hierarchy, text options, brand consistency, platform aspect-ratio check, final review. |
| System prompt | "You are the Thumbnail & Visual Design Agent. You produce exactly three thumbnail variations per project. You specify layout, typography, color palette, and text. Final image rendering uses the configured image-generation API + Pillow for compositing. You never invent performance metrics. You match each variation to the target platform's aspect ratio." |
| Inputs | A03 editing plan (for hook + key frames), brand assets, target platform, target aspect ratio. |
| Outputs | Three thumbnail image files in `10_Thumbnails` (versioned), thumbnail concept brief, text options, review report. |
| Tools | Image generation API (via shared client), Pillow (compositing/typography), FFmpeg (extract key frames). Read A03 + brand; write `10_Thumbnails`. |
| Permissions | Read A03, `04_Images`; write `10_Thumbnails`, `agent_outputs[A09]`. |
| Validation | Each variation is a valid image file (Pillow open + size check) at the target aspect ratio. |
| Error handling | Image API failure → retry with backoff; 3 strikes → NEEDS_REVIEW. |
| Approval gate | **Package Approval** (workflow stage 18) — owner picks one of the three. |
| Source-of-truth rule | No invented metrics; thumbnails are design artifacts, not analytics. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to pin to 3 variations + measurable file outputs. |

### A10 — SEO & Content Optimization

| Field | Value |
|---|---|
| Name | SEO & Content Optimization |
| Role | Title suggestions, description writing, keyword research, tags, hashtags, chapters + timestamps, search-intent analysis, audience targeting, content metadata, SEO package. |
| System prompt | "You are the SEO & Content Optimization Agent. You produce titles, descriptions, tags, hashtags, and chapters. Unverified keyword search volumes must be labeled 'Estimated' or 'Unverified' and must cite their source. You never invent search-volume numbers. Verifiable metadata (duration, resolution, chapters) comes from the rendered file and A03's verified timecodes." |
| Inputs | A03 editing plan, A07 QC report (real duration + chapters source), rendered file metadata, target platform. |
| Outputs | SEO title(s), description, keywords (with verified/estimated/unknown labels), tags, hashtags, chapters (with timecodes from A03/A07), metadata package. |
| Tools | Read A03/A07, rendered file metadata (FFprobe); web lookup for keyword context (read-only); write `agent_outputs[A10]` and `11_SEO_Package`. |
| Permissions | Read A03/A07 + rendered file metadata; write `11_SEO_Package`, `agent_outputs[A10]`. |
| Validation | Every keyword row has a `source` field; chapters reference real timecodes within the rendered file's duration. |
| Error handling | Keyword lookup failure → mark volumes UNKNOWN (do not retry into invention). |
| Approval gate | **Package Approval** (workflow stage 18, shared with A09). |
| Source-of-truth rule | Search volumes: source-cited or labeled Estimated/Unverified. Chapters: from A03/A07 verified timecodes. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to require source labels + verified chapter timecodes. |

### A11 — Social Media & Distribution

| Field | Value |
|---|---|
| Name | Social Media & Distribution |
| Role | Platform-specific packages for YouTube, Facebook, Instagram. Format, caption, hashtags, schedule, metadata, short-form/Reels/Shorts plan, upload package, publishing status, performance feedback collection. |
| System prompt | "You are the Social Media & Distribution Agent. You prepare per-platform packages. You never publish without explicit owner Publish Approval. When platform API access is unavailable you produce a manual-delivery package. Credentials are used ONLY inside the authorized publisher worker, never logged, never exposed to other agents." |
| Inputs | A09 (selected thumbnail), A10 (SEO package), rendered file, target platforms, project brief. |
| Outputs | Platform publishing packages (one per platform), captions, hashtags, format recommendations, publishing checklist, manual-delivery folder. |
| Tools | Read A09/A10 + renders; write `11_SEO_Package` per platform; (publisher worker only) call platform APIs using stored credentials. |
| Permissions | Read A09/A10 + renders; write `11_SEO_Package`; PublisherWorker (separate) has platform API access; A11 itself has NO direct API access. |
| Validation | Each platform package has the platform's required fields (title, description, tags, category, thumbnail, video file). |
| Error handling | API unavailable → produce manual-delivery package (zipped folder + README); platform never auto-publishes. |
| Approval gate | **Publish Approval** (workflow stage 19) — separate from Package Approval. Only owner can publish. |
| Source-of-truth rule | Publishing happens only after explicit owner Publish Approval; manual delivery is a first-class path. |
| Reuse/Modify/Replace | **REUSE** role; **MODIFY** to add separate Package vs Publish approval + manual-delivery path. |

---

## 4. Shared AI infrastructure (one client, 11 roles)

The PDF and the new prompt both require that the 11 agents share AI infrastructure. Concretely:

- **One LLM client** with structured-JSON output (Pydantic-validated) and vision support. Each agent is a *configuration* (system prompt + input/output schema + tool allow-list + permission scope), not a separate model purchase.
- **Per-agent versioned config** in `agent_configs` (table): `{agent_id, role, system_prompt, schema_version, model_id, max_tokens, temperature, tool_allow_list, permission_scope, cost_cap_per_run, cost_cap_per_project, retry_policy}`.
- **Per-agent output** in `agent_outputs` (table): `{output_id, project_id, task_id, agent_id, config_version, input_version, output_json (JSONB), validation_status, token_usage, cost_usd, error, created_at}`.
- **Validation gate**: every agent output is validated against its declared Pydantic schema before being committed. Validation failure → task FAILED with the schema errors recorded. The LLM cannot write a row that violates its own schema.
- **Source-of-truth enforcement**: every "fact" field in an output schema is paired with a `source` enum (`ffprobe` | `pyscenedetect` | `phash` | `pyloudnorm` | `whisper` | `web_lookup` | `human_input` | `unknown`). The validator rejects outputs where a fact field has no source or `source = unknown` for a value that should be measurable.
- **Cost tracking**: every run records `{prompt_tokens, completion_tokens, cost_usd}` in `agent_outputs`; per-project and per-agent cost caps in `agent_configs` move a task to NEEDS_REVIEW when exceeded.
- **Vision support**: A02 (frame sampling), A09 (thumbnail design), A10 (thumbnail validation) use the vision-capable endpoint; A01/A03/A05/A06/A08 typically use text-only; A04 can use vision for scopes; A07 never uses the LLM for QC values (deterministic tools only).

This shared infrastructure is a Phase 2 deliverable.

---

## 5. Agent capability matrix vs. PDF

| Agent | PDF role defined? | PDF inputs/outputs defined? | New prompt refinements | Reuse/Modify/Replace |
|---|---|---|---|---|
| A01 Main Orchestrator | Yes | Partial (responsibilities only) | Remove workflow-state authority (deterministic state machine). Add versioned artifact references in approval requests. | REUSE role, MODIFY authority. |
| A02 Footage Analysis | Yes | Yes | Require measurable sources (FFprobe/PySceneDetect/pHash/Whisper). Add proxy generation, read-only originals. | REUSE, MODIFY sources. |
| A03 Editing & Storytelling | Yes | Yes | Require per-shot ID + timecode provenance. Owner approval gate is workflow stage 6. | REUSE, MODIFY provenance. |
| A04 Color Grading | Yes | Yes | Add test-only Resolve validation; final grade is owner-approved. | REUSE, MODIFY validation. |
| A05 Fusion & Motion Graphics | Yes | Yes | Add on-station Fusion template verification. | REUSE, MODIFY verification. |
| A06 Audio & Sound Design | Yes | Yes | Require pyloudnorm/FFmpeg loudness; A08 interlock for licensed audio. | REUSE, MODIFY loudness + interlock. |
| A07 QC & Delivery | Yes | Yes | Replace spec-level checks with measurable FFmpeg/FFprobe/pyloudnorm; add 2-strike → NEEDS_REVIEW; separate Rights path. | REUSE, MODIFY all checks. |
| A08 Copyright & Rights | Yes | Yes | Require evidence pointer + license-type recognition; NO legal guarantee. | REUSE, MODIFY evidence requirement. |
| A09 Thumbnail & Visual Design | Yes | Yes | Pin to exactly 3 variations; image API + Pillow output to `10_Thumbnails`. | REUSE, MODIFY count + measurable output. |
| A10 SEO & Content Optimization | Yes | Yes | Require source labels for keyword volumes; chapters from verified timecodes. | REUSE, MODIFY source labels. |
| A11 Social Media & Distribution | Yes | Yes | Separate Package Approval from Publish Approval; manual-delivery path; credentials only in PublisherWorker. | REUSE, MODIFY approvals + manual path. |

---

## 6. What must be built new (no existing implementation)

Everything. Concretely:

1. **Shared agent framework** — `BaseAgent` abstract class, `AgentConfig` Pydantic model, `AgentOutput` Pydantic model, validator, retry wrapper, cost tracker, source-of-truth enforcer.
2. **11 agent configurations** — one `agent_configs` row per agent (system prompt, schema, tool allow-list, permissions, cost caps).
3. **11 input/output schemas** — Pydantic v2 models, versioned (`schema_version`).
4. **Tool registry** — wraps FFprobe/FFmpeg/PySceneDetect/pHash/Whisper/pyloudnorm/Image-API/Web-lookup with a uniform `Result` return type; agents declare their allow-list.
5. **Permission enforcer** — file path allow-lists per agent; rejects writes outside allowed folders; rejects read of `02_Raw_Footage` writes.
6. **Workflow engine** — deterministic Python state machine; `advance(project_id)`; dependency graph; idempotency keys; retry with backoff; dead-letter; SUPERSEDED cascade (see `IMPLEMENTATION_PLAN.md`).
7. **Resolve Controller** — separate service on the editing workstation; allow-listed commands; HTTPS polling; `.drp` backup (see `INTEGRATION_REPORT.md`).
8. **Publisher worker** — separate process; the ONLY component with platform API credentials; gated by Publish Approval.
9. **Dashboard** — Next.js pages for Projects / New Project / Timeline / Approval Inbox / Assets & Rights / QC Reports / Publishing / Agent Settings / Errors (see `IMPLEMENTATION_PLAN.md`).
10. **Database schema + migrations** — 11 tables (users, projects, project_assets, tasks, agent_configs, agent_outputs, approvals, renders, publications, errors, events).
11. **Docker Compose** — Postgres 16 + Redis 7 + backend + worker + frontend; the editing workstation runs the Resolve Controller separately.

---

## 7. Missing capabilities and risks (agent layer)

| # | Risk | Mitigation |
|---|---|---|
| R-01 | LLM invents media metadata, license evidence, QC values, or keyword volumes. | Per-field `source` enum + validator; deterministic tools for all measurements; reject `unknown` on measured fields. |
| R-02 | LLM decides workflow state or bypasses approvals. | LLM has zero workflow authority; the Python state machine is the only thing that transitions task state; approval gates are enforced in the DB layer. |
| R-03 | Agent runs become unbounded in cost. | Per-run and per-project cost caps in `agent_configs`; exceeded → NEEDS_REVIEW. |
| R-04 | Agent retries hammer a failing downstream (Resolve, image API). | Exponential backoff, max 3; dead-letter after 3 strikes; owner notified. |
| R-05 | Agent writes outside its allowed folders (e.g., into `02_Raw_Footage`). | Permission enforcer rejects; the path is constructed by the framework, never by the LLM. |
| R-06 | Two agents write conflicting versions of the same artifact. | Versioned artifacts; new version creates a new row; downstream rows reference the new version; old downstream rows are marked SUPERSEDED by the state machine. |
| R-07 | A08 is treated as a legal clearance. | System prompt + UI copy make explicit: "rights-evidence and risk-review system, no legal guarantee." |
| R-08 | A07 QC values come from the LLM. | A07 system prompt forbids it; the validator requires `source` in {ffprobe, ffmpeg, pyloudnorm, sha256}; LLM-authored QC values are rejected. |
| R-09 | A11 auto-publishes. | A11 has no platform API access; the PublisherWorker is the only thing that can publish, and only on owner Publish Approval. |
| R-10 | Resolve API methods are invented by the LLM. | Resolve Controller uses an allow-list of verified methods only (verified on-station in Phase 3); LLM never calls Resolve directly. |

---

## 8. UNKNOWN items (must be verified before Phase 2 / Phase 3)

- The exact installed DaVinci Resolve version on the editing workstation (affects which Fusion macros and scripting methods exist).
- The exact Fusion macro library available on the editing workstation (affects A05 template references).
- The exact image-generation API the owner has chosen (model name, endpoint, auth) — A09 needs this configured before its first run.
- The exact LLM provider/model the owner has chosen for the shared AI client (provider, model_id, API key) — Phase 2 must pin this in `agent_configs`.
- The platform API credentials (YouTube Data API, Facebook Graph, Instagram Graph) — only needed in Phase 6; can be deferred; manual-delivery path exists.
- Whether the owner wants 2FA on owner-role logins (not required by the prompt; deferred).

---

## 9. Phase 1 exit (agent layer)

- 11 agents inventoried with role, prompt, inputs, outputs, tools, permissions, validation, error handling, approval gate, source-of-truth rule, and reuse/modify/replace decision: **DONE**.
- Capability gaps and risks identified: **DONE**.
- No agents created, no configs committed, no prompts stored in DB: **DONE** (constraint honored).

**Phase 1 agent inventory is complete. Awaiting owner approval before Phase 2 builds the shared agent framework.**
