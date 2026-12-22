"use client";

import { useEffect, useState } from "react";
import { api, type AIMonth, type CostLine, type Costs } from "../../lib/api";
import { money } from "../../lib/workflow";
import { ErrorState, Spinner, StatCard } from "../../components/ui";

export default function CostsPage() {
  const [costs, setCosts] = useState<Costs | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.costs().then(setCosts).catch((e) => setError(e.message));
  }, []);

  if (!costs) return error ? <ErrorState message={error} /> : <Spinner label="Loading costs…" />;
  const onlyMock = costs.providers.length > 0 && costs.providers.every((p) => p === "mock");

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Costs</h1>
        <p className="muted">From the usage recorded with every agent result. Software and hosting costs are not included.</p>
      </header>
      {onlyMock && (
        <p className="hold">
          Only the test AI provider (mock) has been used so far, so every cost is $0. Real costs appear once an AI provider is chosen.
        </p>
      )}
      <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
        <StatCard label="Total" value={money(costs.total_usd)} />
        <StatCard label="AI calls" value={costs.ai_calls} />
        <StatCard label="AI providers used" value={costs.providers.join(", ") || "none"} />
      </div>
      <MonthLimit month={costs.ai_month} />
      <CostTable title="By project" lines={costs.by_project} />
      <CostTable title="By agent" lines={costs.by_agent} />
      <CostTable title="By AI model" lines={costs.by_model} />
      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Cost limits</h2>
        {costs.caps.length === 0 ? (
          <p className="muted">No agent has a cost limit per project.</p>
        ) : (
          <ul style={{ fontSize: "0.85rem" }}>
            {costs.caps.map((c) => (
              <li key={c.agent_id}>
                {c.agent_id}: stops at {money(c.cost_cap_per_project_usd)} per project
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function CostTable({ title, lines }: { title: string; lines: CostLine[] }) {
  return (
    <section>
      <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>{title}</h2>
      {lines.length === 0 ? (
        <div className="card muted">Nothing recorded yet.</div>
      ) : (
        <div className="table-wrap card" style={{ padding: 0, margin: 0 }}>
          <table className="facts">
            <thead>
              <tr>
                <th>Name</th>
                <th className="num">Cost</th>
                <th className="num">AI calls</th>
                <th className="num">Tokens in</th>
                <th className="num">Tokens out</th>
              </tr>
            </thead>
            <tbody>
              {lines.map((l) => (
                <tr key={l.key}>
                  <td>{l.label}</td>
                  <td className="num">{money(l.cost_usd)}</td>
                  <td className="num">{l.calls}</td>
                  <td className="num">{l.prompt_tokens.toLocaleString()}</td>
                  <td className="num">{l.completion_tokens.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function MonthLimit({ month }: { month: AIMonth }) {
  const real = month.provider !== "mock";
  const used = month.limit_usd > 0 ? Math.min(100, (month.spent_usd / month.limit_usd) * 100) : 0;
  const since = new Date(month.month_start).toLocaleDateString(undefined, { month: "long", year: "numeric" });
  return (
    <section className="card" aria-labelledby="ai-month">
      <h2 id="ai-month" style={{ fontWeight: 600, marginBottom: "0.5rem" }}>
        AI spending this month ({since})
      </h2>
      {!real ? (
        <p className="muted">
          No paid AI provider is switched on: agents and research use built-in rules and cost nothing. Choosing a provider needs an
          API key, a monthly limit (AI_MONTHLY_LIMIT_USD) and a known price for the model; without all three the system will not start one.
        </p>
      ) : (
        <>
          <p style={{ fontSize: "0.9rem" }}>
            {month.provider} · {month.model} — {money(month.spent_usd)} of {money(month.limit_usd)} used. Calls that would pass the limit are
            refused before they are sent.
          </p>
          <div role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(used)} aria-label="Share of the monthly limit used"
            style={{ height: "0.5rem", background: "var(--border)", borderRadius: "999px", overflow: "hidden", margin: "0.5rem 0" }}>
            <div style={{ width: `${used}%`, height: "100%", background: used >= 90 ? "#b91c1c" : "#2563eb" }} />
          </div>
        </>
      )}
      <ul style={{ fontSize: "0.85rem" }}>
        <li>Calls this month: {month.calls}</li>
        <li>Failed: {month.failed}</li>
        <li>Refused at the limit: {month.refused}</li>
        {month.in_flight > 0 && <li>Running now: {month.in_flight}</li>}
      </ul>
    </section>
  );
}
