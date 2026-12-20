"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type Asset, type Licence, type Project } from "../../../../lib/api";
import { STAGE_LABELS, currentTask, fileName, useIsOwner } from "../../../../lib/workflow";
import { LicenceForm } from "../../../../components/owner";
import { ErrorState, Spinner } from "../../../../components/ui";

const RIGHTS_COLORS: Record<string, string> = {
  CLEARED: "status-APPROVED",
  CLEARED_WITH_ATTRIBUTION: "status-APPROVED",
  PENDING: "status-WAITING_APPROVAL",
  BLOCKED: "status-BLOCKED",
};
const RIGHTS_STAGES = [3, 13];

export default function ProjectAssetsPage() {
  const projectId = useParams<{ id: string }>().id;
  const isOwner = useIsOwner();
  const [project, setProject] = useState<Project | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [licences, setLicences] = useState<Licence[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [intakePath, setIntakePath] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<Asset[] | null>(null);

  const load = useCallback(async () => {
    try {
      const [p, a, l] = await Promise.all([api.getProject(projectId), api.listAssets(projectId), api.listLicences()]);
      setProject(p);
      setAssets(a);
      setLicences(l);
      setLoadError(null);
    } catch (e: any) {
      setLoadError(e.message);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    const interval = setInterval(() => void load(), 5000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load]);

  async function act(action: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
    } catch (e: any) {
      setError(e.message);
    } finally {
      await load();
      setBusy(false);
    }
  }

  if (!project) {
    return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading assets…" />;
  }

  const root = intakePath ?? project.root_path ?? "";
  const byFolder = assets.reduce<Record<string, Asset[]>>((acc, a) => {
    (acc[a.folder] ||= []).push(a);
    return acc;
  }, {});
  const stopped = RIGHTS_STAGES.map((s) => currentTask(project, s)).find((t) => t?.can_retry);
  const uncleared = assets.filter((a) => a.rights_state === "PENDING" || a.rights_state === "BLOCKED").length;

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">
          ← Back to {project.name}
        </Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Assets &amp; Rights</h1>
        <p className="muted">
          Import the project folder, then record the licence of every file. The rights check clears a file only when it has a
          known licence and proof. Files that are not cleared never reach a render.
        </p>
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      <form
        className="card"
        onSubmit={(e) => {
          e.preventDefault();
          void act(async () => {
            const r = await api.mediaIntake(projectId, root);
            return `${r.scanned} file${r.scanned === 1 ? "" : "s"} found, ${r.assets_created} new`;
          });
        }}
      >
        <label htmlFor="intakePath">Project folder on the computer that runs Davance</label>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input id="intakePath" value={root} onChange={(e) => setIntakePath(e.target.value)} placeholder="/path/to/your/project" />
          <button type="submit" className="btn btn-primary" disabled={busy || !root}>
            Import media
          </button>
        </div>
        <p className="hint">
          Reads 02_Raw_Footage, 03_Audio, 04_Images and 05_Stock_Media. Your original files are never changed.
        </p>
      </form>

      {stopped && (
        <div className="card row" style={{ borderColor: "#b91c1c" }}>
          <div style={{ flex: "1 1 16rem" }}>
            <strong>{STAGE_LABELS[stopped.stage]} stopped the project.</strong>
            <div className="muted">
              {uncleared} file{uncleared === 1 ? "" : "s"} not cleared. Record the licences below, then check again.
            </div>
          </div>
          {isOwner && (
            <button
              className="btn btn-primary"
              disabled={busy}
              onClick={() =>
                act(async () => {
                  await api.retryTask(stopped.id);
                  return "Checking the rights again";
                })
              }
            >
              Check rights again
            </button>
          )}
        </div>
      )}

      {editing && (
        <LicenceForm
          key={editing.map((a) => a.id).join("-")}
          projectId={projectId}
          assets={editing}
          licences={licences}
          onCancel={() => setEditing(null)}
          onSaved={() => {
            const count = editing.length;
            setNotice(`Licence saved for ${count} file${count === 1 ? "" : "s"}. The next rights check uses it.`);
            setEditing(null);
            void load();
          }}
        />
      )}

      {assets.length === 0 && <div className="card muted">No files yet. Import the project folder above.</div>}
      {Object.entries(byFolder).map(([folder, items]) => (
        <section key={folder}>
          <div className="row" style={{ marginBottom: "0.5rem" }}>
            <h2 style={{ fontSize: "1rem", fontWeight: 600 }}>
              {folder} ({items.length})
            </h2>
            {isOwner && items.length > 1 && (
              <button className="btn" onClick={() => setEditing(items)}>
                Set one licence for all
              </button>
            )}
          </div>
          <div style={{ display: "grid", gap: "0.4rem" }}>
            {items.map((a) => (
              <div key={a.id} className="card row" style={{ padding: "0.6rem 1rem" }}>
                <div style={{ flex: "1 1 14rem", minWidth: 0 }}>
                  <div style={{ fontWeight: 600, fontSize: "0.85rem", overflowWrap: "anywhere" }}>{fileName(a.file_path)}</div>
                  <div className="muted">
                    {a.size ? `${(a.size / 1024 / 1024).toFixed(1)} MB` : "Size unknown"} ·{" "}
                    {a.license_type || "no licence recorded"}
                    {a.expires_at && ` · expires ${a.expires_at.slice(0, 10)}`}
                  </div>
                </div>
                <span className={`status-badge ${RIGHTS_COLORS[a.rights_state] || ""}`}>
                  {a.rights_state.replaceAll("_", " ")}
                </span>
                {isOwner && (
                  <button className="btn" onClick={() => setEditing([a])} aria-label={`Set licence for ${fileName(a.file_path)}`}>
                    Set licence
                  </button>
                )}
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
