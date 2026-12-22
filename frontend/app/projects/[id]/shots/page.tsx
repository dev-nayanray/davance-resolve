"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type Agreement, type Shot, type ShotsOverview, type Verdict } from "../../../../lib/api";
import { useSession } from "../../../../lib/workflow";
import { ErrorState, Spinner } from "../../../../components/ui";

const VERDICT_TEXT: Record<Verdict, string> = { keep: "Keep", check: "Check", reject: "Reject" };
const VERDICT_CLASS: Record<Verdict, string> = { keep: "status-APPROVED", check: "status-WAITING_APPROVAL", reject: "status-REJECTED" };
const FILTERS = ["all", "keep", "check", "reject", "unlabelled"] as const;

export default function ShotsPage() {
  const projectId = useParams<{ id: string }>().id;
  const role = useSession().role;
  const canLabel = role === "owner" || role === "editor";
  const [data, setData] = useState<ShotsOverview | null>(null);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api.shots(projectId));
      setLoadError(null);
    } catch (e: any) {
      setLoadError(e.message);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    return () => clearTimeout(timeout);
  }, [load]);

  async function label(shot: Shot, value: "GOOD" | "BAD" | null, note = "") {
    setBusy(true);
    setError(null);
    try {
      await api.labelShot(projectId, shot.sha256, value, note);
    } catch (e: any) {
      setError(e.message);
    }
    await load();
    setBusy(false);
  }

  if (!data) return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading shots…" />;
  const shown = data.shots.filter((s) => filter === "all" || (filter === "unlabelled" ? !s.label : s.verdict === filter));
  const count = (v: Verdict) => data.shots.filter((s) => s.verdict === v).length;

  return (
    <div style={{ display: "grid", gap: "1.25rem", minWidth: 0 }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">
          ← Back to {data.project_name}
        </Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Shots</h1>
        <p className="muted">
          Agent 3 measures every clip (focus, exposure, black frames, shake, near-duplicates) and says keep, check or reject. Rejected clips and
          near-duplicates stay out of the editing plan. Label clips good or bad to see how often Agent 3 agrees with you.
        </p>
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}

      {!data.analysed_at ? (
        <p className="card muted">The footage has not been analysed yet. It runs after media scan and rights intake.</p>
      ) : (
        <>
          <p className="muted">
            {data.shots.length} clips · {count("keep")} keep · {count("check")} to check · {count("reject")} rejected · analysed{" "}
            {new Date(data.analysed_at).toLocaleString()}
          </p>
          <AgreementCard report={data.agreement} />
          <div className="row" role="group" aria-label="Show">
            {FILTERS.map((f) => (
              <button key={f} className={filter === f ? "btn btn-primary" : "btn"} aria-pressed={filter === f} onClick={() => setFilter(f)}>
                {f === "all" ? "All" : f === "unlabelled" ? "Not labelled" : VERDICT_TEXT[f]}
              </button>
            ))}
          </div>
          <div style={{ display: "grid", gap: "1rem", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 18rem), 1fr))" }}>
            {shown.map((shot) => (
              <ShotCard key={shot.sha256} shot={shot} canLabel={canLabel} busy={busy} onLabel={label} />
            ))}
          </div>
          {shown.length === 0 && <p className="muted">No clip matches.</p>}
        </>
      )}
    </div>
  );
}

