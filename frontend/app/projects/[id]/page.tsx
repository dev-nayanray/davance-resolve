"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type Mode, type PendingApproval, type Project, type Task, type UserItem } from "../../../lib/api";
import { STAGE_LABELS, currentTask, isReplaced, useIsOwner, useSession } from "../../../lib/workflow";
import { DecisionCard, ModeSelect } from "../../../components/owner";
import { ErrorState, Spinner, StatusBadge } from "../../../components/ui";
import { LockButton, LockNote } from "../../../components/tasks";

const PAGES = [
  ["plan", "Plan"],
  ["research", "Research"],
  ["shots", "Shots"],
  ["edit", "Edit & Grade"],
  ["finish", "Sound, Subtitles & Graphics"],
  ["assets", "Assets & Rights"],
  ["qc", "QC Reports"],
  ["publishing", "Publishing & Review"],
  ["workspace", "Workspace"],
];
/** A photo project has its own steps (101–112); the video pages do not apply to it. Its QC is on the Photos page. */
const PHOTO_PAGES = [
  ["photos", "Photos"],
  ["assets", "Assets & Rights"],
  ["workspace", "Workspace"],
];

export default function ProjectTimelinePage() {
  const projectId = useParams<{ id: string }>().id;
  const isOwner = useIsOwner();
  const userId = useSession().userId;
  const [users, setUsers] = useState<UserItem[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [pending, setPending] = useState<PendingApproval[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showReplaced, setShowReplaced] = useState(false);

  const load = useCallback(async () => {
    try {
      const [p, waiting] = await Promise.all([
        api.getProject(projectId),
        isOwner ? api.pendingApprovals(projectId) : Promise.resolve([]),
      ]);
      setProject(p);
      setPending(waiting);
      setLoadError(null);
    } catch (e: any) {
      setLoadError(e.message);
    }
  }, [projectId, isOwner]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    const interval = setInterval(() => void load(), 5000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load]);

  useEffect(() => {
    if (isOwner) api.listUsers().then(setUsers).catch(() => setUsers([]));
  }, [isOwner]);

  async function act(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await action();
      setNotice(done);
    } catch (e: any) {
      setActionError(e.message);
    } finally {
      await load();
      setBusy(false);
    }
  }

  if (!project) {
    return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading project…" />;
  }

  const tasks = (project.tasks || []).slice().sort((a, b) => a.stage - b.stage);
  const replaced = tasks.filter(isReplaced).length;
  const visible = showReplaced ? tasks : tasks.filter((t) => !isReplaced(t));

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header className="row" style={{ justifyContent: "space-between" }}>
        <div>
          <div className="row">
            <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>{project.name}</h1>
            <StatusBadge status={project.status} />
          </div>
          <div className="muted">
            {project.type} · created {new Date(project.created_at).toLocaleString()}
          </div>
        </div>
        <nav className="row" aria-label="Project pages">
          {(project.type === "photo" ? PHOTO_PAGES : PAGES).map(([path, label]) => (
            <Link key={path} href={`/projects/${projectId}/${path}`} className="btn">
              {label}
            </Link>
          ))}
        </nav>
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {actionError && <p role="alert" className="error-text">{actionError}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      {project.paused_at && (
        <div className="hold row" role="status" style={{ justifyContent: "space-between" }}>
          <span>
            Paused since {new Date(project.paused_at).toLocaleString()}. No new step starts until the project is resumed; a step
            that was already running finishes.
          </span>
          {isOwner && (
            <button className="btn btn-primary" disabled={busy} onClick={() => act(() => api.resumeProject(projectId), "Project resumed")}>
              Resume
            </button>
          )}
        </div>
      )}
      {isOwner && !project.paused_at && (
        <div className="row">
          <button
            className="btn"
            disabled={busy}
            onClick={() => {
              const reason = prompt("Pause this project? Optional reason:");
              if (reason !== null) void act(() => api.pauseProject(projectId, reason), "Project paused");
            }}
          >
            Pause project
          </button>
        </div>
      )}

      {pending.length > 0 && (
        <section style={{ display: "grid", gap: "0.75rem" }}>
          <h2 style={{ fontSize: "1.1rem", fontWeight: 600 }}>Waiting for your decision</h2>
          {pending.map((item) => (
            <DecisionCard
              key={`${item.task_id}-${item.artifact_version}`}
              item={item}
              showProject={false}
              onDecided={(message) => {
                setNotice(message);
                void load();
              }}
            />
          ))}
        </section>
      )}

      <section className="card form-grid" style={{ fontSize: "0.85rem" }}>
        <div>
          <label htmlFor="project-mode">Operating mode</label>
          {isOwner ? (
            <ModeSelect
              id="project-mode"
              value={project.operating_mode}
              allowCustom
              showHelp
              disabled={busy}
              onChange={(mode) =>
                mode && act(() => api.setProjectMode(projectId, mode), `Operating mode is now ${mode}`)
              }
            />
          ) : (
            project.operating_mode
          )}
        </div>
        <Fact label="Target duration" value={project.target_duration ? `${project.target_duration} s` : null} />
        <Fact label="Aspect ratio" value={project.aspect_ratio} />
        <Fact label="Frame rate" value={project.frame_rate} />
        <Fact label="Resolution" value={project.resolution} />
      </section>

      <section>
        <div className="row" style={{ marginBottom: "0.75rem" }}>
          <h2 style={{ fontSize: "1.1rem", fontWeight: 600 }}>Steps ({visible.length})</h2>
          {replaced > 0 && (
            <label className="check" style={{ margin: 0 }}>
              <input type="checkbox" checked={showReplaced} onChange={(e) => setShowReplaced(e.target.checked)} />
              Show {replaced} replaced version{replaced === 1 ? "" : "s"}
            </label>
          )}
        </div>
        <ol style={{ display: "grid", gap: "0.5rem" }}>
          {visible.map((t) => (
            <TaskRow
              key={t.id}
              task={t}
              isOwner={isOwner}
              isAssignee={t.assigned_to !== null && t.assigned_to === userId}
              userId={userId}
              act={act}
              users={users}
              busy={busy}
              onStop={(reason) => act(() => api.stopTask(t.id, reason), `Stopped: ${STAGE_LABELS[t.stage]}`)}
              onAssign={(user) =>
                act(() => api.assignTask(t.id, user), user ? `Assigned: ${STAGE_LABELS[t.stage]}` : `Unassigned: ${STAGE_LABELS[t.stage]}`)
              }
              onStart={() => act(() => api.startTask(t.id), `Started: ${STAGE_LABELS[t.stage]}`)}
              onRetry={() => act(() => api.retryTask(t.id), `Trying again: ${STAGE_LABELS[t.stage]}`)}
              onMode={(mode) => act(() => api.setTaskMode(t.id, mode), `Mode changed: ${STAGE_LABELS[t.stage]}`)}
            />
          ))}
        </ol>
      </section>

      {isOwner && (
        <RestartForm
          project={project}
          busy={busy}
          onRestart={(stage, reason) =>
            act(() => api.restartProject(projectId, stage, reason), `Starting again from ${STAGE_LABELS[stage]}`)
          }
        />
      )}
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string | number | null }) {
  return (
    <div>
      <div className="muted">{label}</div>
      <div>{value ?? "Not set"}</div>
    </div>
  );
}

