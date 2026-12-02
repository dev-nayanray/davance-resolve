"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";

export default function AgentsPage() {
  const [agents, setAgents] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listAgentConfigs()
      .then(setAgents)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <p style={{ color: "var(--muted)" }}>Loading…</p>;
  if (error) return <p style={{ color: "#f87171" }}>Error: {error}</p>;

  return (
    <div>
      <h1 style={{ fontSize: "1.5rem", fontWeight: 700, marginBottom: "0.5rem" }}>Agent Configs</h1>
      <p style={{ fontSize: "0.85rem", color: "var(--muted)", marginBottom: "1.5rem" }}>
        The 11 agents share one AI client. Each is a configuration (system prompt + schema + tool
        allow-list + cost caps), not a separate model. Phase 3 wires the real LLM provider.
      </p>

      {agents.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--muted)" }}>
          No agent configs found. Run the seed script to populate the 11 default configs.
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: "0.75rem" }}>
          {agents.map((a) => (
            <div key={a.id} className="card" style={{ padding: "1rem" }}>
              <div style={{ fontWeight: 700, fontSize: "1rem" }}>{a.agent_id}</div>
              <div style={{ fontSize: "0.8rem", color: "var(--muted)", marginTop: "0.25rem" }}>
                version: {a.version}
              </div>
              <div style={{ fontSize: "0.8rem", marginTop: "0.5rem" }}>
                model: <code style={{ background: "var(--background)", padding: "0.1rem 0.3rem", borderRadius: "0.25rem" }}>{a.model_id}</code>
              </div>
              <div style={{ fontSize: "0.8rem", marginTop: "0.25rem" }}>
                max_tokens: {a.max_tokens} · temp: {a.temperature}
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--muted)", marginTop: "0.25rem" }}>
                schema: {a.schema_version}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
