"use client";

import { useEffect, useState } from "react";
import { api, type Approval, type Project } from "../../lib/api";

export default function ApprovalsPage() {
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [projects, setProjects] = useState<Record<string, Project>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.listApprovals(), api.listProjects()])
      .then(([apprs, projs]) => {
        setApprovals(apprs);
        const map: Record<string, Project> = {};
        projs.forEach((p) => (map[p.id] = p));
        setProjects(map);
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (error) return <p style={{ color: "#f87171" }}>Error: {error}</p>;

  return (
    <div>
      <h1 style={{ fontSize: "1.5rem", fontWeight: 700, marginBottom: "0.5rem" }}>Approvals</h1>
      <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginBottom: "1.5rem" }}>
        Owner-only. Each approval records the exact artifact version. REQUEST_CHANGES supersedes
        downstream tasks; REJECT is terminal.
      </p>

      {approvals.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--muted)" }}>
          No approvals recorded yet. Run a project to a gate, then approve it here.
        </div>
      ) : (
        <div style={{ display: "grid", gap: "0.5rem" }}>
          {approvals.map((a) => (
            <div key={a.id} className="card" style={{ padding: "0.75rem 1rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <div>
                  <span style={{ fontWeight: 600, fontSize: "0.9rem" }}>{a.approval_type}</span>
                  <span style={{ marginLeft: "0.5rem", color: "var(--muted)", fontSize: "0.8rem" }}>
                    on {projects[a.project_id]?.name || a.project_id}
                  </span>
                </div>
                <span className={`status-badge status-${a.decision === "APPROVE" ? "APPROVED" : a.decision === "REJECT" ? "REJECTED" : "CHANGES_REQUESTED"}`}>
                  {a.decision}
                </span>
              </div>
              <div style={{ fontSize: "0.75rem", color: "var(--muted)", marginTop: "0.25rem" }}>
                artifact: {a.artifact_ref} · version: {a.artifact_version}
              </div>
              {a.comments && (
                <div style={{ fontSize: "0.8rem", marginTop: "0.25rem", fontStyle: "italic" }}>
                  &ldquo;{a.comments}&rdquo;
                </div>
              )}
              <div style={{ fontSize: "0.7rem", color: "var(--muted)", marginTop: "0.25rem" }}>
                {new Date(a.decided_at).toLocaleString()}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
