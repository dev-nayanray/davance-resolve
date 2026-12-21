"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, type ErrorRow, type Project } from "../../lib/api";
import { ErrorState, Spinner } from "../../components/ui";

export default function ErrorsPage() {
  const [errors, setErrors] = useState<ErrorRow[] | null>(null);
  const [projects, setProjects] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState(50);

  useEffect(() => {
    Promise.all([api.listErrors(), api.listProjects().catch(() => [] as Project[])])
      .then(([rows, list]) => {
        setErrors(rows);
        setProjects(Object.fromEntries(list.map((p) => [p.id, p.name])));
      })
      .catch((e) => setError(e.message));
  }, []);

  if (!errors) return error ? <ErrorState message={error} /> : <Spinner label="Loading errors…" />;

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Errors</h1>
        <p className="muted">
          Every error is kept. A failed step is tried again a few times; after that it stops and waits for you on its project page.
        </p>
      </header>
      {errors.length === 0 ? (
        <div className="card muted">No errors recorded.</div>
      ) : (
        <ol style={{ display: "grid", gap: "0.5rem" }}>
          {errors.slice(0, shown).map((e) => (
            <li key={e.id} className="card" style={{ padding: "0.75rem 1rem" }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong className="error-text">{e.error_type.replaceAll("_", " ")}</strong>
                <span className="muted">
                  {new Date(e.created_at).toLocaleString()}
                  {e.retry_count > 0 && ` · attempt ${e.retry_count + 1}`}
                </span>
              </div>
              <div style={{ fontSize: "0.85rem", marginTop: "0.25rem", overflowWrap: "anywhere" }}>{e.message}</div>
              <div className="row muted" style={{ marginTop: "0.25rem" }}>
                {e.project_id && <Link href={`/projects/${e.project_id}`}>{projects[e.project_id] || "Project"}</Link>}
                {e.task_id && <Link href={`/tasks/${e.task_id}`}>Open the step</Link>}
              </div>
            </li>
          ))}
        </ol>
      )}
      {errors.length > shown && (
        <button className="btn" onClick={() => setShown(shown + 50)}>
          Show more ({errors.length - shown} left)
        </button>
      )}
    </div>
  );
}