function AgreementCard({ report }: { report: Agreement }) {
  return (
    <section className="card" aria-labelledby="agreement" style={{ minWidth: 0 }}>
      <h2 id="agreement" style={{ fontWeight: 600 }}>Agent 3 compared with your labels</h2>
      {report.labelled === 0 ? (
        <p className="muted">No clip labelled yet. Label about {report.target} of your own shots, across projects, to test Agent 3 fairly.</p>
      ) : (
        <>
          <p style={{ fontSize: "0.9rem" }}>
            {report.labelled} labelled. Where Agent 3 decided (keep or reject), it agreed with you on {report.agreed} of {report.decided_by_agent}
            {report.agreement !== null && ` (${Math.round(report.agreement * 100)} %)`}. {report.check.length} clip{report.check.length === 1 ? "" : "s"} it
            asked you to check.
          </p>
          <ul style={{ fontSize: "0.85rem" }}>
            {report.kept_but_you_said_bad.map((p) => (
              <li key={p.sha256} className="hold">Kept, but you said bad: {p.name}{p.note ? ` (${p.note})` : ""}</li>
            ))}
            {report.rejected_but_you_said_good.map((p) => (
              <li key={p.sha256} className="hold">Rejected, but you said good: {p.name} — {p.reasons.join("; ")}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function ShotCard({ shot, canLabel, busy, onLabel }: {
  shot: Shot;
  canLabel: boolean;
  busy: boolean;
  onLabel: (shot: Shot, value: "GOOD" | "BAD" | null, note?: string) => Promise<void>;
}) {
  const [note, setNote] = useState("");
  const m = shot.measures || {};
  return (
    <article className="card" style={{ padding: "0.75rem", display: "grid", gap: "0.5rem", minWidth: 0 }} aria-label={shot.file_name}>
      {shot.frame_url ? (
        // eslint-disable-next-line @next/next/no-img-element -- signed, short-lived links; nothing to optimise
        <img src={`/api${shot.frame_url}`} alt={`Middle frame of ${shot.file_name}`} loading="lazy" style={{ width: "100%", borderRadius: "0.4rem" }} />
      ) : (
        <div className="muted" style={{ aspectRatio: "16 / 9", display: "grid", placeItems: "center", border: "1px solid var(--border)", borderRadius: "0.4rem" }}>
          no frame
        </div>
      )}
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "nowrap", gap: "0.5rem" }}>
        <strong style={{ overflowWrap: "anywhere" }}>{shot.file_name}</strong>
        {shot.verdict && <span className={`status-badge ${VERDICT_CLASS[shot.verdict]}`}>{VERDICT_TEXT[shot.verdict]}</span>}
      </div>
      <p className="muted" style={{ margin: 0 }}>
        {shot.duration_seconds.toFixed(1)} s · {shot.resolution} · {shot.camera ?? "camera unknown"} · {shot.profile && shot.profile !== "unknown" ? shot.profile : "profile unknown"}
        {shot.score !== null && ` · score ${shot.score.toFixed(2)}`}
      </p>
      <ul style={{ fontSize: "0.85rem", margin: 0 }}>
        {shot.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      {shot.measures && (
        <p className="hint" style={{ margin: 0 }}>
          sharpness {m.sharpness ?? "—"} · brightness {m.brightness} · highlights {Math.round((m.clipped_high ?? 0) * 100)} % · shake {m.shake ?? "—"} px ·
          read from the {m.read_from}
        </p>
      )}
      <div className="row" style={{ gap: "0.4rem" }}>
        <span className="muted">Your label:</span>
        <strong>{shot.label === "GOOD" ? "good" : shot.label === "BAD" ? "bad" : "none"}</strong>
        {shot.label_note && <span className="muted">({shot.label_note})</span>}
      </div>
      {canLabel && (
        <>
          <label htmlFor={`note-${shot.sha256}`} className="sr-only">Note for {shot.file_name}</label>
          <input id={`note-${shot.sha256}`} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note (optional)" />
          <div className="row" style={{ gap: "0.4rem" }}>
            <button className="btn" disabled={busy || shot.label === "GOOD"} onClick={() => void onLabel(shot, "GOOD", note).then(() => setNote(""))}>
              Good
            </button>
            <button className="btn" disabled={busy || shot.label === "BAD"} onClick={() => void onLabel(shot, "BAD", note).then(() => setNote(""))}>
              Bad
            </button>
            {shot.label && (
              <button className="btn" disabled={busy} onClick={() => void onLabel(shot, null)}>
                Clear
              </button>
            )}
          </div>
        </>
      )}
    </article>
  );
}
