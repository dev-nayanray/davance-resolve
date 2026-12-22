"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type PhotoGate, type PhotoGateName, type PhotoRow, type PhotosOverview } from "../../../../lib/api";
import { ErrorState, Spinner } from "../../../../components/ui";

/**
 * Photos (Agents 13–18).
 *
 * Agent 13 checks in and measures every photo and makes the plan; 15 corrects colour and exposure, 14 retouches
 * portraits, 16 replaces backgrounds and fills marked areas, 17 makes the designs, 18 exports and checks the files.
 * Your choices win over the agents. Three decisions are the owner's: the plan, the edit and the final approval. The
 * exported files are locked for everyone but the owner, and the delivery ZIP exists only after the final approval.
 * The originals are only read, never changed.
 */

const GATE_TITLES: Record<PhotoGateName, string> = {
  plan: "Plan approval (step 103)",
  edit: "Edit approval (step 108)",
  final: "Final approval (step 111)",
};
const human = (value: string | null | undefined) => (value ? value.replaceAll("_", " ").toLowerCase() : "not reached yet");
const num = (v: number | null | undefined, digits = 1) => (typeof v === "number" ? v.toFixed(digits) : "—");
type Act = (work: () => Promise<unknown>, done: string) => Promise<void>;
/** A choice's value as a person reads it: "format: jpeg, quality: 92", not JSON. */
const show = (v: any): string =>
  Array.isArray(v) ? v.map(show).join("; ")
    : v && typeof v === "object" ? Object.entries(v).filter(([, x]) => x !== null).map(([k, x]) => `${k.replaceAll("_", " ")}: ${show(x)}`).join(", ")
      : String(v);
/** Only the fields that differ from the choices in force (null takes a choice back). */
const changedOnly = (next: Record<string, any>, now: Record<string, any>) =>
  Object.fromEntries(Object.entries(next).filter(([k, v]) => JSON.stringify(v ?? null) !== JSON.stringify(now[k] ?? null)));

export default function ProjectPhotosPage() {
  const projectId = useParams<{ id: string }>().id;
  const [data, setData] = useState<PhotosOverview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api.photos(projectId));
      setLoadError(null);
    } catch (e: any) {
      setLoadError(e.message);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    return () => clearTimeout(timeout);
  }, [load]);

  const act: Act = async (work, done) => {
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
  };

  if (!data) return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading the photos…" />;

  return (
    <div style={{ display: "grid", gap: "1.25rem", minWidth: 0, overflowWrap: "break-word" }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">← Back to the project</Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Photos</h1>
        <p className="muted">
          The agents check in and measure every photo, correct colour and exposure, retouch portraits, replace backgrounds, make the
          designs, export and check the files. Your choices win over theirs and apply the next time the steps run. The owner
          approves the plan, the edit and the final files. Exported files stay locked until the final approval. The originals are
          only read, never changed.
        </p>
        {data.engine && <p className="muted" style={{ fontSize: "0.85rem" }}>Made by: {data.engine === "resolve" ? "DaVinci Resolve" : "the local engine"}</p>}
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      <Steps data={data} />
      {(data.notes.length > 0 || data.manual_steps.length > 0) && <Notes data={data} />}
      <Decisions data={data} projectId={projectId} busy={busy} act={act} />
      <ProjectChoices data={data} projectId={projectId} busy={busy} act={act} />
      <section aria-labelledby="photos-h" style={{ display: "grid", gap: "0.75rem", minWidth: 0 }}>
        <h2 id="photos-h" style={{ fontWeight: 600 }}>The photos ({data.photos.length})</h2>
        {data.photos.length === 0 ? (
          <p className="card muted">No photos yet. Put them in the project&apos;s 04_Images or 02_Raw_Footage folder; the intake step checks them in.</p>
        ) : (
          <div style={{ display: "grid", gap: "0.75rem", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 22rem), 1fr))" }}>
            {data.photos.map((p) => (
              <PhotoCard key={p.photo} photo={p} data={data} projectId={projectId} busy={busy} act={act} />
            ))}
          </div>
        )}
      </section>
      <ExportAndQC data={data} projectId={projectId} busy={busy} act={act} />
      <History data={data} />
    </div>
  );
}

