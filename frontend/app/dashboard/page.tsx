"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, type Project } from "../../lib/api";
import { Badge, Card, Spinner, EmptyState, ErrorState, StatCard, SectionHeader, Button } from "../../components/ui";

export default function DashboardPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listProjects()
      .then(setProjects)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <Spinner label="Loading dashboard…" />;
  if (error) return <ErrorState message={error} />;

  const active = projects.filter((p) => !["COMPLETED", "FAILED", "NEEDS_REVIEW"].includes(p.status));
  const failed = projects.filter((p) => p.status === "FAILED" || p.status === "NEEDS_REVIEW");
  const waitingApproval = projects.filter((p) => p.status === "READY_FOR_APPROVAL");

  // Count total tasks across all projects.
  const totalTasks = projects.reduce((sum, p) => sum + (p.tasks?.length || 0), 0);
  const runningTasks = projects.reduce((sum, p) => sum + (p.tasks?.filter((t) => t.status === "RUNNING").length || 0), 0);

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-100">Dashboard</h1>
          <p className="text-sm text-slate-400 mt-1">AI-assisted video production overview</p>
        </div>
        <Link href="/projects/new">
          <Button variant="primary">+ New Project</Button>
        </Link>
      </div>

      {/* Stats grid */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Active Projects" value={active.length} icon="🎬" accent="blue" />
        <StatCard label="Running Tasks" value={runningTasks} icon="⚡" accent="amber" />
        <StatCard label="Pending Approvals" value={waitingApproval.length} icon="✋" accent="purple" />
        <StatCard label="Failed / Needs Review" value={failed.length} icon="⚠️" accent="red" />
      </div>

      {/* Active Projects */}
      <div>
        <SectionHeader title="Active Projects" subtitle={`${active.length} project(s) in progress`} />
        {active.length === 0 ? (
          <EmptyState icon="🎬" title="No active projects" description="Create a new project to start the production workflow." action={<Link href="/projects/new"><Button variant="primary">+ New Project</Button></Link>} />
        ) : (
          <div className="grid gap-3">
            {active.map((p) => (
              <Link key={p.id} href={`/projects/${p.id}`} className="block">
                <Card className="hover:border-blue-700/50 transition-colors">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="font-medium text-slate-100">{p.name}</div>
                      <div className="text-xs text-slate-400 mt-0.5">{p.type} · {p.slug}</div>
                    </div>
                    <div className="flex items-center gap-3">
                      {p.tasks && p.tasks.filter((t) => t.status === "RUNNING").length > 0 && (
                        <span className="text-xs text-blue-400 animate-pulse">● running</span>
                      )}
                      <Badge status={p.status}>{p.status}</Badge>
                    </div>
                  </div>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </div>

      {/* Pending Approvals */}
      {waitingApproval.length > 0 && (
        <div>
          <SectionHeader title="Pending Approvals" subtitle="Awaiting owner decision" action={<Link href="/approvals"><Button variant="secondary">View All</Button></Link>} />
          <div className="grid gap-3">
            {waitingApproval.slice(0, 3).map((p) => (
              <Link key={p.id} href={`/approvals`}>
                <Card className="hover:border-purple-700/50 transition-colors">
                  <div className="flex items-center justify-between">
                    <div className="font-medium text-slate-100">{p.name}</div>
                    <Badge status="READY_FOR_APPROVAL">Ready for Approval</Badge>
                  </div>
                </Card>
              </Link>
            ))}
          </div>
        </div>
      )}

      {/* Failed Projects */}
      {failed.length > 0 && (
        <div>
          <SectionHeader title="Failed / Needs Review" subtitle="Requires owner intervention" />
          <div className="grid gap-3">
            {failed.map((p) => (
              <Link key={p.id} href={`/projects/${p.id}`}>
                <Card className="hover:border-red-700/50 transition-colors">
                  <div className="flex items-center justify-between">
                    <div className="font-medium text-slate-100">{p.name}</div>
                    <Badge status={p.status}>{p.status}</Badge>
                  </div>
                </Card>
              </Link>
            ))}
          </div>
        </div>
      )}

      {/* Recent Activity */}
      <div>
        <SectionHeader title="Recent Activity" />
        <Card>
          {projects.length === 0 ? (
            <EmptyState icon="📋" title="No activity yet" description="Projects will appear here once created." />
          ) : (
            <div className="space-y-2">
              {projects.slice(0, 5).map((p) => (
                <div key={p.id} className="flex items-center justify-between text-sm">
                  <Link href={`/projects/${p.id}`} className="text-slate-300 hover:text-blue-400">
                    {p.name}
                  </Link>
                  <div className="flex items-center gap-2">
                    <Badge status={p.status}>{p.status}</Badge>
                    <span className="text-xs text-slate-500">{new Date(p.created_at).toLocaleDateString()}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
