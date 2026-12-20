"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";
import { Badge, Card, Spinner, ErrorState, SectionHeader, Button } from "../../components/ui";

export default function SettingsPage() {
  const [me, setMe] = useState<any>(null);
  const [agents, setAgents] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.me(), api.listAgentConfigs()])
      .then(([user, ags]) => { setMe(user); setAgents(ags as any[]); })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <Spinner label="Loading settings…" />;
  if (error) return <ErrorState message={error} />;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-slate-100">Settings</h1>

      {/* User profile */}
      <div>
        <SectionHeader title="Profile" />
        <Card>
          <div className="grid grid-cols-2 gap-4 text-sm">
            <div><span className="text-slate-400">Email</span><div className="text-slate-100">{me?.email || "—"}</div></div>
            <div><span className="text-slate-400">Role</span><div><Badge status="APPROVED">{me?.role || "—"}</Badge></div></div>
          </div>
        </Card>
      </div>

      {/* Agent configs */}
      <div>
        <SectionHeader title="Agent Configurations" subtitle="The 11 workers that run today. The Agents page shows all 18 agents." />
        <div className="grid gap-3">
          {agents.map((a) => (
            <Card key={a.id}>
              <div className="flex items-center justify-between">
                <div>
                  <div className="font-medium text-slate-100">{a.agent_id}</div>
                  <div className="text-xs text-slate-400 mt-0.5">
                    version {a.version} · model: {a.model_id} · max_tokens: {a.max_tokens} · temp: {a.temperature}
                  </div>
                </div>
                <Badge status={a.is_active ? "APPROVED" : "CANCELLED"}>
                  {a.is_active ? "Active" : "Inactive"}
                </Badge>
              </div>
            </Card>
          ))}
        </div>
      </div>

      {/* System info */}
      <div>
        <SectionHeader title="System" />
        <Card>
          <div className="space-y-2 text-sm">
            <div className="flex justify-between"><span className="text-slate-400">Workflow Stages</span><span className="text-slate-100">24</span></div>
            <div className="flex justify-between"><span className="text-slate-400">Approval Gates</span><span className="text-slate-100">7</span></div>
            <div className="flex justify-between"><span className="text-slate-400">Agent Registry</span><span className="text-slate-100">18 agents, 11 workers</span></div>
            <div className="flex justify-between"><span className="text-slate-400">Resolve Commands</span><span className="text-slate-100">20 (no delete)</span></div>
            <div className="flex justify-between"><span className="text-slate-400">Render Presets</span><span className="text-slate-100">3 + custom</span></div>
            <div className="flex justify-between"><span className="text-slate-400">Post-render QC Checks</span><span className="text-slate-100">13</span></div>
          </div>
        </Card>
      </div>
    </div>
  );
}
