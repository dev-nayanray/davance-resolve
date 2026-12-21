"use client";

import { useEffect, useState } from "react";
import { api, type ResolveStatus } from "../../../../lib/api";
import { ErrorState, Spinner, StatCard } from "../../../../components/ui";

/** How each Resolve operation is meant to run. None of it has been tested against a real Resolve yet. */
const PLANNED = [
  ["Project management", "Resolve API"],
  ["Media import and bins", "Resolve API"],
  ["Timeline (OTIO import)", "File"],
  ["Markers", "Resolve API"],
  ["LUT / CDL", "Resolve API"],
  ["Template check", "Resolve API"],
  ["Titles", "Resolve API"],
  ["Audio cleanup", "File"],
  ["Proxies", "File"],
  ["Transitions, J/L cuts", "By hand, with help"],
  ["Color windows, tracking", "By hand, with help"],
  ["Audio mix (Fairlight)", "By hand, with help"],
  ["Render queue", "Resolve API"],
];

export default function ResolveIntegrationPage() {
  const [status, setStatus] = useState<ResolveStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.resolveStatus().then(setStatus).catch((e) => setError(e.message));
  }, []);

  if (!status) return error ? <ErrorState message={error} /> : <Spinner label="Loading Resolve status…" />;
  const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "never");

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>DaVinci Resolve</h1>
        <p className="muted">
          The controller runs on the editing computer and collects commands from this server. The server cannot contact it, so the
          only sign it is running is when it last collected a command.
        </p>
      </header>
      <p className="hold">
        Not tested yet: the controller has never run against a real DaVinci Resolve. Nothing below has been checked on the editing
        computer.
      </p>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Last command collected" value={when(status.last_claimed_at)} />
        <StatCard label="Last command finished" value={when(status.last_finished_at)} />
        <StatCard label="Waiting to be collected" value={status.commands.PENDING ?? 0} />
        <StatCard label="Failed" value={status.commands.FAILED ?? 0} accent={status.commands.FAILED ? "red" : "blue"} />
      </div>
      {status.last_error && <p className="error-text">Last failure: {status.last_error}</p>}

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Setting up the editing computer</h2>
        <ol style={{ display: "grid", gap: "0.75rem", fontSize: "0.85rem" }}>
          <li>
            1. Install the controller
            <pre className="result">cd resolve_controller && pip install -r requirements.txt</pre>
          </li>
          <li>
            2. Point it at Resolve&apos;s scripting files (see resolve_controller/README.md)
            <pre className="result">export RESOLVE_SCRIPT_API=…  export PYTHONPATH=…</pre>
          </li>
          <li>
            3. Check what this Resolve version can do
            <pre className="result">python -m probe.verify_api --test-clip /path/to/clip.mp4</pre>
          </li>
          <li>
            4. Start the controller
            <pre className="result">python -m controller.main</pre>
          </li>
        </ol>
      </section>

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>How each operation is meant to run (not tested)</h2>
        <table className="facts">
          <tbody>
            {PLANNED.map(([op, how]) => (
              <tr key={op}>
                <td>{op}</td>
                <td className="muted">{how}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Safety rules in the controller code</h2>
        <ul style={{ display: "grid", gap: "0.35rem", fontSize: "0.85rem" }}>
          <li>It runs only 21 listed commands, and none of them deletes anything.</li>
          <li>It runs one Resolve command at a time.</li>
          <li>It saves a .drp backup before risky changes.</li>
          <li>It checks it has the right Resolve project open before changing it.</li>
          <li>It collects commands from this server; nothing can connect to it.</li>
        </ul>
        <p className="muted" style={{ marginTop: "0.5rem" }}>These are covered by unit tests with a simulated Resolve, not by a real one.</p>
      </section>
    </div>
  );
}
