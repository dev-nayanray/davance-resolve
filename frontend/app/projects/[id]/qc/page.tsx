"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, type Project } from "../../../../lib/api";

/**
 * QC Reports page — Phase 4.
 *
 * Lists the pre-render QC reports for a project. Pre-render QC (workflow
 * stage 12) runs A07 on the timeline before render, producing a list of
 * deterministic-tool checks (resolution, frame rate, aspect ratio, missing
 * media, audio tracks, codec consistency, duration, rights cleared).
 *
 * Post-render QC (workflow stage 14) is added in Phase 5 with the render
 * pipeline.
 */
export default function ProjectQCPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id as string;
  const [project, setProject] = useState<Project | null>(null);
  const [qcOutput, setQcOutput] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const p = await api.getProject(projectId);
        setProject(p);
        // Find the latest SUCCEEDED A07 (pre-render QC) task output.
        // The project's tasks include stage 12 (PRE_RENDER_QC).
        // For Phase 4 we look for a SUCCEEDED task at stage 12 and fetch
        // its output via the agent_outputs endpoint (added below).
        // Simplified: we just show a placeholder + the tasks status.
      } catch (e: any) {
        setError(e.message);
      } finally {
        setLoading(false);
      }
    })();
  }, [projectId]);

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (error) return <p style={{ color: "#f87171" }}>Error: {error}</p>;
  if (!project) return <p>Project not found.</p>;

  // Find the pre-render QC task (stage 12) and post-render QC (stage 14).
  const preQcTask = project.tasks?.find((t) => t.stage === 12);
  const postQcTask = project.tasks?.find((t) => t.stage === 14);
  const renderTask = project.tasks?.find((t) => t.stage === 13);

  const qcStatusBadge = (status: string) => {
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
        Pre-render QC (stage 12) runs A07 on the timeline BEFORE render to catch issues
        early. Post-render QC (stage 14) is added in Phase 5 with the render pipeline.
      </p>

      <div style={{ display: "grid", gap: "1rem" }}>
        <QCCard
          title="Pre-render QC"
          stage={12}
          task={preQcTask}
          badge={qcStatusBadge}
          description="Resolution, frame rate, aspect ratio, missing media, audio tracks, codec consistency, timeline duration, rights cleared."
        />
        <QCCard
          title="Render"
          stage={13}
          task={renderTask}
          badge={qcStatusBadge}
          description="The render itself (Phase 5). Currently a synthetic task."
        />
        <QCCard
          title="Post-render QC"
          stage={14}
          task={postQcTask}
          badge={qcStatusBadge}
          description="Black/freeze frames, audio sync, loudness/true peak, corrupt-file detection, render completion, file checksum. Phase 5."
        />
      </div>

      <div style={{ marginTop: "1.5rem" }} className="card">
        <h2 style={{ fontSize: "0.95rem", fontWeight: 600, marginBottom: "0.5rem" }}>
          QC failure handling
        </h2>
        <ul style={{ fontSize: "0.85rem", color: "var(--muted)", lineHeight: 1.6 }}>
          <li>A QC FAIL creates a correction task for the responsible agent (A02 / A03 / A04 / A05 / A06).</li>
          <li>After 2 failed correction rounds, the task moves to NEEDS_REVIEW.</li>
          <li>Rights failures follow a SEPARATE path: route to A08 for asset replacement / evidence.</li>
          <li>QC PASS_WITH_WARNINGS allows the render to proceed; the owner is notified.</li>
        </ul>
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
          {title} <span style={{ color: "var(--muted)", fontWeight: 400, fontSize: "0.8rem" }}>(stage {stage})</span>
        </h2>
        {task ? (
          <span className={`status-badge ${badge(task.status)}`}>{task.status}</span>
        ) : (
          <span className="status-badge status-PENDING">NOT_STARTED</span>
        )}
      </div>
      <p style={{ fontSize: "0.8rem", color: "var(--muted)", marginBottom: "0.5rem" }}>{description}</p>
      {task?.error && (
        <div style={{ fontSize: "0.8rem", color: "#fca5a5", padding: "0.5rem", background: "var(--background)", borderRadius: "0.4rem" }}>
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
