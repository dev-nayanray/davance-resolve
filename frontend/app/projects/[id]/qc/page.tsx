"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type Project } from "../../../../lib/api";
import { currentTask } from "../../../../lib/workflow";

/**
 * QC Reports page: pre-render QC (stage 14), the render (stage 15),
 * post-render QC (stage 16) and the delivery report. The owner dispatches a render, runs post-render QC,
 * and downloads the delivery report (PDF in 13_Reports/).
 *
 * The Final Render Approval (stage 17) is recorded via the Approvals
 * page; the owner approves the exact render version.
 */
export default function ProjectQCPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id as string;
  const [project, setProject] = useState<Project | null>(null);
  const [renders, setRenders] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dispatching, setDispatching] = useState(false);
  const [qcRunning, setQcRunning] = useState<number | null>(null);
  const [reportGen, setReportGen] = useState(false);
  const [reportPath, setReportPath] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [p, rs] = await Promise.all([api.getProject(projectId), api.listRenders(projectId)]);
      setProject(p);
      setRenders(rs);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    return () => clearTimeout(timeout);
  }, [load]);

  async function dispatchRender(preset: string) {
    setDispatching(true);
    setError(null);
    try {
      await api.dispatchRender(projectId, { preset });
      await load();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setDispatching(false);
    }
  }

  async function runQC(renderId: number) {
    setQcRunning(renderId);
    setError(null);
    try {
      const result = await api.runPostRenderQC(projectId, renderId);
      setRenders((prev) => prev.map((r) => (r.id === renderId ? { ...r, qc_status: result.qc_status } : r)));
      await load();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setQcRunning(null);
    }
  }

  async function genReport() {
    setReportGen(true);
    setError(null);
    try {
      const result = await api.generateDeliveryReport(projectId);
      setReportPath(result.report_path);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setReportGen(false);
    }
  }

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (!project) return <p className="error-text">{error || "Project not found."}</p>;

  const preQcTask = currentTask(project, 14);
  const postQcTask = currentTask(project, 16);
  const renderTask = currentTask(project, 15);

  const qcStatusBadge = (status: string | undefined | null) => {
    if (!status) return "status-PENDING";
    const map: Record<string, string> = {
      PASS: "status-APPROVED",
      PASS_WITH_WARNINGS: "status-WAITING_APPROVAL",
      FAIL: "status-FAILED",
      NEEDS_OWNER_REVIEW: "status-NEEDS_REVIEW",
      SUCCEEDED: "status-APPROVED",
      PENDING: "status-PENDING",
      QUEUED: "status-QUEUED",
      RUNNING: "status-RUNNING",
      WAITING_APPROVAL: "status-WAITING_APPROVAL",
    };
    return map[status] || "status-PENDING";
  };

  return (
    <div>
      <div style={{ marginBottom: "1rem" }}>
        <Link href={`/projects/${projectId}`} style={{ fontSize: "0.85rem" }}>
          ← Back to {project.name}
        </Link>
      </div>
      <h1 style={{ fontSize: "1.5rem", fontWeight: 700, marginBottom: "0.25rem" }}>
        QC Reports — {project.name}
      </h1>
      <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginBottom: "1.5rem" }}>
        Pre-render QC (step 14) → Render (step 15) → Post-render QC (step 16) → Final Render Approval (step 17) → Delivery report.
      </p>

      {error && <p role="alert" className="error-text" style={{ marginBottom: "1rem" }}>{error}</p>}

      <div style={{ display: "grid", gap: "1rem" }}>
        <QCCard
          title="Pre-render QC"
          stage={14}
          task={preQcTask}
          badge={qcStatusBadge}
          description="Timeline-level checks: resolution, frame rate, aspect ratio, missing media, audio tracks, codec consistency, rights cleared."
        />

        {/* ─── Render pipeline ─────────────────────────────────────── */}
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.5rem" }}>
            <h2 style={{ fontSize: "1rem", fontWeight: 600 }}>
              Render <span style={{ color: "var(--muted)", fontWeight: 400, fontSize: "0.8rem" }}>(stage 13)</span>
            </h2>
            <div style={{ display: "flex", gap: "0.5rem" }}>
              <button className="btn" onClick={() => dispatchRender("youtube_16x9")} disabled={dispatching}>
                {dispatching ? "Rendering…" : "Dispatch YouTube 16:9"}
              </button>
              <button className="btn" onClick={() => dispatchRender("shorts_9x16")} disabled={dispatching}>
                Shorts 9:16
              </button>
              <button className="btn" onClick={() => dispatchRender("master")} disabled={dispatching}>
                Master (ProRes)
              </button>
            </div>
          </div>
          {renderTask && (
            <p style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
              Workflow render task: <span className={`status-badge ${qcStatusBadge(renderTask.status)}`}>{renderTask.status}</span>
            </p>
          )}

          {renders.length === 0 ? (
            <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginTop: "0.5rem" }}>
              No renders yet. Dispatch a render with the buttons above.
            </p>
          ) : (
            <div style={{ display: "grid", gap: "0.4rem", marginTop: "0.5rem" }}>
              {renders.map((r) => (
                <div
                  key={r.id}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: "0.5rem",
                    padding: "0.6rem 0.75rem",
                    display: "flex",
                    alignItems: "center",
                    gap: "0.75rem",
                    flexWrap: "wrap",
                  }}
                >
                  <div style={{ flex: "1 1 200px", minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: "0.85rem" }}>{r.filename}</div>
                    <div style={{ fontSize: "0.7rem", color: "var(--muted)" }}>
                      {r.preset} · v{String(r.version).padStart(2, "0")} ·
                      {r.width}×{r.height} · {r.duration_seconds?.toFixed(1)}s ·
                      {(r.size / 1024 / 1024).toFixed(1)} MB ·
                      sha: {r.sha256?.slice(0, 12) || "—"}…
                    </div>
                  </div>
                  <span className={`status-badge ${qcStatusBadge(r.qc_status)}`}>
                    {r.qc_status || "NO_QC"}
                  </span>
                  <button
                    className="btn"
                    style={{ fontSize: "0.75rem", padding: "0.25rem 0.5rem" }}
                    onClick={() => runQC(r.id)}
                    disabled={qcRunning === r.id}
                  >
                    {qcRunning === r.id ? "QC running…" : "Run post-render QC"}
                  </button>
                  <button
                    className="btn"
                    style={{ fontSize: "0.75rem", padding: "0.25rem 0.5rem" }}
                    onClick={() => api.downloadRender(projectId, r.id).catch((e) => setError(e.message))}
                  >
                    Download
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        <QCCard
          title="Post-render QC"
          stage={16}
          task={postQcTask}
          badge={qcStatusBadge}
          description="Rendered-file checks: file exists, resolution, frame rate, aspect ratio, duration, audio sync, black frames, freeze frames, render completion (first/middle/last non-black), loudness (pyloudnorm), true peak, corrupt-file decode test, sha256 checksum."
        />

        {/* ─── Delivery report ─────────────────────────────────────── */}
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.5rem" }}>
            <h2 style={{ fontSize: "1rem", fontWeight: 600 }}>
              Delivery Report <span style={{ color: "var(--muted)", fontWeight: 400, fontSize: "0.8rem" }}>(after Final Render Approval)</span>
            </h2>
            <button className="btn btn-primary" onClick={genReport} disabled={reportGen}>
              {reportGen ? "Generating…" : "Generate delivery report (PDF)"}
            </button>
          </div>
          <p style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
            Summarizes the project, renders, post-render QC reports, rights report, and approval
            history into a PDF in 13_Reports/. Owner-only.
          </p>
          {reportPath && (
            <div style={{ fontSize: "0.8rem", marginTop: "0.5rem", color: "var(--accent)" }}>
              Generated: {reportPath}
            </div>
          )}
        </div>

        <div style={{ marginTop: "0.5rem" }} className="card">
          <h2 style={{ fontSize: "0.95rem", fontWeight: 600, marginBottom: "0.5rem" }}>
            QC failure handling
          </h2>
          <ul style={{ fontSize: "0.85rem", color: "var(--muted)", lineHeight: 1.6 }}>
            <li>A QC FAIL creates a correction task for the responsible agent (A02 / A03 / A04 / A05 / A06 / Resolve Controller).</li>
            <li>After 2 failed correction rounds, the task moves to NEEDS_REVIEW.</li>
            <li>Rights failures follow a SEPARATE path: route to A08 for asset replacement / evidence.</li>
            <li>QC PASS_WITH_WARNINGS allows the render to proceed; the owner is notified.</li>
            <li>The publicly-reported AddRenderJob zero-frame HEVC bug is caught by the render_complete check (first/middle/last frames must be non-black).</li>
          </ul>
        </div>
      </div>
    </div>
  );
}

