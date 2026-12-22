"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  api,
  type EditChange,
  type EditChangeInput,
  type EditComparison,
  type EditCut,
  type EditOverview,
  type Grade,
} from "../../../../lib/api";
import { useSession } from "../../../../lib/workflow";
import { ErrorState, Spinner } from "../../../../components/ui";

const EDITING_PLAN_STAGE = 5;
const COLOR_STAGE = 8;
const ROLE_TEXT: Record<string, string> = { A_ROLL: "A-roll", B_ROLL: "B-roll", EXCLUDE: "Leave out" };

const s = (seconds: number | null | undefined) => (seconds === null || seconds === undefined ? "—" : `${seconds.toFixed(1)} s`);

export default function EditPage() {
  const projectId = useParams<{ id: string }>().id;
  const role = useSession().role;
  const canChange = role === "owner" || role === "editor";
  const isOwner = role === "owner";
  const [data, setData] = useState<EditOverview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api.edit(projectId));
      setLoadError(null);
    } catch (e: any) {
      setLoadError(e.message);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    return () => clearTimeout(timeout);
  }, [load]);

  async function act(work: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await work();
      setNotice(done);
    } catch (e: any) {
      setError(e.message);
    }
    await load();
    setBusy(false);
  }

  if (!data) return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading the edit…" />;
  const edit = data.edit;
  const changeCount = Object.keys(data.changes).length;

  return (
    <div style={{ display: "grid", gap: "1.25rem", minWidth: 0 }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">
          ← Back to {data.project_name}
        </Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Edit &amp; Grade</h1>
        <p className="muted">
          Agent 4 cuts the footage: clips with speech are A-roll, the rest B-roll; B-roll covers the A-roll as cutaways; angles recorded at the
          same time become a multi-camera edit. It also cuts a highlight of about 2 minutes and a short of up to 60 seconds. Agents 5 and 6
          correct each camera and add the look. Your changes below are kept and applied every time the edit is made again.
        </p>
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      {!edit ? (
        <p className="card muted">
          {data.version === 0
            ? "There is no edit yet. Agent 4 makes it after the footage analysis."
            : "The latest editing plan was made before edits were recorded. Make it again to see the edit here."}
        </p>
      ) : (
        <>
          <Overview data={data} />
          <Cut title="Main edit" cut={edit.main} sections={edit.sections} />
          <Missing edit={edit} />
          <Multicam edit={edit} />
          <div style={{ display: "grid", gap: "1rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 22rem), 1fr))" }}>
            <Cut title="Highlight (about 2 minutes)" cut={edit.highlight} compact />
            <Cut title="Short (9:16, up to 60 s)" cut={edit.short} compact />
          </div>
        </>
      )}

      <Clips data={data} canChange={canChange} busy={busy} act={act} />

      {isOwner && edit && (
        <section className="card" aria-labelledby="rerun">
          <h2 id="rerun" style={{ fontWeight: 600 }}>Make the edit again</h2>
          <p className="muted" style={{ fontSize: "0.9rem" }}>
            {changeCount} change{changeCount === 1 ? "" : "s"} in force. Making the editing plan again applies them; the steps after it run again
            and wait for your approvals as before. The timelines already in Resolve are kept: the new ones get the next version number.
          </p>
          <button
            className="btn btn-primary"
            disabled={busy}
            onClick={() =>
              void act(
                () => api.restartProject(projectId, EDITING_PLAN_STAGE, "make the edit again with my changes"),
                "The editing plan is being made again. Refresh in a moment to see the new version.",
              )
            }
          >
            Make the edit again with my changes
          </button>
        </section>
      )}

      {data.versions.length >= 2 && <Compare projectId={projectId} versions={data.versions.map((v) => v.version)} />}

      <GradeSection data={data} canChange={canChange} isOwner={isOwner} busy={busy} act={act} projectId={projectId} />
    </div>
  );
}

