/** API client — thin wrapper around fetch with JWT auth and refresh. */

const API_BASE = "/api";

/**
 * The sign-in lives in two places, neither readable by page scripts:
 * the access token in this tab's memory, and the refresh token in an
 * httpOnly cookie set by the API. Reloading a page asks the API for a new
 * access token with that cookie.
 */
export type SessionState = {
  status: "unknown" | "signed-in" | "signed-out";
  token: string | null;
  role: string | null;
  userId: number | null;
};

let session: SessionState = { status: "unknown", token: null, role: null, userId: null };
const listeners = new Set<() => void>();
let refreshing: Promise<boolean> | null = null;

/** The user id inside an access token. Used only to show or hide buttons; the API checks again. */
function userIdOf(token: string | null): number | null {
  try {
    const part = token!.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const id = Number(JSON.parse(atob(part)).sub);
    return Number.isFinite(id) ? id : null;
  } catch {
    return null;
  }
}

function setSession(next: Omit<SessionState, "userId">) {
  session = { ...next, userId: userIdOf(next.token) };
  listeners.forEach((listener) => listener());
}

export const getSession = () => session;
export const SERVER_SESSION: SessionState = { status: "unknown", token: null, role: null, userId: null };

export function subscribeSession(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getRole(): string | null {
  return session.role;
}

/** Ask for a new access token with the refresh cookie. Concurrent callers share one request. */
export function refreshSession(): Promise<boolean> {
  if (typeof window === "undefined") return Promise.resolve(false);
  // Older sign-ins kept tokens in localStorage; remove them.
  ["access_token", "refresh_token", "role"].forEach((key) => localStorage.removeItem(key));
  refreshing ||= fetch(`${API_BASE}/auth/refresh`, { method: "POST", credentials: "same-origin" })
    .then(async (resp) => {
      if (!resp.ok) {
        setSession({ status: "signed-out", token: null, role: null });
        return false;
      }
      const data = await resp.json();
      setSession({ status: "signed-in", token: data.access_token, role: data.role });
      return true;
    })
    .catch(() => {
      setSession({ status: "signed-out", token: null, role: null });
      return false;
    })
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

export async function logout() {
  await fetch(`${API_BASE}/auth/logout`, { method: "POST", credentials: "same-origin" }).catch(() => undefined);
  setSession({ status: "signed-out", token: null, role: null });
}

async function request(path: string, options: RequestInit = {}): Promise<Response> {
  if (session.status === "unknown") await refreshSession();
  // Signed out: do not send a request that can only fail. The navigation sends the user to sign in.
  if (session.status === "signed-out" && !path.startsWith("/auth/")) throw new Error("Please sign in again.");
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };
  if (session.token) headers["Authorization"] = `Bearer ${session.token}`;

  let resp = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (resp.status === 401 && !path.startsWith("/auth/") && (await refreshSession())) {
    headers["Authorization"] = `Bearer ${session.token}`;
    resp = await fetch(`${API_BASE}${path}`, { ...options, headers });
  }

  if (!resp.ok) {
    const text = await resp.text();
    let message = `HTTP ${resp.status}`;
    try {
      const j = JSON.parse(text);
      message = j.detail || j.message || message;
      if (Array.isArray(j.detail)) message = j.detail.map((d: any) => d.msg).join("; ");
    } catch {
      if (text) message = text;
    }
    throw new Error(message);
  }
  return resp;
}

export async function apiFetch<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const resp = await request(path, options);
  if (resp.status === 204) return undefined as T;
  return resp.json();
}