function Steps({ data }: { data: PhotosOverview }) {
  return (
    <section className="card" aria-labelledby="steps" style={{ minWidth: 0 }}>
      <h2 id="steps" style={{ fontWeight: 600 }}>Where it stands</h2>
      <div className="table-wrap">
        <table className="facts">
          <thead>
            <tr><th>Step</th><th style={NOWRAP}>Status</th><th>What happened</th></tr>
          </thead>
          <tbody>
            {data.steps.map((s) => (
              <tr key={s.stage}>
                <td style={{ minWidth: "7rem", overflowWrap: "break-word" }}>{s.stage} · {s.name}</td>
                <td style={NOWRAP}>{s.status === "NOT_CREATED" ? "not reached yet" : human(s.status)}</td>
                <td>
                  {s.error ? <span className="error-text">{s.error}</span> : s.hold ? <span className="hold">{s.hold}</span> : s.summary || "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Notes({ data }: { data: PhotosOverview }) {
  return (
    <section className="card" aria-labelledby="notes">
      <h2 id="notes" style={{ fontWeight: 600 }}>Notes and steps to do by hand</h2>
      <ul style={{ fontSize: "0.9rem" }}>
        {data.notes.map((n) => <li key={n}>{n}</li>)}
        {data.manual_steps.map((m, i) => <li key={`m${i}`}><strong>{m.step}</strong> ({m.from}){m.how ? `: ${m.how}` : ""}</li>)}
      </ul>
    </section>
  );
}

function Decisions({ data, projectId, busy, act }: { data: PhotosOverview; projectId: string; busy: boolean; act: Act }) {
  const done: Record<PhotoGateName, string> = {
    plan: "Plan approved. Colour, retouching, compositing and design run next.",
    edit: "Edit approved. The export and QC run next.",
    final: "Final approval given. The delivery ZIP is made and unlocked.",
  };
  return (
    <section className="card" aria-labelledby="dec" style={{ minWidth: 0 }}>
      <h2 id="dec" style={{ fontWeight: 600 }}>Decisions</h2>
      <p className="muted" style={{ fontSize: "0.85rem" }}>
        Three decisions, all the owner&apos;s. In AUTO mode the plan and the edit can pass on their own when nothing needs a look; the
        final approval never does.
      </p>
      <div style={{ display: "grid", gap: "0.75rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 18rem), 1fr))" }}>
        {(Object.keys(GATE_TITLES) as PhotoGateName[]).map((name) => (
          <GateBox key={name} name={name} gate={data.gates[name]} canDecide={data.you.can_decide} busy={busy}
            onDecide={(decision, comment) => void act(() => api.decidePhotos(projectId, name, decision, comment), decision === "APPROVE" ? done[name] : "Rejected.")}
            onRevise={(comment, redo) => void act(() => api.photoRevision(projectId, name, comment, redo), `Revision asked: ${redo} runs again, then the steps after it.`)} />
        ))}
      </div>
    </section>
  );
}

function GateBox({ name, gate, canDecide, busy, onDecide, onRevise }: {
  name: PhotoGateName; gate: PhotoGate; canDecide: boolean; busy: boolean;
  onDecide: (decision: "APPROVE" | "REJECT", comment: string) => void;
  onRevise: (comment: string, redo: string) => void;
}) {
  const [reason, setReason] = useState("");
  const [redo, setRedo] = useState(gate.redo_steps[0] || "");
  return (
    <div style={{ border: "1px solid var(--border)", borderRadius: "0.5rem", padding: "0.6rem", minWidth: 0 }}>
      <h3 style={{ fontWeight: 600 }}>{GATE_TITLES[name]}</h3>
      <p style={{ fontSize: "0.9rem" }}>
        {gate.waiting ? <span className="hold">Waiting for the owner&apos;s decision on version {gate.artifact_version}.</span>
          : gate.approved ? "Approved." : <>Status: {human(gate.status)}</>}
      </p>
      {gate.waiting && canDecide && (
        <div style={{ display: "grid", gap: "0.4rem", marginTop: "0.4rem" }}>
          <button className="btn btn-primary" disabled={busy} onClick={() => onDecide("APPROVE", "")}>
            {name === "final" ? "Give the final approval" : `Approve the ${name}`}
          </button>
          <label style={{ fontSize: "0.85rem" }}>What to change, or why it is rejected
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} maxLength={2000} rows={2} style={{ width: "100%" }} />
          </label>
          <label style={{ fontSize: "0.85rem" }}>Go back to
            <select value={redo} onChange={(e) => setRedo(e.target.value)} style={{ width: "100%" }}>
              {gate.redo_steps.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <div className="row" style={{ flexWrap: "wrap", gap: "0.4rem" }}>
            <button className="btn" disabled={busy || reason.trim().length < 3} onClick={() => onRevise(reason.trim(), redo)}>Ask for a revision</button>
            <button className="btn" disabled={busy || !reason.trim()} onClick={() => onDecide("REJECT", reason.trim())}>Reject</button>
          </div>
        </div>
      )}
      {gate.waiting && !canDecide && <p className="muted" style={{ fontSize: "0.85rem" }}>Only the owner decides.</p>}
      {gate.decisions.length > 0 && (
        <ul className="muted" style={{ fontSize: "0.8rem", marginTop: "0.4rem" }}>
          {gate.decisions.map((d, i) => (
            <li key={i}>{human(d.decision)} · {d.version}{d.comments ? ` — ${d.comments}` : ""}{d.decided_at ? ` · ${new Date(d.decided_at).toLocaleString()}` : ""}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** A select whose empty value means "the agents decide" (the choice is taken back). */
function ChoiceSelect({ label, value, options, onChange, disabled }: {
  label: string; value: string; options: [string, string][]; onChange: (v: string) => void; disabled: boolean;
}) {
  return (
    <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>{label}
      <select value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled}>
        <option value="">the agents decide</option>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  );
}

/** Short table cells stay on one line; the table scrolls inside its box on a phone. */
const NOWRAP = { whiteSpace: "nowrap", overflowWrap: "normal" } as const;
const COLOR_OPTIONS: [string, string][] = [["as_shot", "as shot"], ["balanced", "balanced"], ["neutral", "neutral"]];
const RETOUCH_OPTIONS: [string, string][] = [["off", "off"], ["light", "light"], ["natural", "natural"]];

function ProjectChoices({ data, projectId, busy, act }: { data: PhotosOverview; projectId: string; busy: boolean; act: Act }) {
  const now = data.project_choices;
  const exp = now.export || {};
  const [formats, setFormats] = useState<string[]>(now.formats || []);
  const [text, setText] = useState<string>(now.text || "");
  const [look, setLook] = useState<string>(now.look || "");
  const [color, setColor] = useState<string>(now.color || "");
  const [retouch, setRetouch] = useState<string>(now.retouch || "");
  const [format, setFormat] = useState<string>(exp.format || "jpeg");
  const [depth, setDepth] = useState<number>(exp.bit_depth || 8);
  const [longSide, setLongSide] = useState<string>(exp.long_side ? String(exp.long_side) : "");
  const [quality, setQuality] = useState<number>(exp.quality || 92);
  const [metadata, setMetadata] = useState<boolean>(exp.metadata ?? true);
  const can = data.you.can_change;

  const save = () => {
    const changes: Record<string, any> = {
      formats: formats.length ? formats : null, text: text.trim() || null, look: look || null, color: color || null,
      retouch: retouch || null,
      export: { format, bit_depth: format === "jpeg" ? 8 : depth, long_side: longSide ? Number(longSide) : null, quality, metadata },
    };
    const changed = changedOnly(changes, now);
    if (Object.keys(changed).length === 0) return;
    void act(() => api.setPhotoChoices(projectId, "*", changed), "Saved for all photos. They apply the next time the steps run.");
  };

  return (
    <section className="card" aria-labelledby="pc" style={{ minWidth: 0 }}>
      <h2 id="pc" style={{ fontWeight: 600 }}>Choices for all photos</h2>
      <p className="muted" style={{ fontSize: "0.85rem" }}>
        A photo&apos;s own choice wins over these. {can ? "Editors and the owner can change them." : "Only editors and the owner change them."}
      </p>
      <div style={{ display: "grid", gap: "0.6rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 14rem), 1fr))" }}>
        <ChoiceSelect label="Look" value={look} options={Object.entries(data.options.looks)} onChange={setLook} disabled={!can} />
        <ChoiceSelect label="Colour" value={color} options={COLOR_OPTIONS} onChange={setColor} disabled={!can} />
        <ChoiceSelect label="Retouching (portraits)" value={retouch} options={RETOUCH_OPTIONS} onChange={setRetouch} disabled={!can} />
        <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>Text on the designs (up to 120 characters)
          <input value={text} onChange={(e) => setText(e.target.value)} maxLength={120} disabled={!can} />
        </label>
      </div>
      <fieldset style={{ marginTop: "0.6rem", border: "none", padding: 0 }}>
        <legend style={{ fontSize: "0.85rem" }}>Formats to design</legend>
        <div className="row" style={{ flexWrap: "wrap", gap: "0.3rem 1rem" }}>
          {Object.entries(data.options.formats).map(([key, label]) => (
            <label key={key} style={{ fontSize: "0.85rem" }}>
              <input type="checkbox" disabled={!can} checked={formats.includes(key)}
                onChange={(e) => setFormats(e.target.checked ? [...formats, key] : formats.filter((f) => f !== key))} /> {label}
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset style={{ marginTop: "0.6rem", border: "none", padding: 0 }}>
        <legend style={{ fontSize: "0.85rem" }}>Export</legend>
        <div style={{ display: "grid", gap: "0.6rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 10rem), 1fr))" }}>
          <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>Format
            <select value={format} onChange={(e) => setFormat(e.target.value)} disabled={!can}>
              {data.options.export_formats.map((f) => <option key={f} value={f}>{f.toUpperCase()}</option>)}
            </select>
          </label>
          <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>Bit depth
            <select value={format === "jpeg" ? 8 : depth} onChange={(e) => setDepth(Number(e.target.value))} disabled={!can || format === "jpeg"}>
              <option value={8}>8 bit</option>
              <option value={16}>16 bit</option>
            </select>
          </label>
          <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>Long side (px, empty = full size)
            <input type="number" min={320} max={12000} value={longSide} onChange={(e) => setLongSide(e.target.value)} disabled={!can} />
          </label>
          <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>JPEG quality
            <input type="number" min={50} max={100} value={quality} onChange={(e) => setQuality(Number(e.target.value))} disabled={!can || format !== "jpeg"} />
          </label>
          <label style={{ fontSize: "0.85rem", alignSelf: "end" }}>
            <input type="checkbox" checked={metadata} onChange={(e) => setMetadata(e.target.checked)} disabled={!can} /> Keep the metadata
          </label>
        </div>
      </fieldset>
      {can && <p style={{ marginTop: "0.6rem" }}><button className="btn btn-primary" disabled={busy} onClick={save}>Save the choices for all photos</button></p>}
    </section>
  );
}

/** Areas to remove, one per line as x, y, w, h in fractions of the photo (0 to 1). */
const areasToText = (boxes: any[] | undefined) => (boxes || []).map((b) => [b.x, b.y, b.w, b.h].join(", ")).join("\n");
function textToAreas(text: string) {
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((line) => {
    const [x, y, w, h] = line.split(",").map((v) => Number(v.trim()));
    return { x, y, w, h };
  });
}

function PhotoCard({ photo, data, projectId, busy, act }: { photo: PhotoRow; data: PhotosOverview; projectId: string; busy: boolean; act: Act }) {
  const shown = photo.previews.filter((p) => p.src);
  const [step, setStep] = useState(shown.at(-1)?.step || "original");
  const [editing, setEditing] = useState(false);
  const current = shown.find((p) => p.step === step) || shown.at(-1);
  const m = photo.measured;
  const verdictClass = photo.verdict === "reject" ? "error-text" : photo.verdict === "keep" ? "" : "hold";
  return (
    <article className="card" style={{ minWidth: 0, display: "grid", gap: "0.5rem", alignContent: "start" }}>
      <header className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: "0.3rem" }}>
        <strong style={{ overflowWrap: "anywhere" }}>{photo.file}</strong>
        <span className={verdictClass}>{human(photo.verdict)}{photo.kept === false ? " · left out" : ""}</span>
      </header>
      {current?.src ? (
        <figure className="preview" style={{ margin: 0 }}>
          {/* eslint-disable-next-line @next/next/no-img-element -- signed, short-lived links; nothing to optimise */}
          <img src={`/api${current.src}`} alt={`${photo.file}, ${current.step}`} loading="lazy" style={{ width: "100%", height: "auto" }} />
          {current.reasons && current.reasons.length > 0 && <figcaption style={{ fontSize: "0.8rem" }}>{current.reasons.join("; ")}</figcaption>}
        </figure>
      ) : (
        <p className="muted" style={{ fontSize: "0.85rem" }}>{photo.raw ? "A RAW file: the preview is made in DaVinci Resolve." : "No preview yet."}</p>
      )}
      {shown.length > 1 && (
        <div className="row" role="group" aria-label="Show the photo after step" style={{ flexWrap: "wrap", gap: "0.3rem" }}>
          {shown.map((p) => (
            <button key={p.step} className={`btn${p.step === current?.step ? " btn-primary" : ""}`} aria-pressed={p.step === current?.step}
              onClick={() => setStep(p.step)} style={{ fontSize: "0.8rem", padding: "0.15rem 0.5rem" }}>{p.step}</button>
          ))}
        </div>
      )}
      {photo.problems.length > 0 && <p className="hold" style={{ fontSize: "0.85rem" }}>{photo.problems.join("; ")}</p>}
      {photo.duplicate_of && <p className="muted" style={{ fontSize: "0.85rem" }}>Nearly the same as {photo.duplicate_of.slice(0, 12)}…</p>}
      {m && (
        <dl style={{ fontSize: "0.8rem", display: "grid", gridTemplateColumns: "auto minmax(0, 1fr)", gap: "0.1rem 0.8rem" }}>
          <dt className="muted">Sharpness</dt><dd>{num(m.sharpness, 0)}</dd>
          <dt className="muted">Exposure</dt><dd>median {num(m.exposure_median, 2)}{m.suggested_stops ? ` · suggests ${m.suggested_stops > 0 ? "+" : ""}${num(m.suggested_stops, 2)} stops` : ""}</dd>
          <dt className="muted">Colour cast</dt><dd>{m.cast || "—"}</dd>
          <dt className="muted">Noise</dt><dd>{num(m.noise, 1)}</dd>
          <dt className="muted">Faces</dt><dd>{m.faces === null ? "not measured" : m.faces}</dd>
        </dl>
      )}
      {photo.designs.length > 0 && (
        <div>
          <h3 style={{ fontSize: "0.85rem", fontWeight: 600 }}>Designs</h3>
          <div style={{ display: "grid", gap: "0.3rem", gridTemplateColumns: "repeat(auto-fill, minmax(6rem, 1fr))" }}>
            {photo.designs.map((d) => (
              <figure key={d.format} className="preview" style={{ margin: 0 }}>
                {d.src && /* eslint-disable-next-line @next/next/no-img-element -- signed, short-lived links */
                  <img src={`/api${d.src}`} alt={`${photo.file}, ${d.label || d.format}`} loading="lazy" style={{ width: "100%", height: "auto" }} />}
                <figcaption style={{ fontSize: "0.75rem" }}>{d.label || d.format}{d.size ? ` · ${d.size.join("×")}` : ""}</figcaption>
              </figure>
            ))}
          </div>
        </div>
      )}
      {photo.manual_steps.length > 0 && (
        <ul style={{ fontSize: "0.8rem" }} aria-label="Steps to do by hand">
          {photo.manual_steps.map((s, i) => <li key={i}><strong>By hand:</strong> {s.step}{s.how ? ` — ${s.how}` : ""}</li>)}
        </ul>
      )}
      {photo.qc.length > 0 && (
        <p style={{ fontSize: "0.8rem" }}>QC: {photo.qc.map((q) => `${q.kind} ${q.verdict}`).join(" · ")}</p>
      )}
      {Object.keys(photo.choices).length > 0 && (
        <p style={{ fontSize: "0.8rem" }}>Your choices: {Object.entries(photo.choices).map(([k, v]) => `${data.options.fields[k] || k}: ${show(v)}`).join("; ")}</p>
      )}
      {data.you.can_change && (
        editing ? <PhotoChoicesForm photo={photo} data={data} projectId={projectId} busy={busy} act={act} onDone={() => setEditing(false)} />
          : <button className="btn" onClick={() => setEditing(true)}>Change this photo</button>
      )}
    </article>
  );
}

function PhotoChoicesForm({ photo, data, projectId, busy, act, onDone }: {
  photo: PhotoRow; data: PhotosOverview; projectId: string; busy: boolean; act: Act; onDone: () => void;
}) {
  const c = photo.choices;
  const [keep, setKeep] = useState<string>(c.keep || "");
  const [portrait, setPortrait] = useState<string>(c.portrait === undefined ? "" : c.portrait ? "yes" : "no");
  const [look, setLook] = useState<string>(c.look || "");
  const [color, setColor] = useState<string>(c.color || "");
  const [exposure, setExposure] = useState<string>(c.exposure === undefined ? "" : String(c.exposure));
  const [crop, setCrop] = useState<string>(c.crop || "");
  const [retouch, setRetouch] = useState<string>(c.retouch || "");
  const [background, setBackground] = useState<string>(c.background || "");
  const [areas, setAreas] = useState<string>(areasToText(c.remove_objects));
  const [note, setNote] = useState("");
  const others = data.photos.filter((p) => p.photo !== photo.photo);

  const save = () => {
    const changes: Record<string, any> = {
      keep: keep || null, portrait: portrait ? portrait === "yes" : null, look: look || null, color: color || null,
      exposure: exposure.trim() === "" ? null : Number(exposure), crop: crop.trim() || null, retouch: retouch || null,
      background: background || null, remove_objects: areas.trim() ? textToAreas(areas) : null,
    };
    const changed = changedOnly(changes, c);
    if (Object.keys(changed).length === 0) return onDone();
    void act(async () => {
      await api.setPhotoChoices(projectId, photo.photo, changed, note.trim() || undefined);
      onDone();
    }, `Saved for ${photo.file}. It applies the next time the steps run.`);
  };

  const backgrounds: [string, string][] = [["remove", "remove (transparent)"], ["white", "white"],
    ...others.map((p): [string, string] => [`photo:${p.photo}`, `photo: ${p.file}`])];
  if (background.startsWith("colour:")) backgrounds.push([background, background]);
  return (
    <div style={{ display: "grid", gap: "0.4rem", borderTop: "1px solid var(--border)", paddingTop: "0.5rem" }}>
      <ChoiceSelect label="Keep" value={keep} options={[["keep", "keep"], ["leave_out", "leave out"]]} onChange={setKeep} disabled={busy} />
      <ChoiceSelect label="A portrait (retouch it)" value={portrait} options={[["yes", "yes"], ["no", "no"]]} onChange={setPortrait} disabled={busy} />
      <ChoiceSelect label="Look" value={look} options={Object.entries(data.options.looks)} onChange={setLook} disabled={busy} />
      <ChoiceSelect label="Colour" value={color} options={COLOR_OPTIONS} onChange={setColor} disabled={busy} />
      <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>Exposure in stops (−3 to +3, empty = measured)
        <input type="number" step={0.1} min={-3} max={3} value={exposure} onChange={(e) => setExposure(e.target.value)} disabled={busy} />
      </label>
      <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>Crop ratio (such as 4:5, or none)
        <input value={crop} onChange={(e) => setCrop(e.target.value)} maxLength={5} placeholder="4:5" disabled={busy} />
      </label>
      <ChoiceSelect label="Retouching" value={retouch} options={RETOUCH_OPTIONS} onChange={setRetouch} disabled={busy} />
      <ChoiceSelect label="Background" value={background} options={backgrounds} onChange={setBackground} disabled={busy} />
      <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>
        Areas to remove: one per line, as x, y, width, height in fractions of the photo (0 to 1)
        <textarea rows={2} value={areas} onChange={(e) => setAreas(e.target.value)} placeholder="0.6, 0.1, 0.2, 0.2" disabled={busy} />
      </label>
      <label style={{ fontSize: "0.85rem", display: "grid", gap: "0.15rem" }}>Note (optional)
        <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} disabled={busy} />
      </label>
      <div className="row" style={{ gap: "0.4rem", flexWrap: "wrap" }}>
        <button className="btn btn-primary" disabled={busy} onClick={save}>Save</button>
        <button className="btn" disabled={busy} onClick={onDone}>Cancel</button>
      </div>
    </div>
  );
}

function ExportAndQC({ data, projectId, busy, act }: { data: PhotosOverview; projectId: string; busy: boolean; act: Act }) {
  const { files } = data.export;
  const qc = data.qc;
  const unchanged = qc.originals ? qc.originals.filter((o) => o.unchanged).length : null;
  return (
    <section className="card" aria-labelledby="exp" style={{ minWidth: 0 }}>
      <h2 id="exp" style={{ fontWeight: 600 }}>Export, QC and delivery</h2>
      {qc.status ? (
        <p style={{ fontSize: "0.9rem" }}>
          QC: <strong className={qc.status === "FAIL" ? "error-text" : qc.status === "WARN" ? "hold" : ""}>{qc.status}</strong>
          {qc.counts ? ` · ${qc.counts.pass ?? 0} pass, ${qc.counts.warn ?? 0} warn, ${qc.counts.fail ?? 0} fail` : ""}
          {unchanged !== null ? ` · originals unchanged ${unchanged}/${qc.originals!.length}` : ""}
        </p>
      ) : <p className="muted">The export and QC run after the edit approval.</p>}
      {files.length > 0 && (
        <div className="table-wrap">
          <table className="facts">
            <thead><tr><th>File</th><th style={NOWRAP}>Kind</th><th style={NOWRAP}>Format</th><th style={NOWRAP}>Size</th><th /></tr></thead>
            <tbody>
              {files.map((f) => (
                <tr key={f.file}>
                  <td style={{ overflowWrap: "anywhere", minWidth: "8rem" }}>{f.file}</td>
                  <td style={NOWRAP}>{f.kind || "—"}</td>
                  <td style={NOWRAP}>{f.format || "—"}</td>
                  <td style={NOWRAP}>{f.width && f.height ? `${f.width}×${f.height}` : "—"}</td>
                  <td style={NOWRAP}>
                    {f.url ? (
                      <button className="btn" disabled={busy} onClick={() => void act(() => api.downloadPhotoFile(f.url!, f.file), `Downloaded ${f.file}.`)}>Download</button>
                    ) : <span className="muted">locked</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {files.length > 0 && !data.gates.final.approved && (
        <p className="muted" style={{ fontSize: "0.85rem" }}>
          {data.you.can_decide ? "Only you can open these files until you give the final approval." : "Locked until the owner gives the final approval."}
        </p>
      )}
      <p style={{ marginTop: "0.6rem" }}>
        <button className="btn btn-primary" disabled={busy || !data.delivery.allowed}
          onClick={() => void act(() => api.downloadPhotoDelivery(projectId), "Delivery ZIP downloaded.")}>
          Download the delivery ZIP
        </button>{" "}
        {!data.delivery.allowed && <span className="muted" style={{ fontSize: "0.85rem" }}>{data.delivery.why || "not ready yet"}</span>}
      </p>
    </section>
  );
}

function History({ data }: { data: PhotosOverview }) {
  if (data.history.length === 0) return null;
  const nameOf = (sha: string) => (sha === "*" ? "all photos" : data.photos.find((p) => p.photo === sha)?.file || `${sha.slice(0, 12)}…`);
  return (
    <section className="card" aria-labelledby="hist" style={{ minWidth: 0 }}>
      <h2 id="hist" style={{ fontWeight: 600 }}>Changes to the choices</h2>
      <ul style={{ fontSize: "0.8rem" }}>
        {data.history.map((h, i) => (
          <li key={i}>
            {new Date(h.changed_at).toLocaleString()} · {nameOf(h.photo)} · {data.options.fields[h.field] || h.field}:{" "}
            {h.cleared ? "taken back" : show(h.value)}
            {h.note ? ` — ${h.note}` : ""}
          </li>
        ))}
      </ul>
    </section>
  );
}