function Overview({ data }: { data: EditOverview }) {
  const t = data.timelines;
  return (
    <section className="card" aria-labelledby="versions">
      <h2 id="versions" style={{ fontWeight: 600 }}>Version {data.version}</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        {data.versions.length} edit version{data.versions.length === 1 ? "" : "s"}; the latest made{" "}
        {new Date(data.versions[data.versions.length - 1].made_at).toLocaleString()} by rules, with{" "}
        {data.versions[data.versions.length - 1].changes_applied} of your changes applied.
      </p>
      {t.items.length > 0 ? (
        <>
          <p style={{ fontSize: "0.9rem", margin: "0.5rem 0 0.25rem" }}>
            Timelines v{t.version}
            {t.resolve_verified ? " in Resolve:" : " written as OTIO files (Resolve not contacted in this mode):"}
          </p>
          <ul style={{ fontSize: "0.9rem" }}>
            {t.items.map((item) => (
              <li key={item.name}>
                <code>{item.name}</code> · {item.aspect} · {s(item.seconds)}
                {item.dissolves ? ` · ${item.dissolves} dissolve${item.dissolves === 1 ? "" : "s"}` : ""}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="muted" style={{ fontSize: "0.9rem" }}>No timeline yet: it is made after you approve the editing plan.</p>
      )}
    </section>
  );
}

function Cut({ title, cut, sections, compact }: { title: string; cut: EditCut; sections?: { id: string; title: string; target_seconds: number; seconds: number }[]; compact?: boolean }) {
  const id = title.replace(/\W+/g, "-").toLowerCase();
  const notes = [...(cut.notes || []), ...(cut.note ? [cut.note] : [])];
  return (
    <section className="card" aria-labelledby={id} style={{ minWidth: 0 }}>
      <h2 id={id} style={{ fontWeight: 600 }}>{title}</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        {s(cut.seconds)}
        {cut.target_seconds ? ` of ${s(cut.target_seconds)}` : ""} · {cut.aspect} · {cut.tracks.V1.length} shot{cut.tracks.V1.length === 1 ? "" : "s"} on V1
        {cut.tracks.V2.length ? ` · ${cut.tracks.V2.length} cutaway${cut.tracks.V2.length === 1 ? "" : "s"} on V2` : ""}
        {cut.transitions.length ? ` · ${cut.transitions.length} dissolve${cut.transitions.length === 1 ? "" : "s"}` : ""}
        {cut.framing ? ` · ${cut.framing}` : ""}
      </p>
      {notes.length > 0 && (
        <ul style={{ fontSize: "0.85rem" }}>
          {notes.map((n) => (
            <li key={n} className="hold">{n}</li>
          ))}
        </ul>
      )}
      {sections && (
        <div style={{ overflowX: "auto" }}>
          <table className="facts" aria-label="Sections">
            <thead>
              <tr><th scope="col">Section</th><th scope="col">Planned</th><th scope="col">Cut</th></tr>
            </thead>
            <tbody>
              {sections.map((sec) => (
                <tr key={sec.id}><td>{sec.title}</td><td>{s(sec.target_seconds)}</td><td>{s(sec.seconds)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <details open={!compact} style={{ marginTop: "0.5rem" }}>
        <summary>Shots</summary>
        <div style={{ overflowX: "auto" }}>
          <table className="facts" aria-label={`${title} shots`}>
            <thead>
              <tr><th scope="col">Track</th><th scope="col">At</th><th scope="col">Clip</th><th scope="col">Used part</th><th scope="col">Role</th>{!compact && <th scope="col">Section</th>}</tr>
            </thead>
            <tbody>
              {(["V1", "V2"] as const).flatMap((track) =>
                cut.tracks[track].map((e, i) => (
                  <tr key={`${track}-${i}`}>
                    <td>{track}</td>
                    <td>{s(e.start)}</td>
                    <td style={{ overflowWrap: "anywhere" }}>{e.file}</td>
                    <td>{e.in.toFixed(1)}–{e.out.toFixed(1)} s</td>
                    <td>{e.role}</td>
                    {!compact && <td>{e.section}</td>}
                  </tr>
                )),
              )}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

function Missing({ edit }: { edit: NonNullable<EditOverview["edit"]> }) {
  return (
    <section className="card" aria-labelledby="missing">
      <h2 id="missing" style={{ fontWeight: 600 }}>Missing shots</h2>
      {edit.missing_shots.length === 0 ? (
        <p className="muted">Every section has the footage its plan asks for.</p>
      ) : (
        <ul style={{ fontSize: "0.9rem" }}>
          {edit.missing_shots.map((m, i) => (
            <li key={i} className="hold">
              <strong>{String(m.title ?? m.section)}</strong>: {m.reason}
              {Array.isArray(m.shots_needed) && m.shots_needed.length > 0 && ` — needs: ${(m.shots_needed as string[]).join(", ")}`}
            </li>
          ))}
        </ul>
      )}
      {edit.left_out_by_you.length > 0 && (
        <p className="muted" style={{ fontSize: "0.85rem" }}>Left out by you: {edit.left_out_by_you.map((l) => l.file).join(", ")}</p>
      )}
    </section>
  );
}

function Multicam({ edit }: { edit: NonNullable<EditOverview["edit"]> }) {
  if (edit.multicam.length === 0) return null;
  return (
    <section className="card" aria-labelledby="multicam">
      <h2 id="multicam" style={{ fontWeight: 600 }}>Multi-camera</h2>
      {edit.multicam.map((g) => (
        <p key={g.group} style={{ fontSize: "0.9rem" }}>
          {g.angles.map((a) => `${a.file} (${a.camera ?? "camera unknown"}, +${a.offset_seconds.toFixed(1)} s)`).join(" · ")}
          <br />
          <span className="muted">Synced {g.sync}.</span>
        </p>
      ))}
    </section>
  );
}

function Clips({ data, canChange, busy, act }: {
  data: EditOverview;
  canChange: boolean;
  busy: boolean;
  act: (work: () => Promise<unknown>, done: string) => Promise<void>;
}) {
  const byClip = new Map((data.edit?.clips || []).map((c) => [c.source_file_id, c]));
  return (
    <section className="card" aria-labelledby="clips" style={{ minWidth: 0 }}>
      <h2 id="clips" style={{ fontWeight: 600 }}>Clips and your changes</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        Set a clip&apos;s role, the section it belongs to, or the part of it to use. A change applies the next time the edit is made, and every
        time after, until you take it back.
      </p>
      {data.clips.length === 0 && <p className="muted">No analysed clips yet.</p>}
      <div style={{ display: "grid", gap: "0.75rem" }}>
        {data.clips.map((clip) => (
          <ClipRow
            key={clip.sha256}
            clip={clip}
            used={byClip.get(clip.sha256)}
            change={data.changes[clip.sha256]}
            sections={data.sections}
            canChange={canChange}
            busy={busy}
            onSave={(change) => act(() => api.setEditChange(data.project_id, clip.sha256, change), `Change saved for ${clip.file_name}.`)}
            onClear={() => act(() => api.clearEditChange(data.project_id, clip.sha256), `Change taken back for ${clip.file_name}.`)}
          />
        ))}
      </div>
    </section>
  );
}

function ClipRow({ clip, used, change, sections, canChange, busy, onSave, onClear }: {
  clip: EditOverview["clips"][number];
  used?: NonNullable<EditOverview["edit"]>["clips"][number];
  change?: EditChange;
  sections: { id: string; title: string }[];
  canChange: boolean;
  busy: boolean;
  onSave: (change: EditChangeInput) => Promise<void>;
  onClear: () => Promise<void>;
}) {
  const [role, setRole] = useState<string>(change?.role ?? "");
  const [panel, setPanel] = useState<string>(change?.panel ?? "");
  const [from, setFrom] = useState<string>(change?.in_seconds?.toString() ?? "");
  const [to, setTo] = useState<string>(change?.out_seconds?.toString() ?? "");
  const [note, setNote] = useState("");
  const label = `${clip.file_name}`;
  function save() {
    const body: EditChangeInput = {};
    if (role) body.role = role as EditChangeInput["role"];
    if (panel) body.panel = panel;
    if (from !== "") body.in_seconds = Number(from);
    if (to !== "") body.out_seconds = Number(to);
    if (note.trim()) body.note = note.trim();
    void onSave(body);
  }
  return (
    <article style={{ borderTop: "1px solid var(--border)", paddingTop: "0.6rem", minWidth: 0 }} aria-label={label}>
      <div className="row" style={{ justifyContent: "space-between", gap: "0.5rem" }}>
        <strong style={{ overflowWrap: "anywhere" }}>{clip.file_name}</strong>
        <span className="muted" style={{ fontSize: "0.85rem" }}>
          {s(clip.duration_seconds)} · {clip.camera ?? "camera unknown"} · {clip.speech ? "speech" : "no speech"}
        </span>
      </div>
      <p style={{ fontSize: "0.85rem", margin: "0.25rem 0" }}>
        {used ? (
          <>
            {used.role} ({used.role_source}){used.pinned_to ? ` · pinned to ${used.pinned_to}` : ""} · uses {used.range[0].toFixed(1)}–
            {used.range[1].toFixed(1)} s · {used.in_main_timeline ? "in the main edit" : "not in the main edit"}
          </>
        ) : (
          <span className="muted">Not in the latest edit (left out, or the edit was made before this clip).</span>
        )}
      </p>
      {change && (
        <p className="notice" style={{ fontSize: "0.85rem", margin: "0.25rem 0" }}>
          Your change: {[change.role && ROLE_TEXT[change.role], change.panel && `section ${change.panel}`,
            (change.in_seconds !== null || change.out_seconds !== null) && `use ${change.in_seconds ?? 0}–${change.out_seconds ?? "end"} s`,
            change.note].filter(Boolean).join(" · ")}
        </p>
      )}
      {canChange && (
        <div className="row" style={{ gap: "0.5rem", alignItems: "end" }}>
          <label style={{ display: "grid", fontSize: "0.8rem" }}>
            Role
            <select value={role} onChange={(e) => setRole(e.target.value)} disabled={busy}>
              <option value="">Agent decides</option>
              <option value="A_ROLL">A-roll</option>
              <option value="B_ROLL">B-roll</option>
              <option value="EXCLUDE">Leave out</option>
            </select>
          </label>
          <label style={{ display: "grid", fontSize: "0.8rem" }}>
            Section
            <select value={panel} onChange={(e) => setPanel(e.target.value)} disabled={busy}>
              <option value="">Agent decides</option>
              {sections.map((sec) => (
                <option key={sec.id} value={sec.id}>{sec.title}</option>
              ))}
            </select>
          </label>
          <label style={{ display: "grid", fontSize: "0.8rem" }}>
            From (s)
            <input type="number" min={0} step={0.1} value={from} onChange={(e) => setFrom(e.target.value)} disabled={busy} style={{ width: "6rem" }} />
          </label>
          <label style={{ display: "grid", fontSize: "0.8rem" }}>
            To (s)
            <input type="number" min={0} step={0.1} value={to} onChange={(e) => setTo(e.target.value)} disabled={busy} style={{ width: "6rem" }} />
          </label>
          <label style={{ display: "grid", fontSize: "0.8rem", flex: "1 1 10rem" }}>
            Note
            <input value={note} onChange={(e) => setNote(e.target.value)} disabled={busy} maxLength={1000} />
          </label>
          <button className="btn btn-primary" disabled={busy || (!role && !panel && from === "" && to === "")} onClick={save}>
            Save change
          </button>
          {change && (
            <button className="btn" disabled={busy} onClick={() => void onClear()}>
              Take back
            </button>
          )}
        </div>
      )}
    </article>
  );
}

function Compare({ projectId, versions }: { projectId: string; versions: number[] }) {
  const [a, setA] = useState(versions[versions.length - 2]);
  const [b, setB] = useState(versions[versions.length - 1]);
  const [result, setResult] = useState<EditComparison | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function run() {
    setError(null);
    try {
      setResult(await api.compareEdits(projectId, a, b));
    } catch (e: any) {
      setError(e.message);
      setResult(null);
    }
  }
  const d = result?.edit;
  return (
    <section className="card" aria-labelledby="compare" style={{ minWidth: 0 }}>
      <h2 id="compare" style={{ fontWeight: 600 }}>Compare versions</h2>
      <div className="row" style={{ gap: "0.5rem", alignItems: "end" }}>
        <label style={{ display: "grid", fontSize: "0.8rem" }}>
          Older
          <select value={a} onChange={(e) => setA(Number(e.target.value))}>
            {versions.map((v) => <option key={v} value={v}>Version {v}</option>)}
          </select>
        </label>
        <label style={{ display: "grid", fontSize: "0.8rem" }}>
          Newer
          <select value={b} onChange={(e) => setB(Number(e.target.value))}>
            {versions.map((v) => <option key={v} value={v}>Version {v}</option>)}
          </select>
        </label>
        <button className="btn" onClick={() => void run()}>Compare</button>
      </div>
      {error && <p role="alert" className="error-text">{error}</p>}
      {d && (
        <div style={{ fontSize: "0.9rem", marginTop: "0.5rem" }}>
          {d.same ? (
            <p>The two edits use the same clips in the same way.</p>
          ) : (
            <ul>
              {d.role_changes.map((r) => <li key={`r-${r.file}`}>{r.file}: {r.before} → {r.after} ({r.because})</li>)}
              {d.added.map((r) => <li key={`a-${r.file}`}>Added {r.file} ({s(r.seconds)})</li>)}
              {d.removed.map((r) => <li key={`x-${r.file}`}>Removed {r.file} ({s(r.seconds)})</li>)}
              {d.trimmed.map((r) => <li key={`t-${r.file}`}>Trimmed {r.file}: {s(r.seconds_before)} → {s(r.seconds_after)}</li>)}
              {d.moved.map((r) => (
                <li key={`m-${r.file}`}>
                  Moved {r.file}: {r.sections_before.join(", ")} ({r.tracks_before.join(", ")}) → {r.sections_after.join(", ")} ({r.tracks_after.join(", ")})
                </li>
              ))}
            </ul>
          )}
          <p className="muted">
            Lengths: {Object.entries(d.totals).map(([k, v]) => `${k} ${s(v.before)} → ${s(v.after)}`).join(" · ")}
          </p>
          <p className="muted">{result?.grade ? (result.grade.same ? "Grade: unchanged." : `Grade: ${result.grade.changed.length} clip(s) changed; look ${result.grade.look_before} → ${result.grade.look_after}.`) : result?.grade_note}</p>
        </div>
      )}
    </section>
  );
}

function GradeSection({ data, canChange, isOwner, busy, act, projectId }: {
  data: EditOverview;
  canChange: boolean;
  isOwner: boolean;
  busy: boolean;
  act: (work: () => Promise<unknown>, done: string) => Promise<void>;
  projectId: string;
}) {
  const [look, setLook] = useState(data.look.current);
  const [lut, setLut] = useState(data.look.lut ?? "");
  const grade: Grade | null = data.grade;
  return (
    <section className="card" aria-labelledby="grade" style={{ minWidth: 0 }}>
      <h2 id="grade" style={{ fontWeight: 600 }}>Colour: correction and look</h2>
      {canChange && (
        <div className="row" style={{ gap: "0.5rem", alignItems: "end", marginBottom: "0.75rem" }}>
          <label style={{ display: "grid", fontSize: "0.8rem" }}>
            Look
            <select value={look} onChange={(e) => setLook(e.target.value)} disabled={busy}>
              {data.look.choices.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
            </select>
          </label>
          <label style={{ display: "grid", fontSize: "0.8rem", flex: "1 1 12rem" }}>
            Creative LUT (a .cube in the LUT folder, optional)
            <input value={lut} onChange={(e) => setLut(e.target.value)} disabled={busy} placeholder="Documentary-Natural.cube" />
          </label>
          <button className="btn" disabled={busy} onClick={() => void act(() => api.setLook(projectId, look, lut.trim() || null), "Look saved: it is used the next time the colour step runs.")}>
            Save look
          </button>
          {isOwner && grade && (
            <button className="btn" disabled={busy} onClick={() => void act(() => api.restartProject(projectId, COLOR_STAGE, "grade again with the chosen look"), "The colour step is running again.")}>
              Grade again
            </button>
          )}
        </div>
      )}
      <p className="muted" style={{ fontSize: "0.85rem" }}>{data.look.choices.find((c) => c.id === look)?.about}</p>
      {!grade ? (
        <p className="muted">No grade yet: Agents 5 and 6 run after the timeline is made.</p>
      ) : (
        <>
          <p style={{ fontSize: "0.9rem" }}>
            Look: {grade.look_title}{grade.look_lut ? ` + ${grade.look_lut}` : ""}. Cameras matched to {grade.reference_camera ?? "the first camera"} (the A-roll camera).
          </p>
          <div style={{ overflowX: "auto" }}>
            <table className="facts" aria-label="Cameras">
              <thead>
                <tr><th scope="col">Camera</th><th scope="col">Clips</th><th scope="col">Brightness before</th><th scope="col">After</th><th scope="col">Matched</th></tr>
              </thead>
              <tbody>
                {grade.cameras.map((c) => (
                  <tr key={c.camera}>
                    <td>{c.camera}{c.reference ? " (reference)" : ""}</td>
                    <td>{c.clips}</td>
                    <td>{c.luma_before?.toFixed(2) ?? "—"}</td>
                    <td>{c.luma_after?.toFixed(2) ?? "—"}</td>
                    <td>{c.matched === undefined ? "—" : c.matched ? "yes" : `no (${((c.difference_to_reference ?? 0) * 100).toFixed(0)} % off)`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ol style={{ fontSize: "0.85rem" }}>
            {grade.node_plan.map((n) => <li key={n.index}>Node {n.index}, {n.name}: {n.what}</li>)}
          </ol>
          <div style={{ display: "grid", gap: "0.5rem" }}>
            {grade.clips.map((c) => (
              <article key={c.source_file_id} aria-label={`Grade of ${c.file}`} style={{ borderTop: "1px solid var(--border)", paddingTop: "0.5rem" }}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong style={{ overflowWrap: "anywhere" }}>{c.file}</strong>
                  <span className={`status-badge ${c.qc.passed ? "status-APPROVED" : "status-REJECTED"}`}>{c.qc.passed ? "Check passed" : "Check failed"}</span>
                </div>
                <p style={{ fontSize: "0.85rem", margin: "0.25rem 0" }}>{c.reasons.join("; ")}</p>
                {c.qc.before && c.qc.after && (
                  <p className="muted" style={{ fontSize: "0.8rem", margin: 0 }}>
                    Measured on the frames: brightness {c.qc.before.luma.toFixed(2)} → {c.qc.after.luma.toFixed(2)}; colour cast{" "}
                    {(c.qc.before.balance * 100).toFixed(0)} % → {(c.qc.after.balance * 100).toFixed(0)} %
                  </p>
                )}
                {[...c.qc.problems, ...c.at_limit].map((p) => <p key={p} className="hold" style={{ fontSize: "0.8rem", margin: 0 }}>{p}</p>)}
              </article>
            ))}
          </div>
          <p className="muted" style={{ fontSize: "0.8rem" }}>Limits: {grade.limits.join("; ")}.</p>
        </>
      )}
    </section>
  );
}
