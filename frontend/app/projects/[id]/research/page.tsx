"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  api,
  type ResearchClaim,
  type ResearchOverview,
  type ResearchReport,
  type ResearchSource,
  type SourceCheck,
  type SourceInput,
} from "../../../../lib/api";
import { money, useIsOwner, useSession } from "../../../../lib/workflow";
import { ErrorState, Spinner, StatusBadge } from "../../../../components/ui";

const FOCUS = ["history", "location", "nature", "science"] as const;
const KINDS = ["web", "book", "article", "archive", "interview", "other"];
const SECTIONS = [
  ["facts", "Facts", "Backed by the sources. A fact counts as supported when two independent publishers say it."],
  ["interpretations", "Scholarly interpretations", "What researchers conclude or suggest. Say it as an opinion, with who holds it."],
  ["legends", "Legends and folklore", "Stories people tell. Never present them as fact."],
  ["disputed", "Disputed claims", "Sources disagree or the claim is contested. Show both sides or leave it out."],
  ["uncertain", "Uncertain", "No usable independent source yet. Check before using."],
] as const;
const CHECK_TEXT: Record<string, string> = {
  SUPPORTED: "2+ independent sources",
  SINGLE_SOURCE: "1 source",
  UNCERTAIN: "no usable source",
};
const USAGE_TEXT: Record<string, string> = {
  free: "free to use",
  credit: "copy with credit",
  credit_share_alike: "credit + share alike",
  credit_no_changes: "credit, no changes",
  non_commercial: "non-commercial only",
  check_terms: "check the terms",
  reference_only: "reference only",
  unknown: "licence unknown",
};

