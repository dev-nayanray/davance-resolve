import Link from "next/link";
import { api, type LockInfo, type TaskListItem } from "../lib/api";
import { STAGE_LABELS, money } from "../lib/workflow";
import { StatusBadge } from "./ui";

/** Steps with their project, status and cost; each links to its own page. */
export function TaskTable({ tasks, showProject = true }: { tasks: TaskListItem[]; showProject?: boolean }) {
  return (
    <div className="table-wrap card" style={{ padding: 0 }}>
      <table className="facts">
        <thead>
          <tr>
            <th>Step</th>
            {showProject && <th>Project</th>}
            <th>Status</th>
            <th className="num">Cost</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((t) => (
            <tr key={t.id}>
              <td>
                <Link href={`/tasks/${t.id}`}>
                  {t.stage}. {STAGE_LABELS[t.stage] || t.stage_name}
                </Link>
                <div className="muted">{t.responsible}</div>
                {(t.error || (t.hold_reason && !t.lock)) && <div className={t.error ? "error-text" : "hold"} style={{ whiteSpace: "pre-line" }}>{t.error || `On hold: ${t.hold_reason}`}</div>}
                <LockNote lock={t.lock} />
              </td>
              {showProject && (
                <td>
                  <Link href={`/projects/${t.project_id}`}>{t.project_name}</Link>
                </td>
              )}
              <td>
                <StatusBadge status={t.work_status} />
              </td>
              <td className="num">{money(t.cost_usd)}</td>
              <td className="muted">{new Date(t.updated_at).toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const LOCKABLE = new Set(["PENDING", "QUEUED", "FAILED", "BLOCKED", "NEEDS_REVIEW", "REJECTED", "CANCELLED"]);

/** Who holds the manual-work lock, until when. */
export function LockNote({ lock }: { lock: LockInfo | null }) {
  if (!lock) return null;
  return (
    <div className="hold" data-testid="lock-note">
      Being worked on by hand by {lock.name || "someone"} until {new Date(lock.expires_at).toLocaleString()}
      {lock.note && ` · ${lock.note}`}
    </div>
  );
}

/**
 * "Work by hand" / "Release": while a step is locked, no agent runs it and nothing replaces it.
 * The owner may lock any step that has not finished; an editor only a step assigned to them.
 */
export function LockButton({
  task,
  isOwner,
  userId,
  busy,
  act,
}: {
  task: { id: string; status: string; responsible: string | null; assigned_to: number | null; lock: LockInfo | null };
  isOwner: boolean;
  userId: number | null;
  busy: boolean;
  act: (action: () => Promise<unknown>, done: string) => void;
}) {
  const mine = task.lock && task.lock.user_id === userId;
  if (task.lock) {
    if (!isOwner && !mine) return null;
    return (
      <button className="btn" disabled={busy} onClick={() => act(() => api.unlockTask(task.id), "Released: the agent may run this step again")}>
        Release
      </button>
    );
  }
  const allowed = isOwner || (task.assigned_to !== null && task.assigned_to === userId);
  if (!allowed || !LOCKABLE.has(task.status) || task.responsible === "Owner decision") return null;
  return (
    <button
      className="btn"
      disabled={busy}
      title="No agent runs this step until you release it (or after 4 hours)"
      onClick={() => {
        const note = prompt("Working on this step by hand. What are you doing? (optional)");
        if (note !== null) act(() => api.lockTask(task.id, note), "Locked: no agent will run this step until you release it");
      }}
    >
      Work by hand
    </button>
  );
}
