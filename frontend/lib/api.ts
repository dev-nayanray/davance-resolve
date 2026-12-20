/** API client — thin wrapper around fetch with JWT auth and refresh. */

const API_BASE = "/api";

function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("access_token");
}

export function setTokens(access: string, refresh: string) {
  if (typeof window === "undefined") return;
  localStorage.setItem("access_token", access);
  localStorage.setItem("refresh_token", refresh);
}

export function clearTokens() {
  if (typeof window === "undefined") return;
  localStorage.removeItem("access_token");
  localStorage.removeItem("refresh_token");
}

export function getRole(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("role");
}

async function refreshAccessToken(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  const refresh = localStorage.getItem("refresh_token");
  if (!refresh) return false;
  try {
    const resp = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
    });
    if (!resp.ok) return false;
    const data = await resp.json();
    setTokens(data.access_token, data.refresh_token);
    return true;
  } catch {
    return false;
  }
}

async function request(path: string, options: RequestInit = {}): Promise<Response> {
  const token = getToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  let resp = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (resp.status === 401 && token) {
    const refreshed = await refreshAccessToken();
    if (refreshed) {
      const newToken = getToken();
      if (newToken) headers["Authorization"] = `Bearer ${newToken}`;
      resp = await fetch(`${API_BASE}${path}`, { ...options, headers });
    }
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
  setTokens(resp.access_token, resp.refresh_token);
  if (typeof window !== "undefined") localStorage.setItem("role", resp.role);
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
  details: Record<string, unknown>;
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
  // ─── Phase 3: Media Engine ───────────────────────────────────────────────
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
  // ─── Phase 5: Renders + delivery ────────────────────────────────────────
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
  // ─── Phase 6: Publishing ────────────────────────────────────────────────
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