export default function ResearchPage() {
  const projectId = useParams<{ id: string }>().id;
  const isOwner = useIsOwner();
  const role = useSession().role;
  const canEdit = role === "owner" || role === "editor";
  const [data, setData] = useState<ResearchOverview | null>(null);
  const [report, setReport] = useState<ResearchReport | null>(null);
  // A library link can open one report: ?report=<id>. The first render shows only a spinner, so reading it here is safe.
  const [selected, setSelected] = useState<number | null>(() =>
    typeof window === "undefined" ? null : Number(new URLSearchParams(window.location.search).get("report")) || null,
  );
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const overview = await api.research(projectId);
      setData(overview);
      setLoadError(null);
      const id = selected ?? overview.reports[0]?.id ?? null;
      if (id !== null) setReport(await api.getResearchReport(projectId, id));
      else setReport(null);
    } catch (e: any) {
      setLoadError(e.message);
    }
  }, [projectId, selected]);

  const waiting = data?.reports.some((r) => r.status === "QUEUED" || r.status === "RUNNING");
  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    const interval = setInterval(() => void load(), waiting ? 3000 : 15000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load, waiting]);

  async function act(action: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    // The message appears only once the page shows the new state, never next to the old one.
    let message: string | null = null;
    try {
      message = await action();
    } catch (e: any) {
      setError(e.message);
    }
    await load();
    setNotice(message);
    setBusy(false);
  }

  if (!data) {
    return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading research…" />;
  }

  return (
    <div style={{ display: "grid", gap: "1.25rem", minWidth: 0 }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">
          ← Back to {data.project_name}
        </Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Research</h1>
        <p className="muted">
          Add the sources you trust, write a brief, and run a report. Every finding quotes its source word for word; a finding whose quote
          is not in the source is thrown out. Only a report you approve reaches the script and description agents.
        </p>
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      <Sources data={data} projectId={projectId} canEdit={canEdit} busy={busy} act={act} />
      {canEdit && <Brief data={data} projectId={projectId} busy={busy} act={act} onStarted={setSelected} />}

      <section className="card" style={{ padding: 0 }}>
        <h2 style={{ fontWeight: 600, padding: "0.75rem 1rem 0" }}>Reports</h2>
        {data.reports.length === 0 ? (
          <p className="muted" style={{ padding: "0.5rem 1rem 1rem" }}>No report yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="facts">
              <tbody>
                {data.reports.map((r) => (
                  <tr key={r.id} aria-current={report?.id === r.id ? "true" : undefined}>
                    <td>
                      <button className="link-button" onClick={() => setSelected(r.id)} style={{ textAlign: "left" }}>
                        v{r.version}: {r.topic}
                      </button>
                      <div className="muted">{r.made_by ?? "waiting for the worker"}</div>
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <StatusBadge status={r.decision ?? r.status} />
                    </td>
                    <td className="num">{money(r.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {report && (
        <ReportView key={report.id} report={report} projectId={projectId} canEdit={canEdit} isOwner={isOwner} busy={busy} act={act} />
      )}
    </div>
  );
}

type Act = (action: () => Promise<string>) => Promise<void>;

function Sources({ data, projectId, canEdit, busy, act }: { data: ResearchOverview; projectId: string; canEdit: boolean; busy: boolean; act: Act }) {
  const empty: SourceInput = { name: "", reference: "", publisher: "", kind: "web", license_type: "", researched_on: "", text: "" };
  const [form, setForm] = useState<SourceInput>(empty);
  const [title, setTitle] = useState("");
  const set = (key: keyof SourceInput) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });

  return (
    <section className="card" style={{ display: "grid", gap: "0.75rem", minWidth: 0 }}>
      <h2 style={{ fontWeight: 600 }}>Sources ({data.sources.length})</h2>
      {data.sources.length === 0 ? (
        <p className="muted">No sources yet. A report reads only the sources listed here; it never searches the web on its own.</p>
      ) : (
        <div className="table-wrap" style={{ margin: 0 }}>
          <table className="facts">
            <thead>
              <tr>
                <th>Source</th>
                <th>Licence</th>
                <th>Checked</th>
              </tr>
            </thead>
            <tbody>
              {data.sources.map((s) => (
                <SourceRow key={s.id} source={s} projectId={projectId} canEdit={canEdit} busy={busy} act={act} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {canEdit && data.wikipedia_enabled && (
        <form
          className="row"
          style={{ flexWrap: "nowrap" }}
          onSubmit={(e) => {
            e.preventDefault();
            void act(async () => {
              const s = await api.addWikipediaSource(projectId, title);
              setTitle("");
              return `Added ${s.name} (${s.text_chars.toLocaleString()} characters, ${s.license_type}).`;
            });
          }}
        >
          <label htmlFor="wiki-title" className="sr-only">Wikipedia article title</label>
          <input id="wiki-title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Wikipedia article, e.g. Sendai" />
          <button type="submit" className="btn" disabled={busy || !title.trim()} style={{ whiteSpace: "nowrap" }}>
            Fetch article
          </button>
        </form>
      )}

      {canEdit && (
        <details>
          <summary style={{ cursor: "pointer", fontWeight: 600 }}>Add a source</summary>
          <form
            style={{ display: "grid", gap: "0.75rem", marginTop: "0.75rem" }}
            onSubmit={(e) => {
              e.preventDefault();
              void act(async () => {
                const body = Object.fromEntries(Object.entries(form).filter(([, v]) => v !== "")) as SourceInput;
                const s = await api.addResearchSource(projectId, body);
                setForm(empty);
                return `Added ${s.name}.`;
              });
            }}
          >
            <div className="form-grid">
              <Field id="src-name" label="Source name *" value={form.name} onChange={set("name")} required />
              <Field id="src-ref" label="URL or reference *" value={form.reference} onChange={set("reference")} required />
              <Field id="src-pub" label="Publisher or owner" value={form.publisher} onChange={set("publisher")} />
              <div>
                <label htmlFor="src-kind">Kind</label>
                <select id="src-kind" value={form.kind} onChange={set("kind")}>
                  {KINDS.map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="src-licence">Licence</label>
                <select id="src-licence" value={form.license_type ?? ""} onChange={set("license_type")}>
                  <option value="">unknown</option>
                  {data.licences.map((l) => (
                    <option key={l}>{l}</option>
                  ))}
                </select>
              </div>
              <Field id="src-date" label="Research date" type="date" value={form.researched_on} onChange={set("researched_on")} />
            </div>
            <Field id="src-restrict" label="Usage restrictions" value={form.usage_restrictions} onChange={set("usage_restrictions")} />
            <Field id="src-credit" label="Credit line (if the licence asks for one)" value={form.attribution} onChange={set("attribution")} />
            <div>
              <label htmlFor="src-text">Text of the source</label>
              <textarea id="src-text" rows={6} value={form.text ?? ""} onChange={set("text")} />
              <p className="hint">Paste the passages you rely on. Findings must quote this text word for word.</p>
            </div>
            <div>
              <button type="submit" className="btn btn-primary" disabled={busy || !form.name || !form.reference}>
                Add source
              </button>
            </div>
          </form>
        </details>
      )}
    </section>
  );
}

function SourceRow({ source: s, projectId, canEdit, busy, act }: { source: ResearchSource; projectId: string; canEdit: boolean; busy: boolean; act: Act }) {
  return (
    <tr>
      <td style={{ overflowWrap: "anywhere" }}>
        {s.name}
        <div className="muted">
          {s.publisher ? `${s.publisher} · ` : ""}
          {s.reference.startsWith("http") ? (
            <a href={s.reference} target="_blank" rel="noreferrer noopener">
              {s.reference}
            </a>
          ) : (
            s.reference
          )}
        </div>
        <div className="muted">
          {s.kind} · {s.text_chars ? `${s.text_chars.toLocaleString()} characters of text` : "no text: findings cannot quote it"}
          {s.researched_on && ` · researched ${s.researched_on}`}
        </div>
      </td>
      <td>
        <span style={{ whiteSpace: "nowrap" }}>{s.license_type ?? "unknown"}</span>
        <div className={s.usage === "unknown" || s.usage === "reference_only" ? "hold" : "muted"}>{USAGE_TEXT[s.usage] ?? s.usage}</div>
      </td>
      <td>
        {canEdit ? (
          <select
            aria-label={`Is ${s.name} reliable?`}
            value={s.verification_status}
            disabled={busy}
            style={{ minWidth: "7.5rem" }}
            onChange={(e) => {
              const value = e.target.value as SourceCheck;
              void act(async () => {
                await api.editResearchSource(projectId, s.id, { verification_status: value });
                return `${s.name}: ${value.toLowerCase()}.`;
              });
            }}
          >
            <option value="UNCHECKED">unchecked</option>
            <option value="RELIABLE">reliable</option>
            <option value="QUESTIONABLE">questionable</option>
          </select>
        ) : (
          s.verification_status.toLowerCase()
        )}
      </td>
    </tr>
  );
}

function Field({
  id,
  label,
  value,
  onChange,
  type = "text",
  required = false,
}: {
  id: string;
  label: string;
  value: string | null | undefined;
  onChange: (e: { target: { value: string } }) => void;
  type?: string;
  required?: boolean;
}) {
  return (
    <div>
      <label htmlFor={id}>{label}</label>
      <input id={id} type={type} value={value ?? ""} onChange={onChange} required={required} />
    </div>
  );
}

function Brief({ data, projectId, busy, act, onStarted }: { data: ResearchOverview; projectId: string; busy: boolean; act: Act; onStarted: (id: number) => void }) {
  const [topic, setTopic] = useState("");
  const [questions, setQuestions] = useState("");
  const [focus, setFocus] = useState<string[]>([]);
  const [notes, setNotes] = useState("");
  const [left, setLeft] = useState<number[]>([]); // sources left out; new sources are in by default

  return (
    <form
      className="card"
      style={{ display: "grid", gap: "0.75rem", minWidth: 0 }}
      onSubmit={(e) => {
        e.preventDefault();
        void act(async () => {
          const r = await api.startResearchReport(projectId, {
            topic,
            questions: questions.split("\n").map((q) => q.trim()).filter(Boolean),
            focus,
            notes: notes || undefined,
            source_ids: data.sources.filter((s) => !left.includes(s.id)).map((s) => s.id),
          });
          onStarted(r.id);
          return `Report v${r.version} is queued. The worker picks it up when it is free.`;
        });
      }}
    >
      <h2 style={{ fontWeight: 600 }}>New research brief</h2>
      <div>
        <label htmlFor="brief-topic">Topic *</label>
        <input id="brief-topic" value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="e.g. Sendai: history and nature" required minLength={3} />
      </div>
      <div>
        <label htmlFor="brief-questions">Questions, one per line</label>
        <textarea id="brief-questions" rows={3} value={questions} onChange={(e) => setQuestions(e.target.value)} />
      </div>
      <fieldset className="row" style={{ border: 0, padding: 0 }}>
        <legend className="muted" style={{ fontSize: "0.85rem" }}>Focus (none = everything)</legend>
        {FOCUS.map((f) => (
          <label key={f} className="row" style={{ gap: "0.3rem", flexWrap: "nowrap" }}>
            <input type="checkbox" checked={focus.includes(f)} onChange={(e) => setFocus(e.target.checked ? [...focus, f] : focus.filter((x) => x !== f))} />
            {f}
          </label>
        ))}
      </fieldset>
      {data.sources.length > 1 && (
        <fieldset style={{ border: 0, padding: 0, display: "grid", gap: "0.25rem" }}>
          <legend className="muted" style={{ fontSize: "0.85rem" }}>Sources to read</legend>
          {data.sources.map((s) => (
            <label key={s.id} className="row" style={{ gap: "0.3rem", flexWrap: "nowrap", alignItems: "start" }}>
              <input type="checkbox" checked={!left.includes(s.id)} onChange={(e) => setLeft(e.target.checked ? left.filter((x) => x !== s.id) : [...left, s.id])} />
              <span style={{ overflowWrap: "anywhere" }}>{s.name}</span>
            </label>
          ))}
        </fieldset>
      )}
      <div>
        <label htmlFor="brief-notes">Notes for the researcher</label>
        <textarea id="brief-notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </div>
      <div>
        <button type="submit" className="btn btn-primary" disabled={busy || topic.trim().length < 3 || data.sources.length === left.length}>
          Run report
        </button>
        {data.sources.length === 0 && <p className="hint">Add a source first.</p>}
      </div>
    </form>
  );
}

function ReportView({ report, projectId, canEdit, isOwner, busy, act }: {
  report: ResearchReport;
  projectId: string;
  canEdit: boolean;
  isOwner: boolean;
  busy: boolean;
  act: Act;
}) {
  const [comment, setComment] = useState("");
  const result = report.result;
  const names = Object.fromEntries((result?.sources ?? []).map((s) => [s.id, s.name]));
  const byId = Object.fromEntries((result?.claims ?? []).map((c) => [c.id, c]));
  const open = report.status === "DONE" && !report.decision;

  return (
    <section className="card" style={{ display: "grid", gap: "1rem", minWidth: 0 }} aria-labelledby="report-title">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 id="report-title" style={{ fontWeight: 600, fontSize: "1.15rem" }}>
          Report v{report.version}: {report.brief.topic}
        </h2>
        <StatusBadge status={report.decision ?? report.status} />
      </div>

      {(report.status === "QUEUED" || report.status === "RUNNING") && <Spinner label={report.status === "QUEUED" ? "Waiting for the worker…" : "Reading the sources…"} />}
      {report.status === "FAILED" && <p role="alert" className="error-text">The report failed: {report.error}</p>}
      {report.decision && (
        <p className={report.decision === "APPROVED" ? "notice" : "hold"}>
          {report.decision === "APPROVED" ? "Approved — the agents now use this report." : "Rejected — the agents do not use it."}
          {report.decision_comment && ` Comment: ${report.decision_comment}`}
        </p>
      )}

      {result && (
        <>
          <div>
            <p>{result.summary}</p>
            {result.ai_summary && <p className="muted">AI summary: {result.ai_summary}</p>}
            <p className="muted" style={{ fontSize: "0.8rem" }}>
              Made by {report.made_by} · cost {money(report.cost_usd)}
            </p>
            {result.warnings.map((w) => (
              <p key={w} className="hold">{w}</p>
            ))}
          </div>

          {SECTIONS.map(([key, title, help]) => {
            const ids = result.sections[key] ?? [];
            if (ids.length === 0) return null;
            return (
              <div key={key} style={{ display: "grid", gap: "0.5rem" }}>
                <h3 style={{ fontWeight: 600 }}>
                  {title} ({ids.length})
                </h3>
                <p className="hint" style={{ marginTop: 0 }}>{help}</p>
                {ids.map((id) => byId[id] && (
                  <Claim key={id} claim={byId[id]} names={names} canReview={canEdit && open} busy={busy}
                    review={(value, note) => act(async () => {
                      await api.reviewResearchClaim(projectId, report.id, id, value, note);
                      return value ? `Finding ${id} marked ${value.toLowerCase()}.` : `Review of ${id} removed.`;
                    })} />
                ))}
              </div>
            );
          })}

          {result.claims.some((c) => c.review === "WRONG") && (
            <details>
              <summary style={{ cursor: "pointer" }}>Marked wrong ({result.claims.filter((c) => c.review === "WRONG").length}) — left out of the report</summary>
              {result.claims.filter((c) => c.review === "WRONG").map((c) => (
                <Claim key={c.id} claim={c} names={names} canReview={canEdit && open} busy={busy}
                  review={(value, note) => act(async () => {
                    await api.reviewResearchClaim(projectId, report.id, c.id, value, note);
                    return `Review of ${c.id} changed.`;
                  })} />
              ))}
            </details>
          )}

          {result.answers.length > 0 && (
            <div>
              <h3 style={{ fontWeight: 600 }}>Questions</h3>
              <ul style={{ fontSize: "0.9rem" }}>
                {result.answers.map((a) => (
                  <li key={a.question}>
                    {a.question} — {a.open ? <span className="hold">no answer in the sources yet</span> : `see ${a.claims.join(", ")}`}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {result.rejected.length > 0 && (
            <details>
              <summary style={{ cursor: "pointer" }}>Thrown out by the quote check ({result.rejected.length})</summary>
              <ul style={{ fontSize: "0.85rem" }}>
                {result.rejected.map((c, i) => (
                  <li key={i} style={{ overflowWrap: "anywhere" }}>
                    {c.text} <span className="error-text">— {c.reason}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}

          <div style={{ minWidth: 0 }}>
            <h3 style={{ fontWeight: 600 }}>Copyright</h3>
            <p className="hint" style={{ marginTop: 0 }}>{result.copyright.note}</p>
            <div className="table-wrap" style={{ margin: "0.5rem 0" }}>
              <table className="facts">
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>May copy?</th>
                    <th>Rule</th>
                  </tr>
                </thead>
                <tbody>
                  {result.copyright.sources.map((row) => (
                    <tr key={row.source_id}>
                      <td>
                        {row.name}
                        <div className="muted">{row.license_type ?? "licence unknown"}</div>
                      </td>
                      <td style={{ whiteSpace: "nowrap" }} className={row.may_copy ? "" : "error-text"}>
                        {row.may_copy ? (row.needs_credit ? "yes, with credit" : "yes") : "no"}
                      </td>
                      <td>{row.rule}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {result.copyright.credits.length > 0 && (
              <>
                <p style={{ fontSize: "0.85rem", fontWeight: 600 }}>Credits the video description must carry</p>
                <ul style={{ fontSize: "0.85rem" }}>
                  {result.copyright.credits.map((c) => (
                    <li key={c} style={{ overflowWrap: "anywhere" }}>{c}</li>
                  ))}
                </ul>
              </>
            )}
          </div>

          <div className="row">
            <button className="btn" disabled={busy} onClick={() => void act(async () => {
              await api.exportResearchReport(projectId, report.id, report.version);
              return "Report downloaded as Markdown.";
            })}>
              Download Markdown
            </button>
          </div>

          {isOwner && open && (
            <div style={{ display: "grid", gap: "0.5rem", borderTop: "1px solid var(--border)", paddingTop: "1rem" }}>
              <h3 style={{ fontWeight: 600 }}>Your decision</h3>
              <p className="hint" style={{ marginTop: 0 }}>
                Approving lets the script and description agents use this report and saves it to the project folder. A decided report
                cannot change; run a new version instead.
              </p>
              <label htmlFor="decision-comment">Comment (needed to reject)</label>
              <textarea id="decision-comment" rows={2} value={comment} onChange={(e) => setComment(e.target.value)} />
              <div className="row">
                <button className="btn btn-primary" disabled={busy} onClick={() => void act(async () => {
                  await api.decideResearchReport(projectId, report.id, "APPROVED", comment);
                  return `Report v${report.version} approved.`;
                })}>
                  Approve report
                </button>
                <button className="btn" disabled={busy || !comment.trim()} onClick={() => void act(async () => {
                  await api.decideResearchReport(projectId, report.id, "REJECTED", comment);
                  return `Report v${report.version} rejected.`;
                })}>
                  Reject
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Claim({ claim, names, canReview, busy, review }: {
  claim: ResearchClaim;
  names: Record<number, string>;
  canReview: boolean;
  busy: boolean;
  review: (value: "VERIFIED" | "WRONG" | null, note?: string) => Promise<void>;
}) {
  const [why, setWhy] = useState<string | null>(null);
  return (
    <article style={{ border: "1px solid var(--border)", borderRadius: "0.5rem", padding: "0.6rem 0.8rem", minWidth: 0 }}>
      <p style={{ overflowWrap: "anywhere" }}>
        <span className="muted">{claim.id}</span> {claim.text}
      </p>
      <p className="muted" style={{ fontSize: "0.75rem" }}>
        {claim.topic} · {CHECK_TEXT[claim.check ?? ""] ?? claim.check} · confidence {claim.confidence}
        {claim.review === "VERIFIED" && <> · <strong>checked by {claim.reviewed_by}</strong></>}
        {claim.review === "WRONG" && <> · <span className="error-text">marked wrong by {claim.reviewed_by}: {claim.review_note}</span></>}
      </p>
      {claim.note && <p className="hint">{claim.note}</p>}
      <ul style={{ fontSize: "0.8rem", marginTop: "0.25rem" }}>
        {claim.evidence.map((ev, i) => (
          <li key={i} style={{ overflowWrap: "anywhere" }}>
            “{ev.quote}” — {names[ev.source_id] ?? `source ${ev.source_id}`}
            {ev.found === null && <span className="hold"> (source has no text; quote not checked)</span>}
          </li>
        ))}
      </ul>
      {canReview && (
        <div className="row" style={{ marginTop: "0.4rem", gap: "0.4rem" }}>
          {claim.review !== "VERIFIED" && (
            <button className="btn" disabled={busy} onClick={() => void review("VERIFIED")}>
              Mark correct
            </button>
          )}
          {claim.review !== "WRONG" && why === null && (
            <button className="btn" disabled={busy} onClick={() => setWhy("")}>
              Mark wrong…
            </button>
          )}
          {claim.review && (
            <button className="btn" disabled={busy} onClick={() => void review(null)}>
              Clear review
            </button>
          )}
        </div>
      )}
      {canReview && why !== null && (
        <form
          className="row"
          style={{ marginTop: "0.4rem", flexWrap: "nowrap" }}
          onSubmit={(e) => {
            e.preventDefault();
            void review("WRONG", why).then(() => setWhy(null));
          }}
        >
          <label htmlFor={`why-${claim.id}`} className="sr-only">Why is {claim.id} wrong?</label>
          <input id={`why-${claim.id}`} value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Why is it wrong?" autoFocus />
          <button type="submit" className="btn" disabled={busy || !why.trim()} style={{ whiteSpace: "nowrap" }}>
            Save
          </button>
        </form>
      )}
    </article>
  );
}
