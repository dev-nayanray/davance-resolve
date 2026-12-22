"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api, type DuplicateGroup, type LibraryItem, type LicenceRow, type LutLibrary, type ResearchLibrary } from "../../lib/api";
import { StatusBadge, Spinner } from "../../components/ui";

const TABS = [
  ["files", "Files"],
  ["licences", "Licences"],
  ["duplicates", "Same file twice"],
  ["luts", "LUTs"],
  ["research", "Research"],
] as const;
type Tab = (typeof TABS)[number][0];

const size = (bytes: number | null) =>
  bytes === null ? "—" : bytes > 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes > 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.round(bytes / 1e3)} KB`;

export default function LibraryPage() {
  const [tab, setTab] = useState<Tab>("files");
  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Library</h1>
        <p className="muted">Every file, licence and research source across all projects. Nothing here changes a file.</p>
      </header>
      <div className="row" role="tablist">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} className={tab === id ? "btn btn-primary" : "btn"} onClick={() => setTab(id)}>
            {label}
          </button>
        ))}
      </div>
      {tab === "files" && <Files />}
      {tab === "licences" && <Licences />}
      {tab === "duplicates" && <Duplicates />}
      {tab === "luts" && <Luts />}
      {tab === "research" && <Research />}
    </div>
  );
}

function Files() {
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [rights, setRights] = useState("");
  const [shown, setShown] = useState(100);
  const [page, setPage] = useState<{ items: LibraryItem[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    try {
      const result = await api.libraryAssets({ q, kind, rights, limit: shown });
      if (request === latest.current) {
        setPage(result);
        setError(null);
      }
    } catch (e: any) {
      if (request === latest.current) setError(e.message);
    }
  }, [q, kind, rights, shown]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 250); // wait for typing to pause
    return () => clearTimeout(timeout);
  }, [load]);

  return (
    <section style={{ display: "grid", gap: "0.75rem" }}>
      <div className="card form-grid" style={{ alignItems: "end" }}>
        <div>
          <label htmlFor="library-q">Search file or project name</label>
          <input id="library-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. interview" />
        </div>
        <div>
          <label htmlFor="library-kind">Kind</label>
          <select id="library-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">all</option>
            <option value="video">video</option>
            <option value="audio">audio</option>
            <option value="image">image</option>
            <option value="other">other</option>
          </select>
        </div>
        <div>
          <label htmlFor="library-rights">Rights</label>
          <select id="library-rights" value={rights} onChange={(e) => setRights(e.target.value)}>
            <option value="">any</option>
            <option value="CLEARED">cleared</option>
            <option value="CLEARED_WITH_ATTRIBUTION">cleared, with credit</option>
            <option value="PENDING">no licence yet</option>
            <option value="BLOCKED">blocked</option>
          </select>
        </div>
      </div>
      {error && <p role="alert" className="error-text">{error}</p>}
      {!page && !error && <Spinner label="Loading files…" />}
      {page && (
        <>
          <p className="muted">{page.total} file{page.total === 1 ? "" : "s"}</p>
          {page.items.length > 0 && (
            <div className="table-wrap card" style={{ padding: 0 }}>
              <table className="facts">
                <thead>
                  <tr>
                    <th>File</th>
                    <th>Project</th>
                    <th>Kind</th>
                    <th className="num">Size</th>
                    <th>Rights</th>
                  </tr>
                </thead>
                <tbody>
                  {page.items.map((i) => (
                    <tr key={i.id}>
                      <td style={{ overflowWrap: "anywhere" }}>
                        {i.file_name}
                        <div className="muted">
                          {i.folder}
                          {i.copies > 1 && ` · same file ${i.copies}× in the library`}
                        </div>
                      </td>
                      <td>
                        <Link href={`/projects/${i.project_id}/assets`}>{i.project_name}</Link>
                      </td>
                      <td>{i.kind}</td>
                      <td className="num">{size(i.size)}</td>
                      <td>
                        <StatusBadge status={i.rights_state} />
                        {i.license_type && <div className="muted">{i.license_type}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {page.total > page.items.length && (
            <button className="btn" onClick={() => setShown(shown + 100)}>
              Show more ({page.total - page.items.length} left)
            </button>
          )}
        </>
      )}
    </section>
  );
}

function Licences() {
  const [onlyProblems, setOnlyProblems] = useState(true);
  const [rows, setRows] = useState<LicenceRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api
      .licenceRegistry(onlyProblems)
      .then((r) => current && setRows(r))
      .catch((e) => current && setError(e.message));
    return () => {
      current = false;
    };
  }, [onlyProblems]);

  return (
    <section style={{ display: "grid", gap: "0.75rem" }}>
      <label className="check">
        <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} /> Only licences that need
        attention
      </label>
      {error && <p role="alert" className="error-text">{error}</p>}
      {!rows && !error && <Spinner label="Loading licences…" />}
      {rows && rows.length === 0 && <div className="card muted">{onlyProblems ? "No licence needs attention." : "No files yet."}</div>}
      {rows && rows.length > 0 && (
        <div className="table-wrap card" style={{ padding: 0 }}>
          <table className="facts">
            <thead>
              <tr>
                <th>File</th>
                <th>Licence</th>
                <th>Expires</th>
                <th>Needs attention</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.asset_id} data-testid="licence-row">
                  <td style={{ overflowWrap: "anywhere" }}>
                    {r.file_name}
                    <div className="muted">
                      <Link href={`/projects/${r.project_id}/assets`}>{r.project_name}</Link> · {r.folder}
                    </div>
                  </td>
                  <td>
                    {r.license_type || <span className="muted">none</span>}
                    <div className="muted">{r.evidence_pointer ? `evidence: ${r.evidence_pointer}` : "no evidence on file"}</div>
                  </td>
                  <td>{r.expires_at || <span className="muted">—</span>}</td>
                  <td>
                    {r.warnings.length === 0 ? (
                      <span className="muted">nothing</span>
                    ) : (
                      <ul className="warnings">
                        {r.warnings.map((w) => (
                          <li key={w.code}>{w.message}</li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Duplicates() {
  const [groups, setGroups] = useState<DuplicateGroup[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.duplicates().then(setGroups).catch((e) => setError(e.message));
  }, []);
  if (error) return <p role="alert" className="error-text">{error}</p>;
  if (!groups) return <Spinner label="Looking for identical files…" />;
  if (groups.length === 0) return <div className="card muted">No file appears twice.</div>;
  return (
    <section style={{ display: "grid", gap: "0.75rem" }}>
      <p className="muted">Files with identical content (same checksum). Proxies and processed copies are not counted.</p>
      {groups.map((g) => (
        <div key={g.sha256} className="card" style={{ padding: "0.75rem 1rem" }}>
          <div className="muted">
            {g.files.length} copies · {size(g.size)} · checksum {g.sha256.slice(0, 12)}…
          </div>
          <ul style={{ marginTop: "0.25rem", fontSize: "0.85rem" }}>
            {g.files.map((f) => (
              <li key={`${f.project_id}${f.file_path}`} style={{ overflowWrap: "anywhere" }}>
                <Link href={`/projects/${f.project_id}/assets`}>{f.project_name}</Link>: {f.file_path.replace(/\\/g, "/").split("/").pop()}{" "}
                <span className="muted">({f.rights_state.toLowerCase().replaceAll("_", " ")})</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

function Luts() {
  const [lib, setLib] = useState<LutLibrary | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.lutLibrary().then(setLib).catch((e) => setError(e.message));
  }, []);
  if (error) return <p role="alert" className="error-text">{error}</p>;
  if (!lib) return <Spinner label="Reading the LUT folder…" />;
  return (
    <section style={{ display: "grid", gap: "0.75rem" }}>
      {!lib.folder_exists && (
        <p className="hold" style={{ overflowWrap: "anywhere" }}>
          {lib.folder ? `The LUT folder ${lib.folder} does not exist.` : "No LUT folder is set."} Set LUT_LIBRARY_DIR on the server to a
          folder with your .cube files. Only Resolve&apos;s built-in LUTs are available until then.
        </p>
      )}
      <div className="card" style={{ padding: 0 }}>
        <h2 style={{ fontWeight: 600, padding: "0.75rem 1rem 0" }}>LUTs the color step can suggest</h2>
        <div className="table-wrap">
          <table className="facts">
            <tbody>
              {lib.recommended.map((r) => (
                <tr key={r.name}>
                  <td>
                    {r.name}
                    <div className="muted">
                      {r.type} · {r.purpose}
                    </div>
                  </td>
                  <td className={r.available ? "" : "error-text"}>{r.state}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      {lib.folder_exists && (
        <div className="card" style={{ padding: 0 }}>
          <h2 style={{ fontWeight: 600, padding: "0.75rem 1rem 0", overflowWrap: "anywhere" }}>
            Files in {lib.folder} ({lib.files.length}
            {lib.truncated && "+"})
          </h2>
          <div className="table-wrap">
            <table className="facts">
              <tbody>
                {lib.files.map((f) => (
                  <tr key={f.file}>
                    <td style={{ overflowWrap: "anywhere" }}>
                      {f.name}
                      {f.title && f.title !== f.name && <div className="muted">{f.title}</div>}
                    </td>
                    <td>{f.type ? `${f.type}, size ${f.size}` : "—"}</td>
                    <td className={f.ok ? "" : "error-text"}>{f.ok ? "readable" : f.problem}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

const KIND_LABELS: Record<string, string> = {
  FACT: "Fact",
  INTERPRETATION: "Interpretation",
  LEGEND: "Legend",
  DISPUTED: "Disputed",
};

function Research() {
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [lib, setLib] = useState<ResearchLibrary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);

  useEffect(() => {
    const timeout = setTimeout(() => {
      const request = ++latest.current;
      api
        .researchLibrary(q, kind)
        .then((result) => {
          if (request === latest.current) {
            setLib(result);
            setError(null);
          }
        })
        .catch((e) => request === latest.current && setError(e.message));
    }, 250);
    return () => clearTimeout(timeout);
  }, [q, kind]);

  return (
    <section style={{ display: "grid", gap: "0.75rem" }}>
      <div className="card form-grid" style={{ alignItems: "end" }}>
        <div>
          <label htmlFor="research-q">Search sources and findings</label>
          <input id="research-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. castle" />
        </div>
        <div>
          <label htmlFor="research-kind">Kind of finding</label>
          <select id="research-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">all</option>
            {Object.entries(KIND_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
      </div>
      {error && <p role="alert" className="error-text">{error}</p>}
      {!lib && !error && <Spinner label="Loading research…" />}
      {lib && (
        <>
          <div className="card" style={{ padding: 0 }}>
            <h2 style={{ fontWeight: 600, padding: "0.75rem 1rem 0" }}>Findings from approved reports ({lib.findings.length})</h2>
            {lib.findings.length === 0 ? (
              <p className="muted" style={{ padding: "0.5rem 1rem 1rem" }}>
                No approved findings{q || kind ? " match" : " yet"}. Only reports the owner approved appear here.
              </p>
            ) : (
              <div className="table-wrap">
                <table className="facts">
                  <tbody>
                    {lib.findings.map((f) => (
                      <tr key={`${f.report_id}-${f.claim_id}`}>
                        <td style={{ overflowWrap: "anywhere" }}>
                          {f.text}
                          <div className="muted">
                            <Link href={`/projects/${f.project_id}/research?report=${f.report_id}`}>
                              {f.project_name} · report v{f.version}
                            </Link>{" "}
                            · {f.topic}
                          </div>
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>{KIND_LABELS[f.kind] ?? f.kind}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{f.review === "VERIFIED" ? "checked by a person" : f.check.replace("_", " ").toLowerCase()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          <div className="card" style={{ padding: 0 }}>
            <h2 style={{ fontWeight: 600, padding: "0.75rem 1rem 0" }}>Sources ({lib.sources.length})</h2>
            {lib.sources.length === 0 ? (
              <p className="muted" style={{ padding: "0.5rem 1rem 1rem" }}>No sources{q ? " match" : " yet"}.</p>
            ) : (
              <div className="table-wrap">
                <table className="facts">
                  <tbody>
                    {lib.sources.map((s) => (
                      <tr key={s.id}>
                        <td style={{ overflowWrap: "anywhere" }}>
                          {s.name}
                          <div className="muted">
                            {s.publisher ? `${s.publisher} · ` : ""}
                            {s.reference}
                          </div>
                        </td>
                        <td>
                          <Link href={`/projects/${s.project_id}/research`}>{s.project_name}</Link>
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>{s.license_type ?? "no licence"}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{s.verification_status.toLowerCase()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}