function QCCard({
  title,
  stage,
  task,
  badge,
  description,
}: {
  title: string;
  stage: number;
  task: any;
  badge: (s: string) => string;
  description: string;
}) {
  return (
    <div className="card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.5rem" }}>
        <h2 style={{ fontSize: "1rem", fontWeight: 600 }}>
          {title} <span style={{ color: "var(--muted)", fontWeight: 400, fontSize: "0.8rem" }}>(step {stage})</span>
        </h2>
        {task ? (
          <span className={`status-badge ${badge(task.status)}`}>{task.status}</span>
        ) : (
          <span className="status-badge status-PENDING">NOT_STARTED</span>
        )}
      </div>
      <p style={{ fontSize: "0.8rem", color: "var(--muted)", marginBottom: "0.5rem" }}>{description}</p>
      {task?.error && (
        <div style={{ fontSize: "0.8rem", color: "#fca5a5", padding: "0.5rem", background: "var(--background)", borderRadius: "0.4rem", whiteSpace: "pre-line" }}>
          {task.error}
        </div>
      )}
      {task && task.retry_count > 0 && (
        <div style={{ fontSize: "0.75rem", color: "var(--muted)", marginTop: "0.25rem" }}>
          retries: {task.retry_count} · cost: ${task.cost_usd.toFixed(4)}
        </div>
      )}
    </div>
  );
}