function TaskRow({
  task: t,
  isOwner,
  isAssignee,
  userId,
  act,
  users,
  busy,
  onStop,
  onAssign,
  onStart,
  onRetry,
  onMode,
}: {
  task: Task;
  isOwner: boolean;
  isAssignee: boolean;
  userId: number | null;
  act: (action: () => Promise<unknown>, done: string) => void;
  users: UserItem[];
  busy: boolean;
  onStop: (reason: string) => void;
  onAssign: (user: number | null) => void;
  onStart: () => void;
  onRetry: () => void;
  onMode: (mode: Mode | null) => void;
}) {
  const notStarted = t.status === "PENDING" || t.status === "QUEUED";
  return (
    <li className="card row" style={{ padding: "0.75rem 1rem" }} data-testid={`stage-${t.stage}`}>
      <span className="muted" style={{ width: "1.75rem", fontWeight: 700 }}>
        {t.stage}
      </span>
      <div style={{ flex: "1 1 14rem", minWidth: 0 }}>
        <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>
          <Link href={`/tasks/${t.id}`}>{STAGE_LABELS[t.stage] || t.stage_name}</Link>
          {isReplaced(t) && <span className="muted"> (older version)</span>}
        </div>
        <div className="muted">
          {t.responsible}
          {t.retry_count > 0 && ` · retries: ${t.retry_count}`}
          {t.cost_usd > 0 && ` · cost: $${t.cost_usd.toFixed(4)}`}
          {!isOwner && isAssignee && " · assigned to you"}
        </div>
        {t.hold_reason && !t.lock && <div className="hold">On hold: {t.hold_reason}</div>}
        <LockNote lock={t.lock} />
        {t.error && <div className="error-text" style={{ whiteSpace: "pre-line" }}>{t.error}</div>}
      </div>
      <StatusBadge status={t.work_status} />
      {isOwner && notStarted && (
        <div style={{ width: "10rem" }}>
          <ModeSelect id={`mode-${t.id}`} value={t.mode_override} inheritLabel="Project mode" disabled={busy} onChange={onMode} />
        </div>
      )}
      {isOwner && users.length > 1 && !isReplaced(t) && (t.can_start || t.can_retry || t.can_stop || t.assigned_to !== null) && (
        <select
          aria-label={`Assign step ${t.stage}`}
          style={{ width: "10rem" }}
          value={t.assigned_to ?? ""}
          disabled={busy}
          onChange={(e) => onAssign(e.target.value ? Number(e.target.value) : null)}
        >
          <option value="">Not assigned</option>
          {users
            .filter((u) => u.role === "owner" || u.role === "editor")
            .map((u) => (
              <option key={u.id} value={u.id}>
                {u.display_name || u.email}
              </option>
            ))}
        </select>
      )}
      {isOwner && t.can_stop && (
        <button
          className="btn btn-danger"
          disabled={busy}
          onClick={() => {
            const reason = prompt(`Why stop "${STAGE_LABELS[t.stage] || t.stage_name}"?`);
            if (reason) onStop(reason);
          }}
        >
          Stop
        </button>
      )}
      {!isReplaced(t) && <LockButton task={t} isOwner={isOwner} userId={userId} busy={busy} act={act} />}
      {(isOwner || isAssignee) && t.can_start && (
        <button className="btn btn-primary" disabled={busy} onClick={onStart}>
          Start
        </button>
      )}
      {(isOwner || isAssignee) && t.can_retry && (
        <button className="btn btn-primary" disabled={busy} onClick={onRetry}>
          Try again
        </button>
      )}
    </li>
  );
}

