"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type AgentChange, type CatalogEntry } from "../../lib/api";
import { humanize, useIsOwner } from "../../lib/workflow";
import { ModeSelect } from "../../components/owner";
import { ErrorState, Spinner, StatusBadge } from "../../components/ui";

type Update = (id: string, change: AgentChange) => void;

export default function AgentsPage() {
  const isOwner = useIsOwner();
  const [entries, setEntries] = useState<CatalogEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setEntries(await api.agentCatalog());
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    return () => clearTimeout(timeout);
  }, [load]);

  async function update(id: string, change: AgentChange) {
    setBusy(true);
    setError(null);
    try {
      const entry = await api.updateAgent(id, change);
      setEntries((all) => all && all.map((e) => (e.id === entry.id ? entry : e)));
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!entries) return error ? <ErrorState message={error} onRetry={() => void load()} /> : <Spinner label="Loading agents…" />;

  const agents = entries.filter((e) => e.id.startsWith("agent-"));
  const shared = entries.filter((e) => !e.id.startsWith("agent-"));
  const subAgents = agents.flatMap((a) => a.sub_agents);
  const verified = subAgents.filter((s) => s.status === "VERIFIED" || s.status === "OWNER APPROVED").length;

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Agents</h1>
        <p className="muted">
          {agents.length} main agents with {subAgents.length} sub-agents. {verified} sub-agents are verified by a test. The mode
          you set here counts in projects that use Custom mode.
        </p>
      </header>
      {error && <p role="alert" className="error-text">{error}</p>}
      <Group title={`Main agents (${agents.length})`} entries={agents} isOwner={isOwner} busy={busy} onUpdate={update} />
      <Group title={`Shared components (${shared.length})`} entries={shared} isOwner={isOwner} busy={busy} onUpdate={update} />
    </div>
  );
}

function Group({ title, entries, ...controls }: { title: string; entries: CatalogEntry[]; isOwner: boolean; busy: boolean; onUpdate: Update }) {
  return (
    <section style={{ display: "grid", gap: "0.5rem" }}>
      <h2 style={{ fontSize: "1.1rem", fontWeight: 600 }}>{title}</h2>
      {entries.map((e) => (
        <AgentCard key={e.id} entry={e} {...controls} />
      ))}
    </section>
  );
}

function AgentCard({ entry: e, isOwner, busy, onUpdate }: { entry: CatalogEntry; isOwner: boolean; busy: boolean; onUpdate: Update }) {
  return (
    <article className="card" data-testid={e.id}>
      <div className="row">
        <div style={{ flex: "1 1 18rem", minWidth: 0 }}>
          <h3 style={{ fontWeight: 600 }}>
            <Link href={`/agents/${encodeURIComponent(e.id)}`}>{e.name}</Link>
          </h3>
          <p className="muted">{e.role}</p>
        </div>
        <StatusBadge status={e.status} />
        {isOwner && e.can_disable && (
          <>
            <div style={{ width: "10rem" }}>
              <ModeSelect
                id={`mode-${e.id}`}
                value={e.mode}
                inheritLabel="Default (Hybrid)"
                disabled={busy}
                onChange={(mode) => onUpdate(e.id, { mode })}
              />
            </div>
            <button className="btn" disabled={busy} onClick={() => onUpdate(e.id, { enabled: !e.enabled })}>
              {e.enabled ? "Switch off" : "Switch on"}
            </button>
          </>
        )}
      </div>
      {!e.enabled && <p className="hold">Switched off. Its steps wait until you switch it on.</p>}
      {e.note && <p className="hint">{e.note}</p>}
      {e.stages.length > 0 && <p className="hint">Works on: {e.stages.map(humanize).join(", ")}</p>}
      {e.may_write_to.length > 0 && <p className="hint">May write to: {e.may_write_to.join(", ")}</p>}
      {e.sub_agents.length > 0 && (
        <details style={{ marginTop: "0.5rem" }}>
          <summary className="muted" style={{ cursor: "pointer" }}>
            {e.sub_agents.length} sub-agents
          </summary>
          <ul style={{ display: "grid", gap: "0.35rem", marginTop: "0.5rem" }}>
            {e.sub_agents.map((s) => (
              <li key={s.id} className="row" style={{ fontSize: "0.85rem" }}>
                <span style={{ flex: "1 1 12rem", overflowWrap: "anywhere" }}>
                  {s.name}
                  {s.note && <span className="muted"> · {s.note}</span>}
                  {!s.note && s.evidence && <span className="muted"> · tested by {s.evidence}</span>}
                </span>
                <StatusBadge status={s.status} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}
