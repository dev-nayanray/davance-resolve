"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { api, type TaskListItem } from "../../lib/api";
import { useSession } from "../../lib/workflow";
import { ErrorState, Spinner } from "../../components/ui";
import { TaskTable } from "../../components/tasks";

const STATUSES = ["", "RUNNING", "QUEUED", "PENDING", "WAITING_APPROVAL", "FAILED", "BLOCKED", "NEEDS_REVIEW", "CANCELLED", "SUCCEEDED"];

export default function TasksPage() {
  return (
    <Suspense fallback={<Spinner label="Loading tasks…" />}>
      <Tasks />
    </Suspense>
  );
}

function Tasks() {
  const params = useSearchParams();
  const session = useSession();
  const [status, setStatus] = useState(params.get("status") || "");
  const [mine, setMine] = useState(params.get("mine") === "1");
  const [tasks, setTasks] = useState<TaskListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);

  const load = useCallback(async () => {
    // A slow answer to an older filter must not replace the answer to the current one.
    const request = ++latest.current;
    try {
      const rows = await api.listTasks({ status, assigned_to_me: mine, limit: 200 });
      if (request !== latest.current) return;
      setTasks(rows);
      setError(null);
    } catch (e: any) {
      if (request === latest.current) setError(e.message);
    }
  }, [status, mine]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    const interval = setInterval(() => void load(), 10000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load]);

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Tasks</h1>
        <p className="muted">Every step of every project, newest first. Open one to see its result and history.</p>
      </header>
      <div className="card form-grid" style={{ alignItems: "end" }}>
        <div>
          <label htmlFor="status-filter">Status</label>
          <select id="status-filter" value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s ? s.replaceAll("_", " ").toLowerCase() : "any status"}
              </option>
            ))}
          </select>
        </div>
        {session.role !== "viewer" && (
          <label className="check">
            <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only steps assigned to me
          </label>
        )}
      </div>
      {error && <p role="alert" className="error-text">{error}</p>}
      {!tasks && !error && <Spinner label="Loading tasks…" />}
      {tasks && tasks.length === 0 && <div className="card muted">No tasks match.</div>}
      {tasks && tasks.length > 0 && <TaskTable tasks={tasks} />}
      {!tasks && error && <ErrorState message={error} onRetry={() => void load()} />}
    </div>
  );
}