/** Save a protected file. A plain link cannot send the login token. */
async function download(path: string, fallbackName: string): Promise<void> {
  const resp = await request(path);
  const name = /filename="?([^";]+)"?/.exec(resp.headers.get("content-disposition") || "")?.[1];
  const url = URL.createObjectURL(await resp.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name || fallbackName;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export async function login(email: string, password: string) {
  const resp = await apiFetch<{ access_token: string; refresh_token: string; role: string }>(
    "/auth/login",
    { method: "POST", body: JSON.stringify({ email, password }) },
  );
  setSession({ status: "signed-in", token: resp.access_token, role: resp.role });
  return resp;
}

// ─── Types ──────────────────────────────────────────────────────────────────

export interface Project {
  id: string;
  name: string;
  slug: string;
  type: string;
  status: string;
  owner_id: number | null;
  target_duration: number | null;
  aspect_ratio: string | null;
  frame_rate: number | null;
  resolution: string | null;
  created_at: string;
  updated_at: string;
  operating_mode: Mode;
  root_path: string | null;
  paused_at: string | null;
  tasks?: Task[];
}

export interface Task {
  id: string;
  stage: number;
  stage_name: string;
  agent_id: string | null;
  status: string;
  retry_count: number;
  cost_usd: number;
  error: string | null;
  heartbeat_at: string | null;
  /** One of the eight owner-facing statuses, or SUPERSEDED / CANCELLED. */
  work_status: string;
  responsible: string | null;
  mode_override: Mode | null;
  hold_reason: string | null;
  can_retry: boolean;
  can_start: boolean;
  input_version: string | null;
  can_stop: boolean;
  assigned_to: number | null;
  lock: LockInfo | null;
}

export interface LockInfo {
  user_id: number;
  name: string | null;
  since: string | null;
  expires_at: string;
  note: string | null;
}

export interface Preview {
  kind: "image" | "audio" | "video";
  url: string;
  label: string;
  caption: string;
  group: string;
}

export interface TaskListItem {
  id: string;
  project_id: string;
  project_name: string;
  stage: number;
  stage_name: string;
  responsible: string | null;
  status: string;
  work_status: string;
  assigned_to: number | null;
  cost_usd: number;
  error: string | null;
  hold_reason: string | null;
  lock: LockInfo | null;
  updated_at: string;
}

export interface HistoryItem {
  event_type: string;
  from_state: string | null;
  to_state: string | null;
  by: string | null;
  reason: string | null;
  created_at: string;
}

export interface TaskDetail extends TaskListItem {
  agent_id: string | null;
  input_version: string | null;
  retry_count: number;
  attempt_count: number;
  mode_override: Mode | null;
  created_at: string;
  output: Record<string, any> | null;
  events: HistoryItem[];
  errors: HistoryItem[];
  versions: { id: string; status: string; input_version: string | null; created_at: string }[];
}

export interface CostLine {
  key: string;
  label: string;
  cost_usd: number;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
}

export interface Costs {
  total_usd: number;
  ai_calls: number;
  providers: string[];
  by_project: CostLine[];
  by_agent: CostLine[];
  by_model: CostLine[];
  caps: { agent_id: string; cost_cap_per_project_usd: number }[];
  ai_month: AIMonth;
}

export interface AIMonth {
  provider: string;
  model: string | null;
  month_start: string;
  limit_usd: number;
  spent_usd: number;
  calls: number;
  failed: number;
  refused: number;
  in_flight: number;
  by_model: { model: string; cost_usd: number; calls: number }[];
}

// ─── Shots and plan (Phase 6) ─────────────────────────────────────────────

export type Verdict = "keep" | "check" | "reject";

export interface Shot {
  sha256: string;
  file_name: string;
  duration_seconds: number;
  resolution: string;
  camera: string | null;
  profile: string | null;
  verdict: Verdict | null;
  score: number | null;
  reasons: string[];
  measures: Record<string, any> | null;
  near_duplicate_of: string | null;
  frame_url: string | null;
  label: "GOOD" | "BAD" | null;
  label_note: string | null;
  labelled_at: string | null;
}

export interface AgreementPair {
  project_id: string;
  project_name: string;
  sha256: string;
  name: string;
  verdict: string;
  label: string;
  reasons: string[];
  note: string | null;
}

export interface Agreement {
  labelled: number;
  table: Record<"keep" | "check" | "reject" | "none", { GOOD: number; BAD: number }>;
  decided_by_agent: number;
  agreed: number;
  agreement: number | null;
  kept_but_you_said_bad: AgreementPair[];
  rejected_but_you_said_good: AgreementPair[];
  check: AgreementPair[];
  target: number;
}

export interface ShotsOverview {
  project_id: string;
  project_name: string;
  analysed_at: string | null;
  output_id: number | null;
  shots: Shot[];
  agreement: Agreement;
}

export interface ScriptLine {
  kind: "fact" | "interpretation" | "legend" | "disputed";
  text: string;
  finding: string;
  sources: string[];
}

// ─── Edit and grade (Phase 7) ───────────────────────────────────────────

export interface EditEvent {
  source_file_id: string;
  file: string;
  in: number;
  out: number;
  start: number;
  seconds: number;
  role: string;
  section: string;
  camera_angle?: string;
}

export interface EditCut {
  aspect: string;
  seconds: number;
  target_seconds?: number;
  tracks: { V1: EditEvent[]; V2: EditEvent[]; A1: EditEvent[] };
  transitions: { at: number; between: string[]; type?: string }[];
  notes?: string[];
  note?: string | null;
  rule?: string;
  framing?: string;
}

export interface EditClip {
  source_file_id: string;
  file: string;
  role: string;
  role_source: string;
  score: number;
  recorded_at: string | null;
  camera: string | null;
  pinned_to: string | null;
  in_main_timeline: boolean;
  range: [number, number];
}

export interface Edit {
  made_by: string;
  clips: EditClip[];
  multicam: { group: number; angles: { file: string; camera: string | null; offset_seconds: number }[]; sync: string }[];
  sections: { id: string; title: string; target_seconds: number; seconds: number }[];
  main: EditCut;
  highlight: EditCut;
  short: EditCut;
  missing_shots: { section: string; title?: string; panel?: string; reason: string; [key: string]: unknown }[];
  left_out_by_you: { file: string; reason: string }[];
  overrides_applied: string[];
}

export interface EditChange {
  role: "A_ROLL" | "B_ROLL" | "EXCLUDE" | null;
  panel: string | null;
  in_seconds: number | null;
  out_seconds: number | null;
  note: string | null;
  changed_at: string;
}

export interface GradeNode {
  index: number;
  name: string;
  cdl?: { slope: number[]; offset: number[]; power: number[]; saturation: number };
  lut?: string;
}

export interface GradeClip {
  source_file_id: string;
  file: string;
  camera: string;
  log_lut: string | null;
  nodes: GradeNode[];
  reasons: string[];
  at_limit: string[];
  qc: {
    passed: boolean;
    problems: string[];
    before?: Record<string, number>;
    after?: Record<string, number>;
  };
}

export interface Grade {
  look: string;
  look_title: string;
  look_lut: string | null;
  reference_camera: string | null;
  cameras: { camera: string; clips: number; reference: boolean; luma_before: number | null; luma_after: number | null;
    difference_to_reference?: number; matched?: boolean }[];
  clips: GradeClip[];
  node_plan: { index: number; name: string; what: string }[];
  limits: string[];
}

export interface EditOverview {
  project_id: string;
  project_name: string;
  edit: Edit | null;
  version: number;
  versions: { version: number; output_id: number; made_at: string; has_edit: boolean; changes_applied: number; main_seconds: number | null }[];
  sections: { id: string; title: string }[];
  changes: Record<string, EditChange>;
  clips: { sha256: string; file_name: string; duration_seconds: number; speech: boolean | null; speech_detail: string | null;
    camera: string | null }[];
  timelines: { version: number | null; mode: string | null; resolve_verified: boolean | null;
    items: { kind: string; name: string; aspect: string; seconds: number; dissolves?: number; v1_clips?: number; v2_clips?: number }[] };
  grade: Grade | null;
  grade_versions: { version: number; output_id: number; made_at: string }[];
  look: { current: string; lut: string | null; choices: { id: string; title: string; about: string }[] };
}

export interface EditComparison {
  a: number;
  b: number;
  edit: {
    added: { file: string; seconds: number }[];
    removed: { file: string; seconds: number }[];
    trimmed: { file: string; seconds_before: number; seconds_after: number }[];
    moved: { file: string; sections_before: string[]; sections_after: string[]; tracks_before: string[]; tracks_after: string[] }[];
    role_changes: { file: string; before: string; after: string; because: string }[];
    sections: { id: string; title: string; seconds_before: number | null; seconds_after: number }[];
    totals: Record<string, { before: number | null; after: number | null }>;
    same: boolean;
  };
  grade: { look_before: string | null; look_after: string | null; changed: { file: string }[]; same: boolean } | null;
  grade_note: string | null;
}

export interface EditChangeInput {
  role?: "A_ROLL" | "B_ROLL" | "EXCLUDE";
  panel?: string;
  in_seconds?: number;
  out_seconds?: number;
  note?: string;
}

export interface PlanOverview {
  project_id: string;
  project_name: string;
  task_id: string | null;
  made_at: string | null;
  plan: ProductionPlan | null;
  stored_research_version: number | null;
}

export interface ProductionPlan {
  made_by: string;
  direction: {
    title: string;
    goal: string;
    audience: string;
    tone: string;
    length_seconds: number;
    format: { aspect_ratio: string | null; frame_rate: number | null; resolution: string | null; platforms: string[] };
    research_report: { report_id: number; version: number } | null;
  };
  script: { sections: { id: string; title: string; seconds: number; purpose: string; lines: ScriptLine[] }[]; rule: string | null; credits: string[] };
  storyboard: { panel: number; section: string; seconds: number; shots_needed: string[]; narration: string | null }[];
  schedule: { step: number; name: string; done_by: string; your_approval: boolean }[];
  warnings: string[];
}

// ─── Research ─────────────────────────────────────────────────────────────

export type SourceCheck = "UNCHECKED" | "RELIABLE" | "QUESTIONABLE";
export type ClaimKind = "FACT" | "INTERPRETATION" | "LEGEND" | "DISPUTED";

export interface ResearchSource {
  id: number;
  name: string;
  reference: string;
  publisher: string | null;
  kind: string;
  origin: string;
  researched_on: string | null;
  verification_status: SourceCheck;
  license_type: string | null;
  usage: string;
  usage_rule: string;
  usage_restrictions: string | null;
  attribution: string | null;
  notes: string | null;
  text_chars: number;
  text_preview: string;
  text?: string | null;
  created_at: string;
  updated_at: string;
}

export type SourceInput = Partial<
  Pick<
    ResearchSource,
    "name" | "reference" | "publisher" | "kind" | "researched_on" | "verification_status" | "license_type" | "usage_restrictions" | "attribution" | "notes"
  >
> & { text?: string };

export interface ReportRow {
  id: number;
  version: number;
  topic: string | null;
  status: "QUEUED" | "RUNNING" | "DONE" | "FAILED";
  made_by: string | null;
  decision: "APPROVED" | "REJECTED" | null;
  summary: string | null;
  error: string | null;
  cost_usd: number;
  created_at: string;
  finished_at: string | null;
}

export interface ResearchClaim {
  id: string;
  text: string;
  kind: ClaimKind;
  topic: string;
  note: string;
  evidence: { source_id: number; quote: string; found: boolean | null }[];
  independent_sources?: number;
  check?: "SUPPORTED" | "SINGLE_SOURCE" | "UNCERTAIN";
  confidence?: "low" | "medium" | "high";
  review: "VERIFIED" | "WRONG" | null;
  review_note?: string | null;
  reviewed_by?: string | null;
  reason?: string;
}

export interface CopyrightRow {
  source_id: number;
  name: string;
  license_type: string | null;
  usage: string;
  may_copy: boolean;
  rule: string;
  needs_credit: boolean;
}

export interface ResearchResult {
  summary: string;
  ai_summary: string;
  claims: ResearchClaim[];
  rejected: ResearchClaim[];
  sections: Record<"facts" | "interpretations" | "legends" | "disputed" | "uncertain", string[]>;
  answers: { question: string; claims: string[]; open: boolean }[];
  open_questions: string[];
  copyright: { note: string; sources: CopyrightRow[]; credits: string[]; reference_only: string[] };
  sources: (Omit<ResearchSource, "text"> & { id: number })[];
  warnings: string[];
}

export interface ResearchReport extends ReportRow {
  brief: { topic?: string; questions?: string[]; focus?: string[]; notes?: string | null; source_ids?: number[] };
  result: ResearchResult | null;
  decision_comment: string | null;
  decided_at: string | null;
}

export interface ResearchOverview {
  project_id: string;
  project_name: string;
  wikipedia_enabled: boolean;
  licences: string[];
  sources: ResearchSource[];
  reports: ReportRow[];
  approved_report_id: number | null;
}

export interface ResearchLibrary {
  sources: {
    project_id: string;
    project_name: string;
    id: number;
    name: string;
    reference: string;
    publisher: string | null;
    license_type: string | null;
    usage: string;
    verification_status: SourceCheck;
  }[];
  findings: {
    project_id: string;
    project_name: string;
    report_id: number;
    version: number;
    claim_id: string;
    text: string;
    kind: ClaimKind;
    topic: string;
    check: string;
    review: string | null;
  }[];
}

export interface ControllerReport {
  controller_id: string;
  last_seen_at: string;
  verified: boolean;
  stand_in: boolean;
  problems: string[];
  verified_version: string | null;
  running_version: string | null;
  edition: string | null;
  connected: boolean;
  probe_generated_at: string | null;
  checks: Record<string, string>;
  features: Record<string, string>;
  path_map: boolean;
}

export interface ResolveStatus {
  commands: Record<string, number>;
  last_claimed_at: string | null;
  last_finished_at: string | null;
  last_error: string | null;
  resolve_api_verified: boolean;
  controllers: ControllerReport[];
}

export interface CompareResult {
  before_id: string;
  after_id: string;
  before_version: string | null;
  after_version: string | null;
  changes: { path: string; change: "added" | "removed" | "changed"; before: unknown; after: unknown }[];
  total_changes: number;
  unchanged: number;
}

export interface LibraryItem {
  id: number;
  project_id: string;
  project_name: string;
  folder: string;
  file_path: string;
  file_name: string;
  kind: string;
  size: number | null;
  sha256: string | null;
  rights_state: string;
  license_type: string | null;
  copies: number;
}

export interface DuplicateGroup {
  sha256: string;
  size: number | null;
  files: { project_id: string; project_name: string; file_path: string; rights_state: string }[];
}

export interface LicenceRow {
  asset_id: number;
  project_id: string;
  project_name: string;
  file_name: string;
  folder: string;
  rights_state: string;
  license_type: string | null;
  evidence_pointer: string | null;
  attribution: string | null;
  commercial_use: boolean;
  expires_at: string | null;
  warnings: { code: string; message: string }[];
}

export interface LutLibrary {
  folder: string | null;
  folder_exists: boolean;
  truncated: boolean;
  files: { name: string; file: string; type: string | null; size: number | null; title: string | null; ok: boolean; problem: string | null }[];
  recommended: { name: string; type: string; purpose: string; built_in: boolean; available: boolean; state: string; file: string | null }[];
}

export interface UserItem {
  id: number;
  email: string;
  role: string;
  display_name: string | null;
}

export interface AgentChange {
  enabled?: boolean;
  mode?: Mode | null;
  owner_verdict?: string | null;
}

export type Mode = "AUTO" | "MANUAL" | "HYBRID" | "CUSTOM";
export type Decision = "APPROVE" | "REQUEST_CHANGES" | "REJECT";

export interface PendingApproval {
  project_id: string;
  project_name: string;
  task_id: string;
  stage: number;
  stage_name: string;
  approval_type: string;
  artifact_ref: string;
  artifact_version: string;
  summary: string;
  warnings: string[];
  details: Record<string, any>;
  previews: Preview[];
  waiting_since: string;
}

export interface Asset {
  id: number;
  folder: string;
  file_path: string;
  sha256: string | null;
  size: number | null;
  rights_state: string;
  evidence_pointer: string | null;
  attribution: string | null;
  license_type: string | null;
  commercial_use: boolean;
  expires_at: string | null;
}

export interface Licence {
  id: string;
  needs_attribution: boolean;
  non_commercial: boolean;
}

export interface CatalogEntry {
  id: string;
  name: string;
  group: string;
  role: string;
  status: string;
  note: string | null;
  enabled: boolean;
  can_disable: boolean;
  mode: Mode | null;
  stages: string[];
  may_write_to: string[];
  uses_ai: boolean;
  legacy_ids: string[];
  sub_agents: { id: string; name: string; status: string; evidence: string | null; note: string | null }[];
}

export interface Approval {
  id: number;
  project_id: string;
  approval_type: string;
  artifact_ref: string;
  artifact_version: string;
  decision: string;
  comments: string | null;
  decided_by: number | null;
  decided_at: string;
}

export interface ErrorRow {
  id: number;
  project_id: string | null;
  task_id: string | null;
  error_type: string;
  message: string;
  retry_count: number;
  created_at: string;
}

// ─── API calls ──────────────────────────────────────────────────────────────

// ─── Publishing review: package, audience report, changes, decisions (Phase 9) ─

export interface ReviewKeyword {
  keyword: string;
  search_volume?: { value: number | null; source: string; detail?: string | null } | null;
  found_in?: string[];
}

export interface ReviewChapter {
  title: string;
  start_seconds: number;
  end_seconds: number;
  timecode: string;
  sections: string[];
  title_source: string;
}

export interface Estimate {
  what?: string;
  kind?: string;
  at?: number;
  timecode?: string;
  seconds?: number;
  basis: string;
}

export interface AudienceReport {
  label: string;
  length_seconds: number;
  hook: {
    first_words_at: number | null;
    cuts_in_first_15s: number;
    opening_shot: { file: string; score: number | null } | null;
    findings: Estimate[];
    suggested_opening_line: { line: string; timecode: string; why: string; basis: string } | null;
  } | null;
  retention_risks: (Estimate & { kind: string; what: string; timecode: string; seconds: number })[];
  highlights: { timecode: string; seconds: number; file: string; score: number; why: string; basis: string }[];
  shorts_ideas: { timecode: string; seconds: number; text: string; why: string; basis: string; start: number; end: number }[];
  content_performance: { available: boolean; why: string };
  engagement: { available: boolean; why: string };
  notes: string[];
}

export interface SeoPackage {
  summary: string;
  warnings: string[];
  notes: string[];
  titles: string[];
  chosen_title: string | null;
  title_sources: { title: string; source: string }[];
  description: string;
  description_source: string | null;
  keywords: ReviewKeyword[];
  tags: string[];
  tags_source: string | null;
  hashtags: string[];
  chapters: ReviewChapter[];
  chapter_check: { ready?: boolean; reasons?: string[] };
  limits: Record<string, { limit: number; length?: number; longest?: number }>;
  ai_suggestion: { provider?: string; mock?: boolean; titles?: string[]; description?: string; note?: string; error?: string } | null;
  changes_applied: string[];
  audience_report: AudienceReport;
}

export interface ReviewGate {
  status: string | null;
  task_id: string | null;
  waiting: boolean;
  artifact_ref: string | null;
  artifact_version: string | null;
  decisions: { decision: string; comments: string | null; artifact_version: string; decided_at: string | null }[];
  you_can_decide: boolean;
}

export interface PackageChange {
  field: string;
  key: string | null;
  label: string;
  value: any;
  revision: boolean;
  note: string | null;
  changed_at: string;
}

export interface ReviewOverview {
  project: { id: string; name: string; status: string };
  package: SeoPackage | null;
  package_task: { task_id: string; version: string; status: string } | null;
  seo_step: { status: string; version: string } | null;
  platform_packages: { platform: string; title: string; description: string; tags: string[]; hashtags: string[]; aspect_ratio: string | null }[];
  gates: { package: ReviewGate; publish: ReviewGate };
  versions: { task_id: string; version: string; status: string; created_at: string | null; title: string | null; changes_applied: string[]; has_output: boolean }[];
  changes: PackageChange[];
  history: (PackageChange & { cleared: boolean })[];
  delivery: {
    download: { allowed: boolean; why: string };
    mark_delivered: { allowed: boolean; why: string };
    publications: { platform: string; status: string; published_at: string | null }[];
    uploads: string;
  };
  you: { role: string; can_change: boolean; can_decide: boolean };
}

export interface PackageChangesInput {
  title?: string;
  description?: string;
  tags?: string[];
  chapter_titles?: Record<string, string>;
  require_words?: string[];
  avoid_words?: string[];
  add_keywords?: string[];
  remove_keywords?: string[];
  note?: string;
}

export interface PackageComparison {
  before: { task_id: string; version: string };
  after: { task_id: string; version: string };
  title: { before: string; after: string; changed: boolean };
  titles: { added: string[]; removed: string[] };
  description: { changed: boolean; added: string[]; removed: string[] };
  tags: { added: string[]; removed: string[] };
  hashtags: { added: string[]; removed: string[] };
  keywords: { added: string[]; removed: string[] };
  chapters: { before: string[]; after: string[]; changed: boolean };
  total_changes: number;
}

// ─── Finish: sound, subtitles, graphics, thumbnails (Phase 8) ─────────────

export interface FinishMix {
  url: string | null;
  stems: Record<string, string | null>;
  seconds: number;
  lufs: number | null;
  target_lufs?: number;
  true_peak_dbtp: number | null;
  within_target: boolean;
  preset: string;
  voice_lufs: number | null;
  music?: { file: string; ducking_db: number | null; gain_db: number; level_under_voice_db: number | null; level_between_db: number | null };
  ambient?: { file: string; pauses: number[][] };
  sfx: { file: string; at: number; reason: string }[];
  warnings: string[];
}

export interface SubtitleCue {
  index: number;
  start: number;
  end: number;
  text: string;
  lines: string[];
  cps: number;
}

export interface FinishSubtitles {
  cues: SubtitleCue[];
  problems: string[];
  timing: { status: string; cues: number; in_sync: number; median_offset_seconds: number | null; rules: Record<string, number>; source: string };
  timing_rows: { index: number; offset_seconds: number | null; covered: number; ok: boolean }[];
  languages: Record<string, { ok: boolean; provider?: string; mock?: boolean; error?: string; problems?: string[]; cues?: SubtitleCue[] }>;
  burned: boolean;
}

export interface FinishGraphic {
  kind: string;
  text: string;
  start: number;
  end: number;
  url: string | null;
  credits?: string[];
}

export interface FinishThumbnail {
  variation_id: string;
  url: string | null;
  concept: string;
  text_options: string[];
  provider?: string;
  source_seconds?: number | null;
  score?: number | null;
  checks?: { contrast_behind_text: number; panel_added: boolean; contrast_with_panel: number; size_bytes: number; text_band: string } | null;
}

export interface FinishSettings {
  music_mood?: string | null;
  music_track?: string | null;
  voice_provider?: string | null;
  narration_script?: string | null;
  narration_times?: Record<string, number> | null;
  subtitle_languages?: string[] | null;
  burn_subtitles?: string[] | null;
  people?: { name: string; role: string; match: string }[] | null;
  locations?: { name: string; lat?: number | null; lon?: number | null; section?: string | null }[] | null;
  pronunciations?: { word: string; say: string; note?: string }[] | null;
  credits?: string[] | null;
  sfx_at_sections?: boolean | null;
  thumbnail_text?: string | null;
  title?: string | null;
}

export interface FinishOverview {
  has_audio_run: boolean;
  has_graphics_run: boolean;
  clips: { file: string; measured_lufs: number | null; target_lufs: number | null;
    noise_reduction: { noise_floor_before_db: number | null; noise_floor_after_db: number | null; snr_before_db: number | null;
      snr_after_db: number | null; reduction_db: number | null; reason: string; loudness_within_1lu: boolean | null } | null }[];
  mixes: Record<string, FinishMix>;
  narration: { provider?: string; note?: string; placed?: { file: string; at: number; length: number; placement: string; draft?: boolean }[] };
  sound_library: { music?: { chosen: string | null; mood: string; reason: string }; ambient?: string | null; sfx?: string[]; not_cleared?: string[] };
  subtitles: Record<string, FinishSubtitles>;
  transcripts: { file: string; source: string | null; timing?: string; error?: string; phrases: number }[];
  pronunciation_review: { words?: { word: string; say: string; note: string; heard_at_seconds: number[]; in_script: boolean }[]; how_to_review?: string };
  graphics: Record<string, FinishGraphic[]>;
  graphics_notes: string[];
  graphics_checks: { text_contrast_worst_case?: number; contrast_needed?: number; contrast_ok?: boolean; safe_area?: string };
  manual_steps: string[];
  thumbnails: FinishThumbnail[];
  thumbnail_review: { recommended?: number; reason?: string; candidates?: number };
  audio_warnings: string[];
  audio_notes: string[];
  recordings: { sha256: string; file_name: string; transcript: { format: string; content: string; changed_at: string } | null }[];
  settings: FinishSettings;
  choices: { music_mood: string[]; voice_provider: string[]; burn_subtitles: string[] };
}

// ─── Photos (Agents 13–18) ─────────────────────────────────────

export type PhotoGateName = "plan" | "edit" | "final";
export type PhotoImage = { step: string; url: string | null; src: string | null; reasons?: string[] };
export type PhotoManualStep = { photo?: string; file?: string; step: string; how?: string; from: string };
export type PhotoRow = {
  photo: string;
  file: string;
  raw: boolean | null;
  verdict: string | null;
  kept: boolean | null;
  problems: string[];
  needs: string[];
  duplicate_of: string | null;
  metadata: Record<string, any>;
  measured: {
    sharpness: number | null;
    exposure_median: number | null;
    suggested_stops: number | null;
    cast: string | null;
    noise: number | null;
    faces: number | null;
  } | null;
  previews: PhotoImage[];
  designs: { format: string; label?: string; size?: number[]; url: string | null; src: string | null }[];
  choices: Record<string, any>;
  manual_steps: PhotoManualStep[];
  qc: { file: string; kind: string; verdict: string }[];
};
export type PhotoGate = {
  status: string | null;
  waiting: boolean;
  approved: boolean;
  artifact_ref: string | null;
  artifact_version: string | null;
  redo_steps: string[];
  decisions: { decision: string; comments: string | null; version: string; decided_at: string | null }[];
};
export type PhotosOverview = {
  project_id: string;
  steps: { stage: number; name: string; is_decision: boolean; status: string; version: string | null; summary: string | null; error: string | null; hold: string | null }[];
  photos: PhotoRow[];
  project_choices: Record<string, any>;
  manual_steps: PhotoManualStep[];
  engine: string | null;
  notes: string[];
  gates: Record<PhotoGateName, PhotoGate>;
  export: {
    files: { file: string; kind: string | null; format: string | null; width: number | null; height: number | null; url: string | null; src: string | null }[];
    settings: Record<string, any> | null;
    skipped: any[];
  };
  qc: { status: string | null; counts: Record<string, number> | null; originals: { photo: string; unchanged: boolean }[] | null; summary: string | null };
  delivery: { allowed: boolean; why: string | null };
  history: { photo: string; field: string; value: any; cleared: boolean; note: string | null; changed_by: number | null; changed_at: string }[];
  options: { fields: Record<string, string>; formats: Record<string, string>; looks: Record<string, string>; export_formats: string[] };
  you: { role: string; can_change: boolean; can_decide: boolean };
};

export const api = {
  login,
  me: () => apiFetch<{ id: number; email: string; role: string }>("/auth/me"),
  listProjects: (status?: string) =>
    apiFetch<Project[]>(`/projects${status ? `?status_filter=${status}` : ""}`),
  getProject: (id: string) => apiFetch<Project>(`/projects/${id}`),
  createProject: (data: {
    name: string;
    type: string;
    target_duration?: number;
    aspect_ratio?: string;
    frame_rate?: number;
    resolution?: string;
    operating_mode?: Mode;
  }) => apiFetch<Project>("/projects", { method: "POST", body: JSON.stringify(data) }),
  advanceProject: (id: string) =>
    apiFetch<{ advanced: number; waiting: string[] }>(`/projects/${id}/advance`, { method: "POST" }),
  setProjectMode: (id: string, mode: Mode) =>
    apiFetch<Project>(`/projects/${id}/mode`, { method: "PATCH", body: JSON.stringify({ mode }) }),
  restartProject: (id: string, stage: number, reason: string) =>
    apiFetch<Project>(`/projects/${id}/restart`, { method: "POST", body: JSON.stringify({ stage, reason }) }),
  pauseProject: (id: string, reason = "") =>
    apiFetch<Project>(`/projects/${id}/pause`, { method: "POST", body: JSON.stringify({ reason }) }),
  resumeProject: (id: string) => apiFetch<Project>(`/projects/${id}/resume`, { method: "POST" }),
  stopTask: (id: string, reason: string) =>
    apiFetch(`/tasks/${id}/stop`, { method: "POST", body: JSON.stringify({ reason }) }),
  assignTask: (id: string, userId: number | null) =>
    apiFetch(`/tasks/${id}/assign`, { method: "PATCH", body: JSON.stringify({ user_id: userId }) }),
  listTasks: (filters: { component?: string; status?: string; assigned_to_me?: boolean; limit?: number } = {}) =>
    apiFetch<TaskListItem[]>(
      `/tasks?${new URLSearchParams(Object.entries(filters).filter(([, v]) => v !== undefined && v !== "" && v !== false).map(([k, v]) => [k, String(v)]))}`,
    ),
  getTask: (id: string) => apiFetch<TaskDetail>(`/tasks/${id}`),
  listUsers: () => apiFetch<UserItem[]>("/users"),
  lockTask: (id: string, note = "", hours?: number) =>
    apiFetch(`/tasks/${id}/lock`, { method: "POST", body: JSON.stringify({ note, hours }) }),
  unlockTask: (id: string) => apiFetch(`/tasks/${id}/lock`, { method: "DELETE" }),
  compareTasks: (id: string, other: string) => apiFetch<CompareResult>(`/tasks/${id}/compare?other=${encodeURIComponent(other)}`),
  libraryAssets: (filters: { q?: string; kind?: string; rights?: string; folder?: string; limit?: number; offset?: number }) =>
    apiFetch<{ items: LibraryItem[]; total: number }>(
      `/library/assets?${new URLSearchParams(Object.entries(filters).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)]))}`,
    ),
  duplicates: () => apiFetch<DuplicateGroup[]>("/library/duplicates"),
  licenceRegistry: (onlyProblems = false) => apiFetch<LicenceRow[]>(`/library/licences${onlyProblems ? "?only_problems=true" : ""}`),
  lutLibrary: () => apiFetch<LutLibrary>("/library/luts"),
  costs: () => apiFetch<Costs>("/dashboard/costs"),
  resolveStatus: () => apiFetch<ResolveStatus>("/dashboard/resolve"),
  startTask: (id: string) => apiFetch(`/tasks/${id}/start`, { method: "POST" }),
  retryTask: (id: string) => apiFetch(`/tasks/${id}/retry`, { method: "POST" }),
  setTaskMode: (id: string, mode: Mode | null) =>
    apiFetch(`/tasks/${id}/mode`, { method: "PATCH", body: JSON.stringify({ mode }) }),
  pendingApprovals: (projectId?: string) =>
    apiFetch<PendingApproval[]>(`/approvals/pending${projectId ? `?project_id=${projectId}` : ""}`),
  agentCatalog: () => apiFetch<CatalogEntry[]>("/agents/catalog"),
  updateAgent: (id: string, data: AgentChange) =>
    apiFetch<CatalogEntry>(`/agents/catalog/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  listLicences: () => apiFetch<Licence[]>("/dashboard/licences"),
  listApprovals: (projectId?: string) =>
    apiFetch<Approval[]>(`/approvals${projectId ? `?project_id=${projectId}` : ""}`),
  recordApproval: (data: {
    project_id: string;
    approval_type: string;
    artifact_ref: string;
    artifact_version: string;
    decision: Decision;
    comments?: string;
  }) => apiFetch<Approval>("/approvals", { method: "POST", body: JSON.stringify(data) }),
  listErrors: (projectId?: string) =>
    apiFetch<ErrorRow[]>(`/errors${projectId ? `?project_id=${projectId}` : ""}`),
  listAgentConfigs: () => apiFetch<any[]>("/agents"),
  // ─── Media ───────────────────────────────────────────────
  listAssets: (projectId: string) => apiFetch<Asset[]>(`/projects/${projectId}/assets`),
  mediaIntake: (projectId: string, projectRoot: string) =>
    apiFetch<any>(`/projects/${projectId}/media_intake`, {
      method: "POST",
      body: JSON.stringify({ project_root: projectRoot }),
    }),
  updateAssetRights: (
    projectId: string,
    assetId: number,
    data: { license_type?: string; evidence_pointer?: string; commercial_use?: boolean; attribution?: string; expires_at?: string },
  ) =>
    apiFetch<any>(`/projects/${projectId}/assets/${assetId}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  // ─── Renders + delivery ────────────────────────────────────────
  listRenders: (projectId: string) => apiFetch<any[]>(`/projects/${projectId}/renders`),
  dispatchRender: (projectId: string, data: { preset: string; source_clip_path?: string; exports_root?: string; produce_corrupt?: boolean; produce_zero_frames?: boolean }) =>
    apiFetch<any>(`/projects/${projectId}/renders/dispatch`, { method: "POST", body: JSON.stringify(data) }),
  runPostRenderQC: (projectId: string, renderId: number, expectedDuration?: number) =>
    apiFetch<any>(`/projects/${projectId}/renders/post_render_qc`, {
      method: "POST",
      body: JSON.stringify({ render_id: renderId, expected_duration: expectedDuration }),
    }),
  generateDeliveryReport: (projectId: string) =>
    apiFetch<{ report_path: string; render_count: number; approval_count: number }>(`/projects/${projectId}/renders/delivery_report`, { method: "POST" }),
  downloadRender: (projectId: string, renderId: number) =>
    download(`/projects/${projectId}/renders/${renderId}/download`, `render-${renderId}.mp4`),
  renderProgress: (projectId: string, renderId: number) =>
    apiFetch<any>(`/projects/${projectId}/renders/${renderId}/progress`),
  cancelRender: (projectId: string, renderId: number) =>
    apiFetch<any>(`/projects/${projectId}/renders/${renderId}/cancel`, { method: "POST" }),
  // ─── Publishing ────────────────────────────────────────────────
  getPackages: (projectId: string) =>
    apiFetch<any>(`/projects/${projectId}/publishing/packages`),
  listPublications: (projectId: string) =>
    apiFetch<any[]>(`/projects/${projectId}/publishing`),
  markManualDelivery: (projectId: string, platform: string) =>
    apiFetch<any>(`/projects/${projectId}/publishing/manual_delivery`, {
      method: "POST",
      body: JSON.stringify({ platform }),
    }),
  downloadManualDelivery: (projectId: string) =>
    download(`/projects/${projectId}/publishing/manual_delivery/download`, "manual-delivery.zip"),
  // ─── Shots and plan ──────────────────────────────────────────
  shots: (projectId: string) => apiFetch<ShotsOverview>(`/projects/${projectId}/shots`),
  labelShot: (projectId: string, sha256: string, label: "GOOD" | "BAD" | null, note = "") =>
    apiFetch<Shot>(`/projects/${projectId}/shots/${sha256}/label`, { method: "POST", body: JSON.stringify({ label, note }) }),
  shotAgreement: () => apiFetch<Agreement>("/shots/agreement"),
  productionPlan: (projectId: string) =>
    apiFetch<PlanOverview>(
      `/projects/${projectId}/plan`,
    ),
  // ─── Edit and grade ──────────────────────────────────────────
  edit: (projectId: string) => apiFetch<EditOverview>(`/projects/${projectId}/edit`),
  setEditChange: (projectId: string, sha256: string, change: EditChangeInput) =>
    apiFetch<any>(`/projects/${projectId}/edit/changes/${sha256}`, { method: "PUT", body: JSON.stringify(change) }),
  clearEditChange: (projectId: string, sha256: string) =>
    apiFetch<any>(`/projects/${projectId}/edit/changes/${sha256}`, { method: "DELETE" }),
  compareEdits: (projectId: string, a: number, b: number) =>
    apiFetch<EditComparison>(`/projects/${projectId}/edit/compare?a=${a}&b=${b}`),
  setLook: (projectId: string, look: string, lookLut: string | null) =>
    apiFetch<any>(`/projects/${projectId}/edit/look`, { method: "PUT", body: JSON.stringify({ look, look_lut: lookLut }) }),
  // ─── Publishing review ────────────────────────────────────────
  review: (projectId: string) => apiFetch<ReviewOverview>(`/projects/${projectId}/review`),
  setPackageChanges: (projectId: string, changes: PackageChangesInput) =>
    apiFetch<any>(`/projects/${projectId}/review/changes`, { method: "PUT", body: JSON.stringify(changes) }),
  requestRevision: (projectId: string, changes: PackageChangesInput & { comment: string }) =>
    apiFetch<any>(`/projects/${projectId}/review/revision`, { method: "POST", body: JSON.stringify(changes) }),
  decidePackage: (projectId: string, gate: "package" | "publish", decision: "APPROVE" | "REJECT", comment = "") =>
    apiFetch<any>(`/projects/${projectId}/review/decision`, { method: "POST", body: JSON.stringify({ gate, decision, comment }) }),
  comparePackages: (projectId: string, a: string, b: string) =>
    apiFetch<PackageComparison>(`/projects/${projectId}/review/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`),
  // ─── Photos ───────────────────────────────────────────────────
  photos: (projectId: string) => apiFetch<PhotosOverview>(`/projects/${projectId}/photos`),
  setPhotoChoices: (projectId: string, photo: string, changes: Record<string, any>, note?: string) =>
    apiFetch<any>(`/projects/${projectId}/photos/choices`, { method: "PUT", body: JSON.stringify({ photo, changes, note }) }),
  photoRevision: (projectId: string, gate: PhotoGateName, comment: string, redo?: string) =>
    apiFetch<any>(`/projects/${projectId}/photos/revision`, { method: "POST", body: JSON.stringify({ gate, comment, redo }) }),
  decidePhotos: (projectId: string, gate: PhotoGateName, decision: "APPROVE" | "REJECT", comment = "") =>
    apiFetch<any>(`/projects/${projectId}/photos/decision`, { method: "POST", body: JSON.stringify({ gate, decision, comment }) }),
  /** A file link from the photos overview (`url`): the API checks access on each request. */
  downloadPhotoFile: (url: string, name: string) => download(url, name),
  downloadPhotoDelivery: (projectId: string) => download(`/projects/${projectId}/photos/download`, "photos.zip"),
  // ─── Finish ───────────────────────────────────────────────────
  finish: (projectId: string) => apiFetch<FinishOverview>(`/projects/${projectId}/finish`),
  setFinishSettings: (projectId: string, settings: FinishSettings) =>
    apiFetch<any>(`/projects/${projectId}/finish/settings`, { method: "PUT", body: JSON.stringify(settings) }),
  setTranscript: (projectId: string, sha256: string, format: "srt" | "vtt" | "text", content: string) =>
    apiFetch<any>(`/projects/${projectId}/finish/transcripts/${sha256}`, { method: "PUT", body: JSON.stringify({ format, content }) }),
  clearTranscript: (projectId: string, sha256: string) =>
    apiFetch<any>(`/projects/${projectId}/finish/transcripts/${sha256}`, { method: "DELETE" }),
  downloadSubtitles: (projectId: string, kind: string, language: string, format: "srt" | "vtt") =>
    download(`/projects/${projectId}/finish/subtitles/${kind}?language=${encodeURIComponent(language)}&format=${format}`,
      `${kind}.${language}.${format}`),
  // ─── Research ─────────────────────────────────────────────────
  research: (projectId: string) => apiFetch<ResearchOverview>(`/projects/${projectId}/research`),
  addResearchSource: (projectId: string, data: SourceInput) =>
    apiFetch<ResearchSource>(`/projects/${projectId}/research/sources`, { method: "POST", body: JSON.stringify(data) }),
  addWikipediaSource: (projectId: string, title: string) =>
    apiFetch<ResearchSource>(`/projects/${projectId}/research/sources/wikipedia`, { method: "POST", body: JSON.stringify({ title }) }),
  getResearchSource: (projectId: string, sourceId: number) =>
    apiFetch<ResearchSource>(`/projects/${projectId}/research/sources/${sourceId}`),
  editResearchSource: (projectId: string, sourceId: number, data: SourceInput) =>
    apiFetch<ResearchSource>(`/projects/${projectId}/research/sources/${sourceId}`, { method: "PATCH", body: JSON.stringify(data) }),
  startResearchReport: (
    projectId: string,
    data: { topic: string; questions: string[]; focus: string[]; notes?: string; source_ids: number[] },
  ) => apiFetch<ResearchReport>(`/projects/${projectId}/research/reports`, { method: "POST", body: JSON.stringify(data) }),
  getResearchReport: (projectId: string, reportId: number) =>
    apiFetch<ResearchReport>(`/projects/${projectId}/research/reports/${reportId}`),
  reviewResearchClaim: (projectId: string, reportId: number, claimId: string, review: "VERIFIED" | "WRONG" | null, note = "") =>
    apiFetch<ResearchReport>(`/projects/${projectId}/research/reports/${reportId}/claims/${claimId}/review`, {
      method: "POST",
      body: JSON.stringify({ review, note }),
    }),
  decideResearchReport: (projectId: string, reportId: number, decision: "APPROVED" | "REJECTED", comment = "") =>
    apiFetch<ResearchReport>(`/projects/${projectId}/research/reports/${reportId}/decision`, {
      method: "POST",
      body: JSON.stringify({ decision, comment }),
    }),
  exportResearchReport: (projectId: string, reportId: number, version: number) =>
    download(`/projects/${projectId}/research/reports/${reportId}/export`, `research_report_v${String(version).padStart(2, "0")}.md`),
  researchLibrary: (q = "", kind = "") =>
    apiFetch<ResearchLibrary>(`/library/research?${new URLSearchParams(Object.entries({ q, kind }).filter(([, v]) => v))}`),
  // ─── Task 08: Dashboard stats ──────────────────────────────────────────
  dashboardStats: () =>
    apiFetch<{
      active_projects: number;
      running_tasks: number;
      pending_approvals: number;
      failed_tasks: number;
      total_projects: number;
      total_cost_usd: number;
    }>("/dashboard/stats"),
};