function RestartForm({
  project,
  busy,
  onRestart,
}: {
  project: Project;
  busy: boolean;
  onRestart: (stage: number, reason: string) => void;
}) {
  const [stage, setStage] = useState("");
  const [reason, setReason] = useState("");
  const reached = Object.keys(STAGE_LABELS)
    .map(Number)
    .filter((s) => currentTask(project, s));
  return (
    <details className="card">
      <summary style={{ cursor: "pointer", fontWeight: 600 }}>Start again from an earlier step</summary>
      <form
        className="form-grid"
        style={{ marginTop: "0.75rem", alignItems: "end" }}
        onSubmit={(e) => {
          e.preventDefault();
          onRestart(Number(stage), reason.trim());
          setReason("");
        }}
      >
        <div>
          <label htmlFor="restart-stage">Step</label>
          <select id="restart-stage" required value={stage} onChange={(e) => setStage(e.target.value)}>
            <option value="">Choose…</option>
            {reached.map((s) => (
              <option key={s} value={s}>
                {s}. {STAGE_LABELS[s]}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="restart-reason">What should be different?</label>
          <input id="restart-reason" required maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
        </div>
        <button type="submit" className="btn" disabled={busy || !reason.trim()}>
          Start again
        </button>
      </form>
      <p className="hint">
        Makes a new version of this step and everything after it. Older versions are kept, and you approve again.
      </p>
    </details>
  );
}
