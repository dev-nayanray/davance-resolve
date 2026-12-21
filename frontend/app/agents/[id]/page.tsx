"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type CatalogEntry, type TaskListItem } from "../../../lib/api";
import { humanize } from "../../../lib/workflow";
import { ErrorState, Spinner, StatusBadge } from "../../../components/ui";
import { TaskTable } from "../../../components/tasks";

export default function AgentPage() {
  const id = decodeURIComponent(useParams<{ id: string }>().id);
  const [entry, setEntry] = useState<CatalogEntry | null>(null);
  const [tasks, setTasks] = useState<TaskListItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.agentCatalog(), api.listTasks({ component: id, limit: 50 }).catch(() => [])])
      .then(([all, recent]) => {
        const found = all.find((e) => e.id === id);
        if (!found) throw new Error("Agent not found");
        setEntry(found);
        setTasks(recent);
      })
      .catch((e) => setError(e.message));
  }, [id]);

  if (!entry) return error ? <ErrorState message={error} /> : <Spinner label="Loading agent…" />;
  const failed = tasks.filter((t) => ["FAILED", "NEEDS REVIEW"].includes(t.work_status)).length;

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <Link href="/agents" className="muted">
          ← All agents
        </Link>
        <div className="row">
          <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>{entry.name}</h1>
          <StatusBadge status={entry.status} />
          {!entry.enabled && <span className="hold">switched off</span>}
        </div>
        <p className="muted">{entry.role}</p>
      </header>
      <section className="card form-grid" style={{ fontSize: "0.85rem" }}>
        <div>
          <div className="muted">Works on</div>
          {entry.stages.map(humanize).join(", ") || "no step yet"}
        </div>
        <div>
          <div className="muted">May write to</div>
          {entry.may_write_to.join(", ") || "nothing"}
        </div>
        <div>
          <div className="muted">Mode</div>
          {entry.mode || "default (Hybrid)"}
        </div>
        <div>
          <div className="muted">Uses AI</div>
          {entry.uses_ai ? "yes" : "no"}
        </div>
        {entry.legacy_ids.length > 0 && (
          <div>
            <div className="muted">Worker</div>
            {entry.legacy_ids.join(", ")}
          </div>
        )}
      </section>
      {entry.sub_agents.length > 0 && (
        <section className="card">
          <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Sub-agents ({entry.sub_agents.length})</h2>
          <ul style={{ display: "grid", gap: "0.35rem" }}>
            {entry.sub_agents.map((s) => (
              <li key={s.id} className="row" style={{ fontSize: "0.85rem" }}>
                <span style={{ flex: "1 1 12rem", overflowWrap: "anywhere" }}>
                  {s.name}
                  {(s.note || s.evidence) && <span className="muted"> · {s.note || `tested by ${s.evidence}`}</span>}
                </span>
                <StatusBadge status={s.status} />
              </li>
            ))}
          </ul>
        </section>
      )}
      <section>
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>
          Recent steps ({tasks.length}
          {failed > 0 && `, ${failed} stopped`})
        </h2>
        {tasks.length === 0 ? <div className="card muted">This agent has not run yet.</div> : <TaskTable tasks={tasks} />}
      </section>
    </div>
  );
}
