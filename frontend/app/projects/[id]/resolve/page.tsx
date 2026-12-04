"use client";

import { useEffect, useState } from "react";
import { api } from "../../../../lib/api";
import { Badge, Card, Spinner, ErrorState, StatCard, SectionHeader } from "../../../../components/ui";

export default function ResolveIntegrationPage() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [controllerStatus, setControllerStatus] = useState<any>(null);

  useEffect(() => {
    // Poll the controller heartbeat endpoint (uses service token).
    // The dashboard can poll this via a backend proxy if needed.
    // For now, we check the backend's health endpoint.
    api.me()
      .then(() => {
        setControllerStatus({
          connected: false, // Can't directly poll controller from browser (no inbound port).
          version: null,
          apiVerified: false,
        });
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <Spinner label="Loading Resolve status…" />;
  if (error) return <ErrorState message={error} />;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-100">Resolve Integration</h1>
        <p className="text-sm text-slate-400 mt-1">DaVinci Resolve Studio 20 controller status</p>
      </div>

      {/* Connection status */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Controller Connected" value={controllerStatus?.connected ? "Yes" : "No"} accent={controllerStatus?.connected ? "green" : "red"} />
        <StatCard label="Resolve Version" value={controllerStatus?.version || "Unknown"} accent="blue" />
        <StatCard label="API Verified" value={controllerStatus?.apiVerified ? "Yes" : "No"} accent={controllerStatus?.apiVerified ? "green" : "amber"} />
        <StatCard label="Pending Commands" value="0" accent="blue" />
      </div>

      {/* Integration guide */}
      <div>
        <SectionHeader title="Setup Instructions" subtitle="Follow these steps on the editing workstation" />
        <Card>
          <ol className="space-y-3 text-sm text-slate-300">
            <li><strong className="text-slate-100">1. Install Python + deps</strong>
              <pre className="mt-1 p-2 bg-slate-900 rounded text-xs text-slate-400 overflow-x-auto">cd resolve_controller && pip install -r requirements.txt</pre>
            </li>
            <li><strong className="text-slate-100">2. Set env vars</strong>
              <pre className="mt-1 p-2 bg-slate-900 rounded text-xs text-slate-400 overflow-x-auto">export RESOLVE_SCRIPT_API=... export PYTHONPATH=...</pre>
            </li>
            <li><strong className="text-slate-100">3. Run the probe</strong>
              <pre className="mt-1 p-2 bg-slate-900 rounded text-xs text-slate-400 overflow-x-auto">python -m probe.verify_api --test-clip /path/to/clip.mp4</pre>
            </li>
            <li><strong className="text-slate-100">4. Start the controller</strong>
              <pre className="mt-1 p-2 bg-slate-900 rounded text-xs text-slate-400 overflow-x-auto">python -m controller.main</pre>
            </li>
          </ol>
        </Card>
      </div>

      {/* Capability matrix */}
      <div>
        <SectionHeader title="Capability Matrix" subtitle="API / file-based / manual-assisted" />
        <Card>
          <div className="space-y-2 text-sm">
            {[
              { op: "Project management", cat: "API" },
              { op: "Media import + bins", cat: "API" },
              { op: "Timeline (OTIO import)", cat: "File-based" },
              { op: "Markers", cat: "API" },
              { op: "LUT / CDL application", cat: "API" },
              { op: "Template validation", cat: "API" },
              { op: "Title insertion", cat: "API" },
              { op: "Audio cleanup", cat: "File-based" },
              { op: "Proxy generation", cat: "File-based" },
              { op: "Transitions / J-L cuts", cat: "Manual-assisted" },
              { op: "Color windows / tracking", cat: "Manual-assisted" },
              { op: "Audio mixing (Fairlight)", cat: "Manual-assisted" },
              { op: "Render queue", cat: "API" },
            ].map((item) => (
              <div key={item.op} className="flex items-center justify-between">
                <span className="text-slate-300">{item.op}</span>
                <Badge status={item.cat === "API" ? "SUCCEEDED" : item.cat === "File-based" ? "QUEUED" : "WAITING_APPROVAL"}>
                  {item.cat}
                </Badge>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* Safety rules */}
      <div>
        <SectionHeader title="Safety Rules" />
        <Card>
          <ul className="space-y-2 text-sm text-slate-300">
            <li>✓ No delete command in the allow-list (17 commands)</li>
            <li>✓ One Resolve command at a time</li>
            <li>✓ .drp backup before critical operations</li>
            <li>✓ Project identity verification before modifications</li>
            <li>✓ Controller polls the backend (no inbound port)</li>
            <li>✓ Disconnection recovery with automatic reconnection</li>
          </ul>
        </Card>
      </div>
    </div>
  );
}
