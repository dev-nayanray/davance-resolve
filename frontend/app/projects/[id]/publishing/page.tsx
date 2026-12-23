"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  api,
  type PackageChangesInput,
  type PackageComparison,
  type ReviewGate,
  type ReviewOverview,
  type SeoPackage,
} from "../../../../lib/api";
import { useSession } from "../../../../lib/workflow";
import { ErrorState, Spinner } from "../../../../components/ui";

/**
 * Publishing & Review (Agents 10–12).
 *
 * Agent 10 builds the package from the project (titles, description, keywords, chapters); Agent 11 adds an audience
 * report of estimates; Agent 12 is this review: your changes, revision requests, version comparison and the two
 * owner decisions (package, then publishing). The delivery zip and "manually delivered" stay locked until the owner
 * approves. Nothing is uploaded by this system.
 */

const SEO_STAGE = 19;
const GATE_NAMES = { package: "Package approval (step 21)", publish: "Publish approval (step 22)" } as const;
const list = (text: string) => text.split(",").map((t) => t.trim()).filter(Boolean);
const human = (status: string | null | undefined) => (status ? status.replaceAll("_", " ").toLowerCase() : "not reached yet");
const PUBLICATION_TEXT: Record<string, string> = {
  approved: "approved for publishing; not uploaded (no publisher is connected)",
  manual: "you recorded that you uploaded it by hand",
  published: "published",
  failed: "upload failed",
};

type Act = (work: () => Promise<unknown>, done: string) => Promise<void>;

