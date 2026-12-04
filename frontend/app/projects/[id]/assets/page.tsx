"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type Project } from "../../../../lib/api";

interface Asset {
  id: number;
  folder: string;
  file_path: string;
  sha256: string | null;
  size: number | null;
  rights_state: string;
  evidence_pointer: string | null;
  attribution: string | null;
}

const RIGHTS_COLORS: Record<string, string> = {
  CLEARED: "status-APPROVED",
  CLEARED_WITH_ATTRIBUTION: "status-APPROVED",
  PENDING: "status-WAITING_APPROVAL",
  BLOCKED: "status-BLOCKED",
};

export default function ProjectAssetsPage() {
  const params = useParams();
  const projectId = params.id as string;
  const [project, setProject] = useState<Project | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [intakePath, setIntakePath] = useState("");
  const [intaking, setIntaking] = useState(false);

  const load = useCallback(async () => {
    try {
      const [p, a] = await Promise.all([
        api.getProject(projectId),
        api.listAssets(projectId),
      ]);
      setProject(p);
      setAssets(a as Asset[]);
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

  async function runIntake() {
    setIntaking(true);
    setError(null);
    try {
      await api.mediaIntake(projectId, intakePath);
      await load();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setIntaking(false);
    }
  }

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (error) return <p style={{ color: "#f87171" }}>Error: {error}</p>;

  // Group assets by folder.
  const byFolder = assets.reduce<Record<string, Asset[]>>((acc, a) => {
    (acc[a.folder] ||= []).push(a);
    return acc;
  }, {});

  return (
    <div>
      <div style={{ marginBottom: "1rem" }}>
        <Link href={`/projects/${projectId}`} style={{ fontSize: "0.85rem" }}>
          ← Back to {project?.name}
        </Link>
      </div>
      <h1 style={{ fontSize: "1.5rem", fontWeight: 700, marginBottom: "0.25rem" }}>
        Assets & Rights — {project?.name}
      </h1>
      <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginBottom: "1.5rem" }}>
        Scan the project&apos;s media folders, then update each asset&apos;s license metadata.
        A08 (Rights Intake) uses this metadata to compute the rights_state. CLEARED requires
        a recognized license + a non-empty evidence pointer.
      </p>

      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <label htmlFor="intakePath">Project Root (with 14 folders)</label>
        <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.25rem" }}>
          <input
            id="intakePath"
            value={intakePath}
            onChange={(e) => setIntakePath(e.target.value)}
            placeholder="/path/to/your/project"
          />
          <button className="btn btn-primary" onClick={runIntake} disabled={intaking || !intakePath}>
            {intaking ? "Scanning…" : "Run Media Intake"}
          </button>
        </div>
        <p style={{ fontSize: "0.75rem", color: "var(--muted)", marginTop: "0.5rem" }}>
          Scans 02_Raw_Footage, 03_Audio, 04_Images, 05_Stock_Media. Originals are read-only.
        </p>
      </div>

      {assets.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--muted)" }}>
          No assets yet. Run Media Intake to populate the asset registry.
        </div>
      ) : (
        <div style={{ display: "grid", gap: "1.5rem" }}>
          {Object.entries(byFolder).map(([folder, items]) => (
            <div key={folder}>
              <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>
                {folder} ({items.length})
              </h2>
              <div style={{ display: "grid", gap: "0.4rem" }}>
                {items.map((a) => (
                  <div key={a.id} className="card" style={{ padding: "0.6rem 1rem", display: "flex", alignItems: "center", gap: "0.75rem" }}>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontWeight: 600, fontSize: "0.85rem", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {a.file_path.split("/").pop()}
                      </div>
                      <div style={{ fontSize: "0.7rem", color: "var(--muted)" }}>
                        sha: {a.sha256?.slice(0, 12)}… · {a.size ? `${(a.size / 1024).toFixed(0)} KB` : "—"}
                      </div>
                    </div>
                    <span className={`status-badge ${RIGHTS_COLORS[a.rights_state] || "status-PENDING"}`}>
                      {a.rights_state}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
