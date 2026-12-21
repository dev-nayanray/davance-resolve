import Link from "next/link";
import type { TaskListItem } from "../lib/api";
import { STAGE_LABELS, money } from "../lib/workflow";
import { StatusBadge } from "./ui";

/** Steps with their project, status and cost; each links to its own page. */
export function TaskTable({ tasks, showProject = true }: { tasks: TaskListItem[]; showProject?: boolean }) {
  return (
    <div className="table-wrap card" style={{ padding: 0 }}>
      <table className="facts">
        <thead>
          <tr>
            <th>Step</th>
            {showProject && <th>Project</th>}
            <th>Status</th>
            <th className="num">Cost</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((t) => (
            <tr key={t.id}>
              <td>
                <Link href={`/tasks/${t.id}`}>
                  {t.stage}. {STAGE_LABELS[t.stage] || t.stage_name}
                </Link>
                <div className="muted">{t.responsible}</div>
                {(t.error || t.hold_reason) && <div className={t.error ? "error-text" : "hold"}>{t.error || `On hold: ${t.hold_reason}`}</div>}
              </td>
              {showProject && (
                <td>
                  <Link href={`/projects/${t.project_id}`}>{t.project_name}</Link>
                </td>
              )}
              <td>
                <StatusBadge status={t.work_status} />
              </td>
              <td className="num">{money(t.cost_usd)}</td>
              <td className="muted">{new Date(t.updated_at).toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
