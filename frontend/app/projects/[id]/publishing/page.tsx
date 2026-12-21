"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type Project } from "../../../../lib/api";
import { currentTask } from "../../../../lib/workflow";

/**
 * Publishing page.
 *
 * Shows the prepared platform packages (A09 thumbnails, A10 SEO package,
 * A11 platform packages) and the publishing workflow:
 *
 *   Package Approval (stage 21) → Publish Approval (stage 22) →
 *   Publishing / Manual Delivery (stage 23)
 *
 * Two SEPARATE approval gates:
 *   1. Package Approval: owner reviews the 3 thumbnails + SEO + platform packages.
 *   2. Publish Approval: SEPARATE from package approval; only the owner can publish.
 *
 * Manual delivery: at any point, the owner can download the manual delivery
 * zip and upload manually. The publications row is marked publish_status='manual'.
 */
export default function ProjectPublishingPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id as string;
  const [project, setProject] = useState<Project | null>(null);
  const [packages, setPackages] = useState<any | null>(null);
  const [publications, setPublications] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [markingManual, setMarkingManual] = useState(false);

  const load = useCallback(async () => {
    try {
      const [p, pkgs, pubs] = await Promise.all([
        api.getProject(projectId),
        api.getPackages(projectId),
        api.listPublications(projectId),
      ]);
      setProject(p);
      setPackages(pkgs);
      setPublications(pubs);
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

  async function markManualDelivery() {
    setMarkingManual(true);
    setError(null);
    try {
      await api.markManualDelivery(projectId, "manual");
      await load();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setMarkingManual(false);
    }
  }

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (!project) return <p className="error-text">{error || "Project not found."}</p>;

  const packageApprovalTask = currentTask(project, 21);
  const publishApprovalTask = currentTask(project, 22);
  const publishingTask = currentTask(project, 23);

  const badge = (status: string) => {
    const map: Record<string, string> = {
      PENDING: "status-PENDING",
      QUEUED: "status-QUEUED",
      RUNNING: "status-RUNNING",
      SUCCEEDED: "status-APPROVED",
      APPROVED: "status-APPROVED",
      WAITING_APPROVAL: "status-WAITING_APPROVAL",
      CHANGES_REQUESTED: "status-CHANGES_REQUESTED",
      FAILED: "status-FAILED",
      BLOCKED: "status-BLOCKED",
      NEEDS_REVIEW: "status-NEEDS_REVIEW",
      published: "status-APPROVED",
      manual: "status-SUCCEEDED",
      pending: "status-PENDING",
      approved: "status-APPROVED",
      failed: "status-FAILED",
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
        Publishing — {project.name}
      </h1>
      <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginBottom: "1.5rem" }}>
        Package Approval (step 21) → Publish Approval (step 22) → Publishing / Manual Delivery (step 23).
        Two SEPARATE approval gates; only the owner can approve or publish.
      </p>

      {error && <p role="alert" className="error-text" style={{ marginBottom: "1rem" }}>{error}</p>}

      <div style={{ display: "grid", gap: "1rem" }}>
        {/* ─── Thumbnails (A09) ─────────────────────────────────────────────── */}
        <div className="card">
          <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>
            Thumbnails (A09) — 3 variations
          </h2>
          {!packages?.thumbnails?.length ? (
            <p style={{ fontSize: "0.85rem", color: "var(--muted)" }}>No thumbnails prepared yet.</p>
          ) : (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: "0.5rem" }}>
              {packages.thumbnails.map((t: any) => (
                <div
                  key={t.variation_id}
                  style={{ border: "1px solid var(--border)", borderRadius: "0.5rem", padding: "0.5rem" }}
                >
                  <div style={{ fontWeight: 600, fontSize: "0.85rem" }}>{t.variation_id}</div>
                  <div style={{ fontSize: "0.75rem", color: "var(--muted)" }}>{t.concept}</div>
                  <div style={{ fontSize: "0.7rem", color: "var(--muted)", marginTop: "0.25rem" }}>
                    {t.aspect_ratio} · {t.width}×{t.height}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ─── SEO package (A10) ────────────────────────────────────────────── */}
        <div className="card">
          <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>SEO Package (A10)</h2>
          {!packages?.seo_package?.titles ? (
            <p style={{ fontSize: "0.85rem", color: "var(--muted)" }}>No SEO package prepared yet.</p>
          ) : (
            <div>
              <div style={{ marginBottom: "0.5rem" }}>
                <strong>Titles:</strong> {packages.seo_package.titles?.join(" | ")}
              </div>
              <div style={{ marginBottom: "0.5rem" }}>
                <strong>Tags:</strong> {packages.seo_package.tags?.join(", ")}
              </div>
              <div style={{ marginBottom: "0.5rem" }}>
                <strong>Hashtags:</strong> {packages.seo_package.hashtags?.join(" ")}
              </div>
              <div style={{ marginBottom: "0.5rem" }}>
                <strong>Chapters:</strong> {packages.seo_package.chapters?.length || 0} (verified timecodes from A03)
              </div>
              <div style={{ fontSize: "0.75rem", color: "var(--muted)" }}>
                Keyword volumes are labeled <em>Estimated</em> — configure a real keyword API before publishing.
              </div>
            </div>
          )}
        </div>

        {/* ─── Platform packages (A11) ─────────────────────────────────────── */}
        <div className="card">
          <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>
            Platform Packages (A11)
          </h2>
          {!packages?.platform_packages?.length ? (
            <p style={{ fontSize: "0.85rem", color: "var(--muted)" }}>No platform packages prepared yet.</p>
          ) : (
            <div style={{ display: "grid", gap: "0.4rem" }}>
              {packages.platform_packages.map((p: any) => (
                <div
                  key={p.platform}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: "0.5rem",
                    padding: "0.5rem 0.75rem",
                    fontSize: "0.85rem",
                  }}
                >
                  <strong style={{ textTransform: "capitalize" }}>{p.platform}</strong>:{" "}
                  <em>{p.title}</em>
                  {p.thumbnail_ref && (
                    <span style={{ color: "var(--muted)", marginLeft: "0.5rem" }}>· thumbnail ✓</span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ─── Approval gates ──────────────────────────────────────────────── */}
        <div className="card">
          <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>Approval Gates</h2>
          <div style={{ display: "grid", gap: "0.4rem" }}>
            <ApprovalRow label="Package Approval" stage={21} task={packageApprovalTask} badge={badge} />
            <ApprovalRow label="Publish Approval" stage={22} task={publishApprovalTask} badge={badge} />
            <ApprovalRow label="Publishing / Manual Delivery" stage={23} task={publishingTask} badge={badge} />
          </div>
          <p style={{ fontSize: "0.75rem", color: "var(--muted)", marginTop: "0.5rem" }}>
            Approvals are recorded via the <Link href="/approvals">Approvals</Link> page (owner-only).
            Package Approval and Publish Approval are SEPARATE — the owner must approve each.
          </p>
        </div>

        {/* ─── Manual delivery ──────────────────────────────────────────────── */}
        <div className="card">
          <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>
            Manual Delivery
          </h2>
          <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginBottom: "0.5rem" }}>
            Download the manual delivery zip (video + thumbnail + per-platform metadata + README with
            upload instructions). Use this when platform API access is unavailable.
          </p>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            {packages?.manual_delivery_path && (
              <button
                className="btn"
                onClick={() => api.downloadManualDelivery(projectId).catch((e) => setError(e.message))}
              >
                Download manual delivery zip
              </button>
            )}
            <button className="btn btn-primary" onClick={markManualDelivery} disabled={markingManual}>
              {markingManual ? "Marking…" : "Mark as manually delivered"}
            </button>
          </div>
        </div>

        {/* ─── Publications ────────────────────────────────────────────────── */}
        <div className="card">
          <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>Publications</h2>
          {publications.length === 0 ? (
            <p style={{ fontSize: "0.85rem", color: "var(--muted)" }}>No publications yet.</p>
          ) : (
            <div style={{ display: "grid", gap: "0.4rem" }}>
              {publications.map((p: any) => (
                <div
                  key={p.id}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: "0.5rem",
                    padding: "0.5rem 0.75rem",
                    display: "flex",
                    alignItems: "center",
                    gap: "0.75rem",
                    fontSize: "0.85rem",
                  }}
                >
                  <strong style={{ textTransform: "capitalize" }}>{p.platform}</strong>
                  <span className={`status-badge ${badge(p.publish_status)}`}>{p.publish_status}</span>
                  {p.published_at && (
                    <span style={{ fontSize: "0.75rem", color: "var(--muted)" }}>
                      published {new Date(p.published_at).toLocaleString()}
                    </span>
                  )}
                  {p.platform_video_id && (
                    <span style={{ fontSize: "0.75rem", color: "var(--accent)" }}>
                      video_id: {p.platform_video_id}
                    </span>
                  )}
                  {p.error && (
                    <span style={{ fontSize: "0.75rem", color: "#fca5a5" }}>{p.error}</span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function ApprovalRow({ label, stage, task, badge }: { label: string; stage: number; task: any; badge: (s: string) => string }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", fontSize: "0.85rem" }}>
      <span style={{ width: 220 }}>{label} <span style={{ color: "var(--muted)" }}>(step {stage})</span></span>
      <span className={`status-badge ${task ? badge(task.status) : "status-PENDING"}`}>
        {task ? task.status : "NOT_STARTED"}
      </span>
    </div>
  );
}
