"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type Project, type Task } from "../../../lib/api";

const STAGE_LABELS: Record<number, string> = {
  1: "Project Intake",
  2: "Media Scan",
  3: "Rights Intake",
  4: "Footage Analysis",
  5: "Editing Plan",
  6: "Editing Plan Approval",
  7: "Resolve Timeline",
  8: "Color",
  9: "Color Approval",
  10: "Fusion",
  11: "Audio",
  12: "Audio Approval",
  13: "Final Rights Review",
  14: "Pre-render QC",
  15: "Render",
  16: "Post-render QC",
  17: "Final Render Approval",
  18: "Thumbnail",
  19: "SEO",
  20: "Social Publishing Package",
  21: "Package Approval",
  22: "Publish Approval",
  23: "Publishing / Manual Delivery",
  24: "Final Delivery",
};

export default function ProjectTimelinePage() {
  const params = useParams();
  const projectId = params.id as string;
  const [project, setProject] = useState<Project | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [advancing, setAdvancing] = useState(false);

  const load = useCallback(async () => {
    try {
      const p = await api.getProject(projectId);
      setProject(p);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    // Auto-refresh every 5s to show live progress.
    const interval = setInterval(() => void load(), 5000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load]);

  async function advance() {
    setAdvancing(true);
    try {
      await api.advanceProject(projectId);
      await load();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setAdvancing(false);
    }
  }

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (error) return <p style={{ color: "#f87171" }}>Error: {error}</p>;
  if (!project) return <p>Project not found.</p>;

  const tasks = (project.tasks || []).slice().sort((a, b) => a.stage - b.stage);

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: "1.5rem" }}>
        <div>
          <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>{project.name}</h1>
          <div style={{ fontSize: "0.85rem", color: "var(--muted)" }}>
            {project.type} · {project.slug} · created {new Date(project.created_at).toLocaleString()}
          </div>
        </div>
        <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
          <span className={`status-badge status-${project.status}`}>{project.status}</span>
          <Link href={`/projects/${projectId}/assets`} className="btn" style={{ fontSize: "0.8rem" }}>
            Assets & Rights
          </Link>
          <Link href={`/projects/${projectId}/qc`} className="btn" style={{ fontSize: "0.8rem" }}>
            QC Reports
          </Link>
          <Link href={`/projects/${projectId}/publishing`} className="btn" style={{ fontSize: "0.8rem" }}>
            Publishing
          </Link>
          <button className="btn btn-primary" onClick={advance} disabled={advancing}>
            {advancing ? "Advancing…" : "Advance Workflow"}
          </button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "1rem", fontSize: "0.85rem" }}>
          <div>
            <label>Target Duration</label>
            <div>{project.target_duration ? `${project.target_duration}s` : "—"}</div>
          </div>
          <div>
            <label>Aspect Ratio</label>
            <div>{project.aspect_ratio || "—"}</div>
          </div>
          <div>
            <label>Frame Rate</label>
            <div>{project.frame_rate || "—"}</div>
          </div>
          <div>
            <label>Resolution</label>
            <div>{project.resolution || "—"}</div>
          </div>
        </div>
      </div>

      <h2 style={{ fontSize: "1.1rem", fontWeight: 600, marginBottom: "0.75rem" }}>
        Task Graph — 21-stage pipeline
      </h2>
      <div style={{ display: "grid", gap: "0.5rem" }}>
        {tasks.map((t) => (
          <div
            key={t.id}
            className="card"
            style={{ padding: "0.75rem 1rem", display: "flex", alignItems: "center", gap: "1rem" }}
          >
            <div
              style={{
                width: 28,
                height: 28,
                borderRadius: "50%",
                background: "var(--border)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: "0.75rem",
                fontWeight: 700,
                flexShrink: 0,
              }}
            >
              {t.stage}
            </div>
            <div style={{ flex: 1 }}>
              <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>
                {STAGE_LABELS[t.stage] || t.stage_name}
                {t.agent_id && (
                  <span style={{ marginLeft: "0.5rem", color: "var(--muted)", fontWeight: 400 }}>
                    · {t.agent_id}
                  </span>
                )}
              </div>
              {t.error && (
                <div style={{ fontSize: "0.75rem", color: "#fca5a5", marginTop: "0.15rem" }}>{t.error}</div>
              )}
              {(t.retry_count > 0 || t.cost_usd > 0) && (
                <div style={{ fontSize: "0.7rem", color: "var(--muted)", marginTop: "0.15rem" }}>
                  retries: {t.retry_count} · cost: ${t.cost_usd.toFixed(4)}
                </div>
              )}
            </div>
            <span className={`status-badge status-${t.status}`}>{t.status}</span>
          </div>
        ))}
      </div>

      <div style={{ marginTop: "1.5rem", fontSize: "0.8rem", color: "var(--muted)" }}>
        Phase 2: tasks are driven by synthetic agents. Use{" "}
        <Link href="/approvals">Approvals</Link> to approve gates. Phase 3 will wire real media + Resolve.
      </div>
    </div>
  );
}
