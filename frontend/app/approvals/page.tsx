"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type Approval, type PendingApproval, type Project } from "../../lib/api";
import { humanize, useIsOwner } from "../../lib/workflow";
import { DecisionCard } from "../../components/owner";
import { ErrorState, Spinner, StatusBadge } from "../../components/ui";

const BADGE: Record<string, string> = { APPROVE: "APPROVED", REJECT: "REJECTED", REQUEST_CHANGES: "CHANGES_REQUESTED" };

export default function ApprovalsPage() {
  const isOwner = useIsOwner();
  const [pending, setPending] = useState<PendingApproval[] | null>(null);
  const [history, setHistory] = useState<Approval[]>([]);
  const [projects, setProjects] = useState<Record<string, Project>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [waiting, decided, all] = await Promise.all([api.pendingApprovals(), api.listApprovals(), api.listProjects()]);
      setPending(waiting);
      setHistory(decided);
      setProjects(Object.fromEntries(all.map((p) => [p.id, p])));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    if (!isOwner) return;
    const timeout = setTimeout(() => void load(), 0);
    const interval = setInterval(() => void load(), 10000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load, isOwner]);

  if (!isOwner) return <ErrorState message="Only the owner can see and make approvals." />;
  if (!pending) return error ? <ErrorState message={error} onRetry={() => void load()} /> : <Spinner label="Loading approvals…" />;

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Approvals</h1>
        <p className="muted">
          Each decision applies to one exact version. Requesting changes makes a new version and asks you again.
        </p>
      </header>
      {error && <p role="alert" className="error-text">Cannot refresh: {error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      <section style={{ display: "grid", gap: "0.75rem" }}>
        <h2 style={{ fontSize: "1.1rem", fontWeight: 600 }}>Waiting for you ({pending.length})</h2>
        {pending.length === 0 && <div className="card muted">Nothing is waiting for a decision.</div>}
        {pending.map((item) => (
          <DecisionCard
            key={`${item.task_id}-${item.artifact_version}`}
            item={item}
            onDecided={(message) => {
              setNotice(message);
              void load();
            }}
          />
        ))}
      </section>

      <section style={{ display: "grid", gap: "0.5rem" }}>
        <h2 style={{ fontSize: "1.1rem", fontWeight: 600 }}>Decided</h2>
        {history.length === 0 && <div className="card muted">No decisions yet.</div>}
        {history.map((a) => (
          <div key={a.id} className="card" style={{ padding: "0.75rem 1rem" }}>
            <div className="row">
              <strong style={{ fontSize: "0.9rem" }}>{humanize(a.approval_type)}</strong>
              <span className="muted">{projects[a.project_id]?.name || a.project_id}</span>
              <span style={{ marginLeft: "auto" }}>
                <StatusBadge status={BADGE[a.decision] || a.decision} />
              </span>
            </div>
            <div className="muted">
              version {a.artifact_version} ·{" "}
              {a.decided_by === null ? "approved automatically (Auto mode)" : "decided by the owner"} ·{" "}
              {new Date(a.decided_at).toLocaleString()}
            </div>
            {a.comments && <div style={{ fontSize: "0.8rem", marginTop: "0.25rem" }}>{a.comments}</div>}
          </div>
        ))}
      </section>
    </div>
  );
}
