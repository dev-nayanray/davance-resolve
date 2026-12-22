"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type PlanOverview } from "../../../../lib/api";
import { ErrorState, Spinner } from "../../../../components/ui";

const KIND_LABEL: Record<string, string> = { fact: "fact", interpretation: "interpretation", legend: "legend", disputed: "disputed" };

export default function PlanPage() {
  const projectId = useParams<{ id: string }>().id;
  const [data, setData] = useState<PlanOverview | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.productionPlan(projectId));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    return () => clearTimeout(timeout);
  }, [load]);

  if (!data) return error ? <ErrorState message={error} onRetry={() => void load()} /> : <Spinner label="Loading the plan…" />;
  const plan = data.plan;

  return (
    <div style={{ display: "grid", gap: "1.25rem", minWidth: 0 }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">
          ← Back to {data.project_name}
        </Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Production plan</h1>
        <p className="muted">
          Agent 1 writes this plan from the brief and the research you approved. Factual lines come only from approved research, and each
          one names its finding. It follows the research approved now, so approving a new report updates it.
          {data.made_at && ` Step 1 first made it ${new Date(data.made_at).toLocaleString()}`}
          {data.made_at && (data.stored_research_version ? `, with report v${data.stored_research_version}.` : ", before any research was approved.")}
        </p>
      </header>

      {!plan ? (
        <p className="card muted">No plan yet: project intake has not run, or it ran before plans existed. Start the project again from step 1 to make one.</p>
      ) : (
        <>
          {plan.warnings.map((w) => (
            <p key={w} className="hold">{w}</p>
          ))}

          <section className="card" aria-labelledby="direction">
            <h2 id="direction" style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Direction</h2>
            <table className="facts">
              <tbody>
                <tr><th scope="row">Goal</th><td>{plan.direction.goal}</td></tr>
                <tr><th scope="row">Audience</th><td>{plan.direction.audience}</td></tr>
                <tr><th scope="row">Tone</th><td>{plan.direction.tone}</td></tr>
                <tr><th scope="row">Length</th><td>{plan.direction.length_seconds} s</td></tr>
                <tr>
                  <th scope="row">Format</th>
                  <td>
                    {[plan.direction.format.resolution, plan.direction.format.aspect_ratio, plan.direction.format.frame_rate && `${plan.direction.format.frame_rate} fps`]
                      .filter(Boolean)
                      .join(" · ") || "—"}
                    {plan.direction.format.platforms.length > 0 && ` · for ${plan.direction.format.platforms.join(", ")}`}
                  </td>
                </tr>
                <tr>
                  <th scope="row">Research</th>
                  <td>
                    {plan.direction.research_report ? (
                      <Link href={`/projects/${projectId}/research?report=${plan.direction.research_report.report_id}`}>
                        approved report v{plan.direction.research_report.version}
                      </Link>
                    ) : (
                      "none approved yet"
                    )}
                  </td>
                </tr>
              </tbody>
            </table>
          </section>

          <section className="card" aria-labelledby="script" style={{ display: "grid", gap: "0.75rem", minWidth: 0 }}>
            <h2 id="script" style={{ fontWeight: 600 }}>Script outline</h2>
            {plan.script.rule && <p className="hint" style={{ marginTop: 0 }}>{plan.script.rule}</p>}
            {plan.script.sections.map((section) => (
              <div key={section.id}>
                <h3 style={{ fontWeight: 600 }}>
                  {section.title} <span className="muted">· {section.seconds} s · {section.purpose}</span>
                </h3>
                {section.lines.length === 0 ? (
                  <p className="muted">No narration line yet.</p>
                ) : (
                  <ul style={{ fontSize: "0.9rem" }}>
                    {section.lines.map((line) => (
                      <li key={line.finding + section.id} style={{ overflowWrap: "anywhere" }}>
                        {line.text}{" "}
                        <span className="muted">
                          ({KIND_LABEL[line.kind]}, finding {line.finding}
                          {line.sources.length > 0 && ` — ${line.sources.join(", ")}`})
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
            {plan.script.credits.length > 0 && (
              <p className="muted">Credits the video must carry: {plan.script.credits.join("; ")}</p>
            )}
          </section>

          <section className="card" aria-labelledby="storyboard" style={{ padding: 0, minWidth: 0 }}>
            <h2 id="storyboard" style={{ fontWeight: 600, padding: "0.75rem 1rem 0" }}>Storyboard</h2>
            <div className="table-wrap">
              <table className="facts">
                <thead>
                  <tr>
                    <th>Panel</th>
                    <th>Shots needed</th>
                    <th>Narration</th>
                  </tr>
                </thead>
                <tbody>
                  {plan.storyboard.map((p) => (
                    <tr key={p.panel}>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {p.panel}. {p.section}
                        <div className="muted">{p.seconds} s</div>
                      </td>
                      <td>{p.shots_needed.join("; ")}</td>
                      <td>{p.narration ?? <span className="muted">—</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="card" aria-labelledby="schedule" style={{ padding: 0, minWidth: 0 }}>
            <h2 id="schedule" style={{ fontWeight: 600, padding: "0.75rem 1rem 0" }}>Schedule</h2>
            <p className="hint" style={{ padding: "0 1rem" }}>The steps in order. Steps marked “you” wait for your decision; nothing after them runs until you give it.</p>
            <div className="table-wrap">
              <table className="facts">
                <tbody>
                  {plan.schedule.map((s) => (
                    <tr key={s.step}>
                      <td className="num" style={{ width: "2.5rem" }}>{s.step}</td>
                      <td>{s.name}</td>
                      <td style={{ whiteSpace: "nowrap" }}>{s.your_approval ? <strong>you</strong> : s.done_by}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
