"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type Project } from "../../../../lib/api";
import { Badge, Card, Spinner, ErrorState, SectionHeader, Button } from "../../../../components/ui";

const STAGE_NAMES: Record<number, string> = {
  1: "Project Intake", 2: "Media Scan", 3: "Rights Intake", 4: "Footage Analysis",
  5: "Editing Plan", 6: "Editing Plan Approval", 7: "Resolve Timeline",
  8: "Color", 9: "Color Approval", 10: "Fusion", 11: "Audio", 12: "Audio Approval",
  13: "Final Rights Review", 14: "Pre-render QC", 15: "Render", 16: "Post-render QC",
  17: "Final Render Approval", 18: "Thumbnail", 19: "SEO", 20: "Social Publishing Package",
  21: "Package Approval", 22: "Publish Approval", 23: "Publishing / Manual Delivery",
  24: "Final Delivery",
};

export default function ProjectWorkspacePage() {
  const params = useParams();
  const projectId = params.id as string;
  const [project, setProject] = useState<Project | null>(null);
  const [assets, setAssets] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [p, a] = await Promise.all([
        api.getProject(projectId),
        api.listAssets(projectId).catch(() => []),
      ]);
      setProject(p);
      setAssets(a as any[]);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    const interval = setInterval(() => void load(), 5000);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [load]);

  if (loading) return <Spinner label="Loading project…" />;
  if (error) return <ErrorState message={error} />;
  if (!project) return <ErrorState message="Project not found" />;

  const tasks = (project.tasks || []).slice().sort((a, b) => a.stage - b.stage);
  const runningTasks = tasks.filter((t) => t.status === "RUNNING");
  const failedTasks = tasks.filter((t) => t.status === "FAILED" || t.status === "NEEDS_REVIEW");
  const totalCost = tasks.reduce((sum, t) => sum + (t.cost_usd || 0), 0);

  // Group assets by folder.
  const byFolder = assets.reduce<Record<string, any[]>>((acc, a) => {
    (acc[a.folder] ||= []).push(a);
    return acc;
  }, {});

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold text-slate-100">{project.name}</h1>
            <Badge status={project.status}>{project.status}</Badge>
          </div>
          <p className="text-sm text-slate-400 mt-1">
            {project.type} · {project.slug} · created {new Date(project.created_at).toLocaleDateString()}
          </p>
        </div>
        <div className="flex gap-2">
          <Link href={`/projects/${projectId}`}><Button variant="secondary">Timeline</Button></Link>
          <Link href={`/projects/${projectId}/qc`}><Button variant="secondary">QC</Button></Link>
          <Link href={`/projects/${projectId}/publishing`}><Button variant="secondary">Publishing</Button></Link>
        </div>
      </div>

      {/* Project details */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Card><div className="text-sm text-slate-400">Target Duration</div><div className="text-lg font-semibold text-slate-100">{project.target_duration ? `${Math.floor(project.target_duration / 60)}m ${project.target_duration % 60}s` : "—"}</div></Card>
        <Card><div className="text-sm text-slate-400">Aspect Ratio</div><div className="text-lg font-semibold text-slate-100">{project.aspect_ratio || "—"}</div></Card>
        <Card><div className="text-sm text-slate-400">Frame Rate</div><div className="text-lg font-semibold text-slate-100">{project.frame_rate || "—"}{project.frame_rate ? " fps" : ""}</div></Card>
        <Card><div className="text-sm text-slate-400">Resolution</div><div className="text-lg font-semibold text-slate-100">{project.resolution || "—"}</div></Card>
      </div>

      {/* Running tasks */}
      {runningTasks.length > 0 && (
        <div>
          <SectionHeader title="Running Tasks" subtitle={`${runningTasks.length} task(s) executing`} />
          <div className="grid gap-2">
            {runningTasks.map((t) => (
              <Card key={t.id} className="border-blue-800/50">
                <div className="flex items-center gap-3">
                  <span className="text-blue-400 animate-pulse text-lg">●</span>
                  <div className="flex-1">
                    <div className="font-medium text-slate-100">{STAGE_NAMES[t.stage] || t.stage_name}</div>
                    <div className="text-xs text-slate-400">Agent: {t.agent_id || "—"} · Retries: {t.retry_count}</div>
                  </div>
                </div>
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* Failed tasks */}
      {failedTasks.length > 0 && (
        <div>
          <SectionHeader title="Failed / Needs Review" subtitle="Requires attention" />
          <div className="grid gap-2">
            {failedTasks.map((t) => (
              <Card key={t.id} className="border-red-800/50">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="font-medium text-slate-100">{STAGE_NAMES[t.stage] || t.stage_name}</div>
                    {t.error && <div className="text-xs text-red-400 mt-1">{t.error}</div>}
                  </div>
                  <Badge status={t.status}>{t.status}</Badge>
                </div>
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* Media inventory */}
      <div>
        <SectionHeader title="Media Inventory" subtitle={`${assets.length} asset(s)`} action={<Link href={`/projects/${projectId}/assets`}><Button variant="secondary">Manage</Button></Link>} />
        {assets.length === 0 ? (
          <Card><p className="text-slate-400 text-sm">No media scanned. Run media intake from the Assets page.</p></Card>
        ) : (
          <div className="grid gap-2">
            {Object.entries(byFolder).map(([folder, items]) => (
              <Card key={folder}>
                <div className="text-sm font-medium text-slate-200 mb-2">{folder} ({items.length})</div>
                <div className="space-y-1">
                  {items.map((a) => (
                    <div key={a.id} className="flex items-center justify-between text-sm">
                      <span className="text-slate-300 truncate">{a.file_path.split("/").pop()}</span>
                      <div className="flex items-center gap-2">
                        <Badge status={a.rights_state}>{a.rights_state}</Badge>
                        <span className="text-xs text-slate-500">{a.size ? `${(a.size / 1024 / 1024).toFixed(1)} MB` : "—"}</span>
                      </div>
                    </div>
                  ))}
                </div>
              </Card>
            ))}
          </div>
        )}
      </div>

      {/* Agent outputs summary */}
      <div>
        <SectionHeader title="Workflow Progress" subtitle={`${tasks.length} task(s) · $${totalCost.toFixed(4)} total cost`} />
        <Card>
          <div className="space-y-2">
            {tasks.map((t) => (
              <div key={t.id} className="flex items-center justify-between text-sm">
                <div className="flex items-center gap-2">
                  <span className="w-6 h-6 rounded-full bg-slate-700 flex items-center justify-center text-xs font-bold text-slate-300">{t.stage}</span>
                  <span className="text-slate-300">{STAGE_NAMES[t.stage] || t.stage_name}</span>
                </div>
                <div className="flex items-center gap-3">
                  {(t.retry_count > 0 || t.cost_usd > 0) && (
                    <span className="text-xs text-slate-500">retries: {t.retry_count} · ${t.cost_usd.toFixed(4)}</span>
                  )}
                  <Badge status={t.status}>{t.status}</Badge>
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  );
}
