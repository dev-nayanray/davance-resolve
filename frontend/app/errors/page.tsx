"use client";

import { useEffect, useState } from "react";
import { api, type ErrorRow } from "../../lib/api";

export default function ErrorsPage() {
  const [errors, setErrors] = useState<ErrorRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listErrors()
      .then(setErrors)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (error) return <p style={{ color: "#f87171" }}>Error: {error}</p>;

  return (
    <div>
      <h1 style={{ fontSize: "1.5rem", fontWeight: 700, marginBottom: "0.5rem" }}>Errors</h1>
      <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginBottom: "1.5rem" }}>
        Append-only error log. Retries with exponential backoff; after max retries, the task moves
        to FAILED; after 2 failed correction rounds, NEEDS_REVIEW.
      </p>

      {errors.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--muted)" }}>
          No errors recorded. The system is healthy.
        </div>
      ) : (
        <div style={{ display: "grid", gap: "0.5rem" }}>
          {errors.map((e) => (
            <div key={e.id} className="card" style={{ padding: "0.75rem 1rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <span style={{ fontWeight: 600, fontSize: "0.85rem", color: "#fca5a5" }}>{e.error_type}</span>
                <span style={{ fontSize: "0.7rem", color: "var(--muted)" }}>
                  retry {e.retry_count}
                </span>
              </div>
              <div style={{ fontSize: "0.85rem", marginTop: "0.25rem" }}>{e.message}</div>
              <div style={{ fontSize: "0.7rem", color: "var(--muted)", marginTop: "0.25rem" }}>
                {new Date(e.created_at).toLocaleString()} · task: {e.task_id?.slice(0, 8) || "—"}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
