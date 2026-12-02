"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, type Project } from "../lib/api";

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listProjects()
      .then(setProjects)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading projects…</p>;
  if (error) return <p style={{ color: "#f87171" }}>Error: {error}</p>;

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1.5rem" }}>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Projects</h1>
        <Link href="/projects/new" className="btn btn-primary">
          + New Project
        </Link>
      </div>

      {projects.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--muted)" }}>
          No projects yet. Create one to start the workflow.
        </div>
      ) : (
        <div style={{ display: "grid", gap: "0.75rem" }}>
          {projects.map((p) => (
            <Link key={p.id} href={`/projects/${p.id}`} className="card" style={{ display: "block" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div>
                  <div style={{ fontWeight: 600, fontSize: "1rem" }}>{p.name}</div>
                  <div style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
                    {p.type} · {p.slug}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
                  {p.target_duration && (
                    <span style={{ fontSize: "0.75rem", color: "var(--muted)" }}>
                      {Math.floor(p.target_duration / 60)}m {p.target_duration % 60}s
                    </span>
                  )}
                  <span className={`status-badge status-${p.status}`}>{p.status}</span>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
