"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type CompareResult, type TaskDetail } from "../../../lib/api";
import { LockButton, LockNote } from "../../../components/tasks";
import { STAGE_LABELS, money, useIsOwner, useSession } from "../../../lib/workflow";
import { ErrorState, Spinner, StatusBadge } from "../../../components/ui";

const STOPPABLE = new Set(["PENDING", "QUEUED", "RUNNING"]);
const RETRYABLE = new Set(["FAILED", "BLOCKED", "NEEDS_REVIEW", "REJECTED", "CANCELLED"]);

export default function TaskPage() {
  const taskId = useParams<{ id: string }>().id;
  const isOwner = useIsOwner();
  const session = useSession();
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [compared, setCompared] = useState<CompareResult | null>(null);

  async function showCompare(other: string) {
    try {
      setCompared(await api.compareTasks(taskId, other));
    } catch (e: any) {
      setError(e.message);
    }
  }

  const load = useCallback(async () => {
    try {
      setTask(await api.getTask(taskId));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, [taskId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    const interval = setInterval(() => void load(), 5000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load]);

  async function act(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      await action();
      setNotice(done);
    } catch (e: any) {
      setError(e.message);
    } finally {
      await load();
      setBusy(false);
    }
  }

  if (!task) return error ? <ErrorState message={error} onRetry={() => void load()} /> : <Spinner label="Loading step…" />;

  const name = STAGE_LABELS[task.stage] || task.stage_name;
  const mayRun = isOwner || (task.assigned_to !== null && task.assigned_to === session.userId);
  const latest = task.versions.at(-1)?.id === task.id;

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <Link href={`/projects/${task.project_id}`} className="muted">
          ← {task.project_name}
        </Link>
        <div className="row">
          <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>
            {task.stage}. {name}
          </h1>
          <StatusBadge status={task.work_status} />
        </div>
        <p className="muted">
          {task.responsible} · version {task.input_version || "initial"} · cost {money(task.cost_usd)} · attempts {task.attempt_count}
        </p>
      </header>
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}
      {task.hold_reason && !task.lock && <p className="hold">On hold: {task.hold_reason}</p>}
      <LockNote lock={task.lock} />
      {task.error && <p className="error-text">{task.error}</p>}

      {latest && (
        <div className="row">
          {isOwner && STOPPABLE.has(task.status) && (
            <button
              className="btn btn-danger"
              disabled={busy}
              onClick={() => {
                const reason = prompt("Why stop this step?");
                if (reason) void act(() => api.stopTask(task.id, reason), "Step stopped. Press Try again to run it later.");
              }}
            >
              Stop step
            </button>
          )}
          <LockButton task={task} isOwner={isOwner} userId={session.userId} busy={busy} act={act} />
          {mayRun && RETRYABLE.has(task.status) && (
            <button className="btn btn-primary" disabled={busy} onClick={() => act(() => api.retryTask(task.id), "Trying again")}>
              Try again
            </button>
          )}
        </div>
      )}
      {!latest && (
        <p className="hold">
          This is an older version.{" "}
          <Link href={`/tasks/${task.versions.at(-1)!.id}`}>Open the current one</Link>.
        </p>
      )}

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Result</h2>
        {task.output ? (
          <>
            <p style={{ fontSize: "0.9rem" }}>{task.output.summary || "No summary."}</p>
            {(task.output.warnings || []).filter(Boolean).length > 0 && (
              <ul className="warnings" style={{ marginTop: "0.5rem" }}>
                {task.output.warnings.filter(Boolean).map((w: string) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            )}
            <details>
              <summary className="muted" style={{ cursor: "pointer" }}>
                Everything the agent produced
              </summary>
              <pre className="result">{JSON.stringify(task.output, null, 2)}</pre>
            </details>
          </>
        ) : (
          <p className="muted">No result yet.</p>
        )}
      </section>

      {task.versions.length > 1 && (
        <section className="card">
          <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Versions</h2>
          <ol style={{ display: "grid", gap: "0.35rem" }}>
            {task.versions.map((v, i) => (
              <li key={v.id} className="row" style={{ fontSize: "0.85rem" }}>
                <span>{i + 1}.</span>
                {v.id === task.id ? <strong>{v.input_version || "initial"} (shown)</strong> : <Link href={`/tasks/${v.id}`}>{v.input_version || "initial"}</Link>}
                <StatusBadge status={v.status} />
                <span className="muted">{new Date(v.created_at).toLocaleString()}</span>
                {v.id !== task.id && (
                  <button className="btn" style={{ padding: "0.15rem 0.6rem" }} onClick={() => void showCompare(v.id)}>
                    Compare with shown
                  </button>
                )}
              </li>
            ))}
          </ol>
          {compared && <CompareTable result={compared} />}
          <p className="muted" style={{ marginTop: "0.5rem" }}>
            To go back to an older version, use &quot;Start again from an earlier step&quot; on the project page. It makes a new
            version; nothing is deleted.
          </p>
        </section>
      )}

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>History</h2>
        <ol style={{ display: "grid", gap: "0.35rem" }}>
          {[...task.events, ...task.errors]
            .sort((a, b) => a.created_at.localeCompare(b.created_at))
            .map((e, i) => (
              <li key={i} style={{ fontSize: "0.8rem" }}>
                <span className="muted">{new Date(e.created_at).toLocaleString()}</span>{" "}
                {e.from_state || e.to_state ? `${e.from_state || "·"} → ${e.to_state || "·"}` : e.event_type.replaceAll("_", " ")}
                {e.by && <span className="muted"> · by {e.by}</span>}
                {e.reason && <div className={e.event_type.includes("error") ? "error-text" : "muted"}>{e.reason}</div>}
              </li>
            ))}
        </ol>
      </section>
    </div>
  );
}

function shown(value: unknown) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  return typeof value === "string" ? value : JSON.stringify(value);
}

function CompareTable({ result }: { result: CompareResult }) {
  const label = { added: "added", removed: "removed", changed: "changed" };
  return (
    <div style={{ marginTop: "0.75rem" }} data-testid="compare">
      <p className="muted">
        {result.before_version || "initial"} → {result.after_version || "initial"}: {result.total_changes} field
        {result.total_changes === 1 ? "" : "s"} changed, {result.unchanged} the same
        {result.total_changes > result.changes.length && ` (first ${result.changes.length} shown)`}.
      </p>
      {result.changes.length > 0 && (
        <div className="table-wrap">
          <table className="facts">
            <thead>
              <tr>
                <th>Field</th>
                <th>Change</th>
                <th>Before</th>
                <th>After</th>
              </tr>
            </thead>
            <tbody>
              {result.changes.map((c) => (
                <tr key={c.path}>
                  <td style={{ overflowWrap: "anywhere" }}>{c.path}</td>
                  <td>{label[c.change]}</td>
                  <td style={{ overflowWrap: "anywhere" }}>{shown(c.before)}</td>
                  <td style={{ overflowWrap: "anywhere" }}>{shown(c.after)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