export default function ProjectPublishingPage() {
  const projectId = useParams<{ id: string }>().id;
  const role = useSession().role;
  const [data, setData] = useState<ReviewOverview | null>(null);
  const [thumbnails, setThumbnails] = useState<any[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [review, packages] = await Promise.all([api.review(projectId), api.getPackages(projectId)]);
      setData(review);
      setThumbnails(packages?.thumbnails || []);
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

  if (!data) return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading the package…" />;
  const pkg = data.package;
  const canChange = data.you.can_change && (role === "owner" || role === "editor");
  const canDecide = data.you.can_decide;

  return (
    <div style={{ display: "grid", gap: "1.25rem", minWidth: 0 }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">← Back to {data.project.name}</Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Publishing &amp; Review</h1>
        <p className="muted">
          Agent 10 builds the package from the project itself: your title, the places and people you named, what is said in the cut,
          the plan and the credits. Agent 11 adds an audience report: estimates read from the cut, not measurements of viewers. Here you
          change the package, ask for a revision, compare versions and decide. The delivery zip and &quot;manually delivered&quot; stay
          locked until the owner approves; nothing is uploaded by this system.
        </p>
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      <Steps data={data} />
      {!pkg ? (
        <p className="card muted">
          {data.seo_step ? `The SEO step is ${data.seo_step.status.toLowerCase()}.` : "The SEO step has not run yet. It runs after you approve the final render."}
        </p>
      ) : (
        <>
          {(pkg.warnings.length > 0 || pkg.notes.length > 0) && <Notes pkg={pkg} />}
          <Package pkg={pkg} />
          <Audience pkg={pkg} />
        </>
      )}
      <Platforms data={data} thumbnails={thumbnails} />
      <Decisions data={data} projectId={projectId} canDecide={canDecide} busy={busy} act={act} />
      {pkg && <Changes data={data} pkg={pkg} projectId={projectId} canChange={canChange} canDecide={canDecide} busy={busy} act={act} />}
      <Compare data={data} projectId={projectId} />
      <Delivery data={data} projectId={projectId} canDecide={canDecide} busy={busy} act={act} />
    </div>
  );
}

function Steps({ data }: { data: ReviewOverview }) {
  const rows: [string, string | null][] = [
    ["SEO step (Agents 10 and 11)", data.seo_step ? `${human(data.seo_step.status)} · version ${data.seo_step.version}` : null],
    [GATE_NAMES.package, data.gates.package.waiting ? "waiting for the owner" : data.gates.package.status && human(data.gates.package.status)],
    [GATE_NAMES.publish, data.gates.publish.waiting ? "waiting for the owner" : data.gates.publish.status && human(data.gates.publish.status)],
  ];
  return (
    <section className="card" aria-labelledby="steps">
      <h2 id="steps" style={{ fontWeight: 600 }}>Where it stands</h2>
      <dl style={{ fontSize: "0.9rem", display: "grid", gridTemplateColumns: "minmax(0, 16rem) minmax(0, 1fr)", gap: "0.2rem 1rem" }}>
        {rows.map(([label, value]) => (
          <div key={label} style={{ display: "contents" }}>
            <dt className="muted">{label}</dt>
            <dd>{value || "not reached yet"}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Notes({ pkg }: { pkg: SeoPackage }) {
  return (
    <section className="card" aria-labelledby="pkg-notes">
      <h2 id="pkg-notes" style={{ fontWeight: 600 }}>To look at</h2>
      <ul style={{ fontSize: "0.9rem" }}>
        {pkg.warnings.map((w) => <li key={w} className="hold">{w}</li>)}
        {pkg.notes.map((w) => <li key={w}>{w}</li>)}
      </ul>
    </section>
  );
}

function Package({ pkg }: { pkg: SeoPackage }) {
  const sources = Object.fromEntries(pkg.title_sources.map((t) => [t.title, t.source]));
  const ai = pkg.ai_suggestion;
  return (
    <section className="card" aria-labelledby="pkg" style={{ minWidth: 0 }}>
      <h2 id="pkg" style={{ fontWeight: 600 }}>The package (Agent 10)</h2>
      <p className="muted" style={{ fontSize: "0.85rem" }}>{pkg.summary}</p>

      <h3 style={{ fontWeight: 600, marginTop: "0.75rem" }}>Title</h3>
      <p style={{ fontSize: "1.1rem", overflowWrap: "anywhere" }}><b>{pkg.chosen_title || "—"}</b></p>
      {pkg.chosen_title && <p className="muted" style={{ fontSize: "0.8rem" }}>From {sources[pkg.chosen_title]}.</p>}
      {pkg.titles.length > 1 && (
        <>
          <p style={{ fontSize: "0.9rem", marginTop: "0.5rem" }}>Other titles:</p>
          <ul style={{ fontSize: "0.9rem" }}>
            {pkg.titles.slice(1).map((t) => <li key={t} style={{ overflowWrap: "anywhere" }}>{t} <span className="muted">— {sources[t]}</span></li>)}
          </ul>
        </>
      )}

      <h3 style={{ fontWeight: 600, marginTop: "0.75rem" }}>Description</h3>
      <p className="muted" style={{ fontSize: "0.8rem" }}>
        {pkg.description_source} · {pkg.limits.description?.length ?? pkg.description.length} of {pkg.limits.description?.limit ?? 5000} characters
      </p>
      <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", fontSize: "0.85rem", fontFamily: "inherit", background: "var(--surface-2, transparent)", padding: "0.5rem", border: "1px solid var(--border)", borderRadius: "0.4rem" }}>
        {pkg.description}
      </pre>

      <h3 style={{ fontWeight: 600, marginTop: "0.75rem" }}>Chapters</h3>
      {pkg.chapter_check.ready ? (
        <p className="muted" style={{ fontSize: "0.8rem" }}>From the edit&apos;s sections at their real times; they meet YouTube&apos;s rules (start at 0:00, at least 3, each 10 s or more).</p>
      ) : (
        <p className="hold" style={{ fontSize: "0.85rem" }}>Not in the description: {(pkg.chapter_check.reasons || []).join("; ")}.</p>
      )}
      {pkg.chapters.length > 0 && (
        <div style={{ overflowX: "auto" }}>
          <table style={{ fontSize: "0.85rem", width: "100%" }}>
            <thead><tr><th scope="col">Starts</th><th scope="col">Chapter</th><th scope="col">Length</th><th scope="col">Name from</th></tr></thead>
            <tbody>
              {pkg.chapters.map((c) => (
                <tr key={c.timecode}>
                  <td>{c.timecode}</td>
                  <td>{c.title}</td>
                  <td>{(c.end_seconds - c.start_seconds).toFixed(1)} s</td>
                  <td className="muted">{c.title_source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h3 style={{ fontWeight: 600, marginTop: "0.75rem" }}>Keywords</h3>
      <p className="muted" style={{ fontSize: "0.8rem" }}>Found in the project&apos;s own words. Search volume is <b>unknown</b>: no keyword tool is connected, so no number is given.</p>
      <ul style={{ fontSize: "0.85rem", display: "flex", flexWrap: "wrap", gap: "0.4rem", listStyle: "none", padding: 0 }}>
        {pkg.keywords.map((k) => (
          <li key={k.keyword} style={{ border: "1px solid var(--border)", borderRadius: "1rem", padding: "0.1rem 0.6rem" }}>
            {k.keyword} <span className="muted">· {(k.found_in || []).join(", ")}</span>
          </li>
        ))}
      </ul>
      <p style={{ fontSize: "0.85rem", marginTop: "0.5rem", overflowWrap: "anywhere" }}>
        <b>Tags</b> ({pkg.tags_source}; {pkg.limits.tags?.length ?? 0} of {pkg.limits.tags?.limit ?? 500} characters): {pkg.tags.join(", ") || "—"}
      </p>
      <p style={{ fontSize: "0.85rem" }}><b>Hashtags:</b> {pkg.hashtags.join(" ") || "—"}</p>

      {ai && (
        <div style={{ marginTop: "0.75rem", border: "1px dashed var(--border)", borderRadius: "0.5rem", padding: "0.6rem" }}>
          <h3 style={{ fontWeight: 600 }}>AI suggestion {ai.mock ? "(mock provider: placeholder)" : ""}</h3>
          <p className={ai.mock ? "hold" : "muted"} style={{ fontSize: "0.85rem" }}>{ai.error ? `No suggestion: ${ai.error}` : ai.note}</p>
          {!ai.error && (
            <ul style={{ fontSize: "0.85rem" }} className="muted">
              {(ai.titles || []).map((t) => <li key={t}>{t}</li>)}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

function Audience({ pkg }: { pkg: SeoPackage }) {
  const r = pkg.audience_report;
  if (!r) return null;
  return (
    <section className="card" aria-labelledby="aud" style={{ minWidth: 0 }}>
      <h2 id="aud" style={{ fontWeight: 600 }}>Audience report (Agent 11)</h2>
      <p className="hold" style={{ fontSize: "0.85rem" }}>{r.label}. Every item below is an estimate.</p>

      <h3 style={{ fontWeight: 600, marginTop: "0.5rem" }}>Opening</h3>
      <ul style={{ fontSize: "0.9rem" }}>
        {(r.hook?.findings || []).map((f) => <li key={f.what}>{f.what} <span className="muted">(estimate)</span></li>)}
        {r.hook?.opening_shot && <li>Opening shot: {r.hook.opening_shot.file}{r.hook.opening_shot.score != null ? `, score ${r.hook.opening_shot.score.toFixed(2)}` : ""}</li>}
        {r.hook?.suggested_opening_line && (
          <li>Suggested opening line, said at {r.hook.suggested_opening_line.timecode}: <q>{r.hook.suggested_opening_line.line}</q>{" "}
            <span className="muted">— {r.hook.suggested_opening_line.why} (estimate)</span></li>
        )}
      </ul>

      <h3 style={{ fontWeight: 600, marginTop: "0.5rem" }}>Where viewers may leave</h3>
      {r.retention_risks.length === 0 ? <p className="muted" style={{ fontSize: "0.9rem" }}>Nothing found by the rules of thumb.</p> : (
        <ul style={{ fontSize: "0.9rem" }}>
          {r.retention_risks.map((x) => <li key={`${x.kind}-${x.timecode}`}><b>{x.timecode}</b> {x.kind}: {x.what} <span className="muted">(estimate)</span></li>)}
        </ul>
      )}

      <h3 style={{ fontWeight: 600, marginTop: "0.5rem" }}>Highlights</h3>
      <ul style={{ fontSize: "0.9rem" }}>
        {r.highlights.map((h) => <li key={h.timecode + h.file}><b>{h.timecode}</b> {h.file} ({h.seconds.toFixed(1)} s, score {h.score.toFixed(2)}) <span className="muted">— {h.why}</span></li>)}
      </ul>

      <h3 style={{ fontWeight: 600, marginTop: "0.5rem" }}>Short-video ideas</h3>
      {r.shorts_ideas.length === 0 ? <p className="muted" style={{ fontSize: "0.9rem" }}>No run of whole sentences between 15 and 60 s.</p> : (
        <ul style={{ fontSize: "0.9rem" }}>
          {r.shorts_ideas.map((s) => <li key={s.start}><b>{s.timecode}</b>, {s.seconds.toFixed(0)} s: <q>{s.text}</q> <span className="muted">— {s.why}</span></li>)}
        </ul>
      )}

      <dl className="facts" style={{ fontSize: "0.85rem", marginTop: "0.5rem" }}>
        <dt>How it performs</dt><dd className="muted">Not available: {r.content_performance.why}</dd>
        <dt>Engagement</dt><dd className="muted">Not available: {r.engagement.why}</dd>
      </dl>
      {r.notes.length > 0 && <ul className="muted" style={{ fontSize: "0.85rem" }}>{r.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
    </section>
  );
}

function Platforms({ data, thumbnails }: { data: ReviewOverview; thumbnails: any[] }) {
  return (
    <section className="card" aria-labelledby="plat" style={{ minWidth: 0 }}>
      <h2 id="plat" style={{ fontWeight: 600 }}>Thumbnails and platform packages</h2>
      {thumbnails.length === 0 ? <p className="muted" style={{ fontSize: "0.9rem" }}>No thumbnails yet.</p> : (
        <p style={{ fontSize: "0.9rem" }}>{thumbnails.length} thumbnails: {thumbnails.map((t) => t.variation_id).join(", ")} (see the Sound, Subtitles &amp; Graphics page).</p>
      )}
      {data.platform_packages.length === 0 ? <p className="muted" style={{ fontSize: "0.9rem" }}>No platform packages yet.</p> : (
        <ul style={{ fontSize: "0.9rem" }}>
          {data.platform_packages.map((p) => (
            <li key={p.platform} style={{ overflowWrap: "anywhere" }}>
              <b style={{ textTransform: "capitalize" }}>{p.platform}</b>{p.aspect_ratio ? ` (${p.aspect_ratio})` : ""}: {p.title || <span className="muted">no title on this platform</span>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function GateBox({ name, gate, canDecide, busy, onDecide }: {
  name: "package" | "publish"; gate: ReviewGate; canDecide: boolean; busy: boolean;
  onDecide: (decision: "APPROVE" | "REJECT", comment: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <div style={{ border: "1px solid var(--border)", borderRadius: "0.5rem", padding: "0.6rem", minWidth: 0 }}>
      <h3 style={{ fontWeight: 600 }}>{GATE_NAMES[name]}</h3>
      <p style={{ fontSize: "0.9rem" }}>
        {gate.waiting ? <span className="hold">Waiting for the owner&apos;s decision on version {gate.artifact_version}.</span> : <>Status: {human(gate.status)}</>}
      </p>
      {gate.waiting && canDecide && (
        <div style={{ display: "grid", gap: "0.4rem", marginTop: "0.4rem" }}>
          <button className="btn btn-primary" disabled={busy} onClick={() => onDecide("APPROVE", "")}>
            {name === "package" ? "Approve this package" : "Approve publishing"}
          </button>
          <label style={{ fontSize: "0.85rem" }}>Reason to reject
            <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={2000} style={{ width: "100%" }} />
          </label>
          <button className="btn" disabled={busy || !reason.trim()} onClick={() => onDecide("REJECT", reason)}>Reject</button>
        </div>
      )}
      {gate.waiting && !canDecide && <p className="muted" style={{ fontSize: "0.85rem" }}>Only the owner decides.</p>}
      {gate.decisions.length > 0 && (
        <ul className="muted" style={{ fontSize: "0.8rem", marginTop: "0.4rem" }}>
          {gate.decisions.map((d, i) => (
            <li key={i}>{d.decision.replace("_", " ").toLowerCase()} · {d.artifact_version}{d.comments ? ` — ${d.comments}` : ""}{d.decided_at ? ` · ${new Date(d.decided_at).toLocaleString()}` : ""}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Decisions({ data, projectId, canDecide, busy, act }: {
  data: ReviewOverview; projectId: string; canDecide: boolean; busy: boolean; act: Act;
}) {
  const rejected = [data.gates.package.status, data.gates.publish.status].includes("REJECTED");
  const decide = (gate: "package" | "publish") => (decision: "APPROVE" | "REJECT", comment: string) =>
    void act(() => api.decidePackage(projectId, gate, decision, comment),
      decision === "APPROVE" ? (gate === "package" ? "Package approved. The delivery zip can be downloaded." : "Publishing approved.") : "Rejected.");
  return (
    <section className="card" aria-labelledby="dec" style={{ minWidth: 0 }}>
      <h2 id="dec" style={{ fontWeight: 600 }}>Decisions</h2>
      <p className="muted" style={{ fontSize: "0.85rem" }}>
        Two separate decisions, both the owner&apos;s: first the package, then publishing. To change the package, ask for a revision below.
      </p>
      <div style={{ display: "grid", gap: "0.75rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 18rem), 1fr))" }}>
        <GateBox name="package" gate={data.gates.package} canDecide={canDecide} busy={busy} onDecide={decide("package")} />
        <GateBox name="publish" gate={data.gates.publish} canDecide={canDecide} busy={busy} onDecide={decide("publish")} />
      </div>
      {rejected && canDecide && (
        <p style={{ marginTop: "0.6rem" }}>
          <button className="btn" disabled={busy}
            onClick={() => void act(() => api.restartProject(projectId, SEO_STAGE, "new package version after a rejection"),
              "The SEO step runs again as a new version, with your changes.")}>
            Make a new version of the package
          </button>
        </p>
      )}
    </section>
  );
}

function Changes({ data, pkg, projectId, canChange, canDecide, busy, act }: {
  data: ReviewOverview; pkg: SeoPackage; projectId: string; canChange: boolean; canDecide: boolean; busy: boolean; act: Act;
}) {
  const inForce = Object.fromEntries(data.changes.filter((c) => !c.key).map((c) => [c.field, c.value]));
  const [title, setTitle] = useState<string>(inForce.title || "");
  const [description, setDescription] = useState<string>(inForce.description || "");
  const [tags, setTags] = useState<string>((inForce.tags || []).join(", "));
  const [requireWords, setRequire] = useState<string>((inForce.require_words || []).join(", "));
  const [avoidWords, setAvoid] = useState<string>((inForce.avoid_words || []).join(", "));
  const [addKeywords, setAdd] = useState<string>((inForce.add_keywords || []).join(", "));
  const [removeKeywords, setRemove] = useState<string>((inForce.remove_keywords || []).join(", "));
  const [chapters, setChapters] = useState<Record<string, string>>(
    Object.fromEntries(data.changes.filter((c) => c.field === "chapter_title" && c.key).map((c) => [c.key as string, c.value])));
  const [comment, setComment] = useState("");
  const waiting = data.gates.package.waiting || data.gates.publish.waiting;
  const agentTitle = pkg.title_sources.find((t) => !t.source.startsWith("your title (Review page)"))?.title;

  const collect = (): PackageChangesInput => {
    const out: PackageChangesInput = {};
    const same = (a: string[] | undefined, b: string[]) => JSON.stringify(a || []) === JSON.stringify(b);
    if (title.trim() !== (inForce.title || "")) out.title = title.trim();
    if (description.trim() !== (inForce.description || "")) out.description = description.trim();
    if (!same(inForce.tags, list(tags))) out.tags = list(tags);
    if (!same(inForce.require_words, list(requireWords))) out.require_words = list(requireWords);
    if (!same(inForce.avoid_words, list(avoidWords))) out.avoid_words = list(avoidWords);
    if (!same(inForce.add_keywords, list(addKeywords))) out.add_keywords = list(addKeywords);
    if (!same(inForce.remove_keywords, list(removeKeywords))) out.remove_keywords = list(removeKeywords);
    const named = Object.fromEntries(data.changes.filter((c) => c.field === "chapter_title" && c.key).map((c) => [c.key, c.value]));
    const changed = Object.fromEntries(Object.entries(chapters).filter(([k, v]) => (v || "").trim() !== (named[k] || "")).map(([k, v]) => [k, v.trim()]));
    if (Object.keys(changed).length) out.chapter_titles = changed;
    return out;
  };
  const pending = Object.keys(collect()).length > 0;

  if (!canChange) {
    return (
      <section className="card" aria-labelledby="chg">
        <h2 id="chg" style={{ fontWeight: 600 }}>Changes by hand</h2>
        {data.changes.length === 0 ? <p className="muted">None.</p> : (
          <ul style={{ fontSize: "0.9rem" }}>{data.changes.map((c) => <li key={c.field + (c.key || "")}>{c.label}{c.key ? ` (${c.key})` : ""}: {Array.isArray(c.value) ? c.value.join(", ") : c.value}</li>)}</ul>
        )}
      </section>
    );
  }
  const field = (label: string, value: string, set: (v: string) => void, hint: string, max = 300) => (
    <label style={{ fontSize: "0.9rem", display: "grid", gap: "0.2rem" }}>{label}
      <input value={value} onChange={(e) => set(e.target.value)} maxLength={max} style={{ width: "100%" }} />
      <span className="muted" style={{ fontSize: "0.75rem" }}>{hint}</span>
    </label>
  );
  return (
    <section className="card" aria-labelledby="chg" style={{ minWidth: 0 }}>
      <h2 id="chg" style={{ fontWeight: 600 }}>Your changes and revisions (Agent 12)</h2>
      <p className="muted" style={{ fontSize: "0.85rem" }}>
        Your changes are kept and used every time the SEO step runs, until you clear a field. Saving does not rerun anything; asking for a
        revision (owner) saves them and runs the SEO step again as a new version.
      </p>
      <div style={{ display: "grid", gap: "0.6rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 18rem), 1fr))" }}>
        {field("Your title", title, setTitle, `empty: the agent's own title (${agentTitle || "none"})`, 100)}
        {field("Your tags (comma between)", tags, setTags, "empty: the keywords")}
        {field("Words every title must have", requireWords, setRequire, "comma between")}
        {field("Words to avoid", avoidWords, setAvoid, "in titles, tags and hashtags")}
        {field("Keywords to add", addKeywords, setAdd, "comma between")}
        {field("Keywords to leave out", removeKeywords, setRemove, "comma between")}
      </div>
      <label style={{ fontSize: "0.9rem", display: "grid", gap: "0.2rem", marginTop: "0.6rem" }}>Your description (empty: the agent&apos;s)
        <textarea value={description} onChange={(e) => setDescription(e.target.value)} maxLength={5000} rows={4} style={{ width: "100%" }} />
      </label>
      {pkg.chapters.length > 0 && (
        <fieldset style={{ marginTop: "0.6rem", border: "1px solid var(--border)", borderRadius: "0.5rem", padding: "0.5rem" }}>
          <legend style={{ fontSize: "0.9rem" }}>Chapter names (empty: the agent&apos;s)</legend>
          <div style={{ display: "grid", gap: "0.4rem" }}>
            {pkg.chapters.map((c) => (
              <label key={c.sections[0]} style={{ fontSize: "0.85rem", display: "grid", gap: "0.2rem" }}>{c.timecode} — now &quot;{c.title}&quot;
                <input value={chapters[c.sections[0]] || ""} maxLength={100}
                  onChange={(e) => setChapters({ ...chapters, [c.sections[0]]: e.target.value })} style={{ width: "100%" }} />
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", marginTop: "0.6rem" }}>
        <button className="btn" disabled={busy || !pending}
          onClick={() => void act(() => api.setPackageChanges(projectId, collect()), "Saved. They apply the next time the SEO step runs.")}>
          Save my changes
        </button>
      </div>
      {canDecide && (
        <div style={{ marginTop: "0.8rem", borderTop: "1px solid var(--border)", paddingTop: "0.6rem", display: "grid", gap: "0.4rem" }}>
          <label style={{ fontSize: "0.9rem", display: "grid", gap: "0.2rem" }}>What should change (for the revision)
            <textarea value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} rows={2} style={{ width: "100%" }} />
          </label>
          <button className="btn btn-primary" disabled={busy || !waiting || comment.trim().length < 3}
            onClick={() => void act(() => api.requestRevision(projectId, { ...collect(), comment: comment.trim() }),
              "Revision requested: the SEO step runs again with your changes, then waits for you.")}>
            Ask for a revision
          </button>
          {!waiting && <span className="muted" style={{ fontSize: "0.8rem" }}>A revision can be asked for while a package waits for your decision.</span>}
        </div>
      )}
      {data.changes.length > 0 && (
        <>
          <h3 style={{ fontWeight: 600, marginTop: "0.8rem" }}>In force</h3>
          <ul style={{ fontSize: "0.85rem" }}>
            {data.changes.map((c) => (
              <li key={c.field + (c.key || "")} style={{ overflowWrap: "anywhere" }}>
                {c.label}{c.key ? ` (${c.key})` : ""}: {Array.isArray(c.value) ? c.value.join(", ") : c.value}
                {c.revision ? <span className="muted"> · from a revision</span> : null}{" "}
                <button className="btn" style={{ fontSize: "0.75rem", padding: "0 0.4rem" }} disabled={busy}
                  onClick={() => void act(() => api.setPackageChanges(projectId,
                    c.field === "chapter_title" ? { chapter_titles: { [c.key as string]: "" } } : { [c.field]: Array.isArray(c.value) ? [] : "" }),
                    "Cleared. The agent's own text comes back the next time the SEO step runs.")}>
                  Clear
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Compare({ data, projectId }: { data: ReviewOverview; projectId: string }) {
  const versions = data.versions.filter((v) => v.has_output);
  const [a, setA] = useState(versions[1]?.task_id || "");
  const [b, setB] = useState(versions[0]?.task_id || "");
  const [diff, setDiff] = useState<PackageComparison | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (versions.length < 2) {
    return (
      <section className="card" aria-labelledby="cmp">
        <h2 id="cmp" style={{ fontWeight: 600 }}>Compare versions</h2>
        <p className="muted" style={{ fontSize: "0.9rem" }}>There is one version so far. A revision makes another.</p>
      </section>
    );
  }
  const label = (v: (typeof versions)[number]) => `${v.version} · ${v.status.toLowerCase()} · ${v.title || "no title"}`;
  const items = (title: string, added: string[], removed: string[]) => (added.length || removed.length) ? (
    <li>{title}: {added.map((x) => <ins key={"+" + x} style={{ marginRight: "0.4rem" }}>+ {x}</ins>)}{removed.map((x) => <del key={"-" + x} style={{ marginRight: "0.4rem" }}>− {x}</del>)}</li>
  ) : null;
  return (
    <section className="card" aria-labelledby="cmp" style={{ minWidth: 0 }}>
      <h2 id="cmp" style={{ fontWeight: 600 }}>Compare versions</h2>
      <div style={{ display: "grid", gap: "0.5rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 16rem), 1fr))" }}>
        <label style={{ fontSize: "0.9rem" }}>One version
          <select value={a} onChange={(e) => setA(e.target.value)} style={{ width: "100%" }}>
            {versions.map((v) => <option key={v.task_id} value={v.task_id}>{label(v)}</option>)}
          </select>
        </label>
        <label style={{ fontSize: "0.9rem" }}>Another
          <select value={b} onChange={(e) => setB(e.target.value)} style={{ width: "100%" }}>
            {versions.map((v) => <option key={v.task_id} value={v.task_id}>{label(v)}</option>)}
          </select>
        </label>
      </div>
      <p style={{ marginTop: "0.5rem" }}>
        <button className="btn" disabled={!a || !b || a === b}
          onClick={() => { setErr(null); api.comparePackages(projectId, a, b).then(setDiff).catch((e) => setErr(e.message)); }}>
          Compare
        </button>
      </p>
      {err && <p role="alert" className="error-text">{err}</p>}
      {diff && (
        <div style={{ fontSize: "0.9rem", marginTop: "0.5rem" }}>
          <p>{diff.total_changes} change(s) from {diff.before.version} to {diff.after.version}.</p>
          <ul>
            {diff.title.changed && <li>Title: <del>{diff.title.before}</del> → <ins>{diff.title.after}</ins></li>}
            {items("Other titles", diff.titles.added, diff.titles.removed)}
            {items("Keywords", diff.keywords.added, diff.keywords.removed)}
            {items("Tags", diff.tags.added, diff.tags.removed)}
            {items("Hashtags", diff.hashtags.added, diff.hashtags.removed)}
            {items("Description lines", diff.description.added, diff.description.removed)}
            {diff.chapters.changed && <li>Chapters: <del>{diff.chapters.before.join(" | ") || "none"}</del> → <ins>{diff.chapters.after.join(" | ") || "none"}</ins></li>}
          </ul>
        </div>
      )}
    </section>
  );
}

function Delivery({ data, projectId, canDecide, busy, act }: {
  data: ReviewOverview; projectId: string; canDecide: boolean; busy: boolean; act: Act;
}) {
  const d = data.delivery;
  return (
    <section className="card" aria-labelledby="del" style={{ minWidth: 0 }}>
      <h2 id="del" style={{ fontWeight: 600 }}>Download and delivery</h2>
      <p className="muted" style={{ fontSize: "0.85rem" }}>{d.uploads}.</p>
      <div style={{ display: "grid", gap: "0.5rem", marginTop: "0.4rem" }}>
        <div>
          <button className="btn" disabled={busy || !d.download.allowed}
            onClick={() => void act(() => api.downloadManualDelivery(projectId), "Download started.")}>
            Download the delivery zip
          </button>
          <span className={d.download.allowed ? "muted" : "hold"} style={{ fontSize: "0.8rem", marginLeft: "0.5rem" }}>
            {d.download.allowed ? "The owner approved this package." : `Locked: ${d.download.why}.`}
          </span>
        </div>
        {canDecide && (
          <div>
            <button className="btn btn-primary" disabled={busy || !d.mark_delivered.allowed}
              onClick={() => void act(() => api.markManualDelivery(projectId, "manual"), "Recorded as delivered by hand.")}>
              Record that I uploaded it by hand
            </button>
            <span className={d.mark_delivered.allowed ? "muted" : "hold"} style={{ fontSize: "0.8rem", marginLeft: "0.5rem" }}>
              {d.mark_delivered.allowed ? "Publishing is approved." : `Locked: ${d.mark_delivered.why}.`}
            </span>
          </div>
        )}
      </div>
      <h3 style={{ fontWeight: 600, marginTop: "0.6rem" }}>Publications</h3>
      {d.publications.length === 0 ? <p className="muted" style={{ fontSize: "0.9rem" }}>None.</p> : (
        <ul style={{ fontSize: "0.9rem" }}>
          {d.publications.map((p, i) => <li key={i}><b style={{ textTransform: "capitalize" }}>{p.platform}</b>: {PUBLICATION_TEXT[p.status] || p.status}{p.published_at ? ` · ${new Date(p.published_at).toLocaleString()}` : ""}</li>)}
        </ul>
      )}
    </section>
  );
}
