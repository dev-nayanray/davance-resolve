"use client";

import { useEffect, useState } from "react";
import { api, type ControllerReport, type ResolveStatus } from "../../../../lib/api";
import { ErrorState, Spinner, StatCard } from "../../../../components/ui";

/** What the workstation probe checks; the controller runs nothing until all of these pass. */
const CHECKS: [string, string][] = [
  ["resolve_version", "Resolve 20 or later"],
  ["resolve_studio", "Studio edition"],
  ["project_settings", "Sets frame rate and size"],
  ["media_import", "Imports media"],
  ["otio_timeline_import", "Imports the edit (OTIO)"],
  ["marker", "Adds markers"],
  ["drp_backup", "Writes .drp backups"],
  ["render_queue", "Renders a job"],
  ["render_cancel", "Stops a render"],
];

/** Features that may not work on every Resolve; one that did not pass becomes a step done by hand. */
const FEATURES: [string, string, string][] = [
  ["cdl", "Colour plan (CDL)", "set the colour wheels by hand"],
  ["lut", "Conversion LUT", "pick the LUT on node 1 by hand"],
  ["fusion_title", "Title card (Text+)", "add the title by hand"],
  ["audio_placement", "Cleaned audio under the picture", "place the WAV files by hand"],
];

/** Always by hand, with markers and notes from the plans. */
const BY_HAND = ["Lower thirds and end cards", "Transitions, J/L cuts", "Colour windows and tracking", "Final audio mix (Fairlight)"];

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "never");

function Result({ value }: { value: string | undefined }) {
  const v = value ?? "NOT RUN";
  const colour = v === "PASS" ? "#86efac" : v === "FAIL" ? "#fca5a5" : "#94a3b8";
  return <span style={{ color: colour, fontWeight: 600 }}>{v.replace("_", " ")}</span>;
}

function Banner({ report }: { report: ControllerReport | undefined }) {
  if (!report)
    return (
      <p className="hold" role="status">
        No controller has reported yet. Until the probe passes on the editing computer, renders run in test mode or wait.
      </p>
    );
  const standIn = report.stand_in ? (
    <p className="error-text">
      The controller is connected to the test stand-in, not DaVinci Resolve. Nothing here says anything about a real Resolve.
    </p>
  ) : null;
  if (report.stand_in && report.verified && report.connected) return <div role="status">{standIn}</div>;
  if (!report.verified)
    return (
      <div className="hold" role="status">
        {standIn}
        The controller is switched off: the probe has not passed on this Resolve.
        <ul style={{ marginTop: "0.3rem" }}>
          {report.problems.map((p) => (
            <li key={p}>• {p}</li>
          ))}
        </ul>
      </div>
    );
  if (!report.connected)
    return (
      <div className="hold" role="status">
        {standIn}
        The probe passed, but the controller cannot use Resolve right now, so commands wait.
        <ul style={{ marginTop: "0.3rem" }}>
          {report.problems.map((p) => (
            <li key={p}>• {p}</li>
          ))}
        </ul>
      </div>
    );
  return (
    <p role="status" style={{ color: "#86efac", fontSize: "0.85rem" }}>
      Probe passed on {report.edition} {report.verified_version} ({when(report.probe_generated_at)}). The controller runs only on
      this exact version; after a Resolve update, run the probe again.
    </p>
  );
}

export default function ResolveIntegrationPage() {
  const [status, setStatus] = useState<ResolveStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.resolveStatus().then(setStatus).catch((e) => setError(e.message));
  }, []);

  if (!status) return error ? <ErrorState message={error} /> : <Spinner label="Loading Resolve status…" />;
  const report = status.controllers[0];

  return (
    // minmax(0, 1fr): long command lines scroll inside their box instead of widening the page on a phone
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.25rem" }}>
      <header>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>DaVinci Resolve</h1>
        <p className="muted">
          The controller runs on the editing computer and collects commands from this server; nothing can connect to it. It reports
          every 30 seconds what its probe found.
        </p>
      </header>
      <Banner report={report} />
      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Controller last heard" value={when(report?.last_seen_at ?? null)} />
        <StatCard label="Last command finished" value={when(status.last_finished_at)} />
        <StatCard label="Waiting to be collected" value={status.commands.PENDING ?? 0} />
        <StatCard label="Failed" value={status.commands.FAILED ?? 0} accent={status.commands.FAILED ? "red" : "blue"} />
      </div>
      {status.last_error && <p className="error-text">Last failure: {status.last_error}</p>}

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>What the probe found</h2>
        {report ? (
          <p className="muted" style={{ fontSize: "0.8rem", marginBottom: "0.5rem" }}>
            Running: {report.running_version ?? "not connected"} · Probe passed on: {report.verified_version ?? "—"} · Shared
            folders (PATH_MAP): {report.path_map ? "set" : "not set"}
          </p>
        ) : null}
        <table className="facts">
          <thead>
            <tr>
              <th>Needed before anything runs</th>
              <th style={{ whiteSpace: "nowrap" }}>Result</th>
            </tr>
          </thead>
          <tbody>
            {CHECKS.map(([key, label]) => (
              <tr key={key}>
                <td>{label}</td>
                <td style={{ whiteSpace: "nowrap" }}>
                  <Result value={report?.checks[key]} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <table className="facts" style={{ marginTop: "0.75rem" }}>
          <thead>
            <tr>
              <th>Done automatically before each render</th>
              <th style={{ whiteSpace: "nowrap" }}>Result</th>
              <th>If it did not pass</th>
            </tr>
          </thead>
          <tbody>
            {FEATURES.map(([key, label, manual]) => (
              <tr key={key}>
                <td>{label}</td>
                <td style={{ whiteSpace: "nowrap" }}>
                  <Result value={report?.features[key] ?? "NOT_TESTED"} />
                </td>
                <td className="muted">{report?.features[key] === "PASS" ? "—" : manual}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted" style={{ fontSize: "0.8rem", marginTop: "0.5rem" }}>
          Always by hand: {BY_HAND.join(", ")}. When a render needs a step by hand it stops before rendering and lists the steps;
          do them in Resolve, then press Try again on the Render step.
        </p>
      </section>

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Setting up the editing computer</h2>
        <ol style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "0.75rem", fontSize: "0.85rem" }}>
          <li>
            1. Install the controller
            <pre className="result">cd resolve_controller && pip install -r requirements.txt</pre>
          </li>
          <li>
            2. In Resolve: Preferences → System → General → External scripting using: Local. Point Python at Resolve&apos;s
            scripting files (see resolve_controller/README.md).
          </li>
          <li>
            3. If this server sees the project folders under another path, say how they map
            <pre className="result">PATH_MAP=/app/projects =&gt; /Volumes/Studio/projects</pre>
          </li>
          <li>
            4. Check what this Resolve can do (a clip of at least 5 seconds; it is only read)
            <pre className="result">python -m probe.verify_api --test-clip /path/to/clip.mov</pre>
          </li>
          <li>
            5. Start the controller
            <pre className="result">python -m controller.main</pre>
          </li>
        </ol>
      </section>

      <section className="card">
        <h2 style={{ fontWeight: 600, marginBottom: "0.5rem" }}>Safety rules in the controller</h2>
        <ul style={{ display: "grid", gap: "0.35rem", fontSize: "0.85rem" }}>
          <li>It runs only 24 listed commands; none of them deletes or publishes anything.</li>
          <li>It runs one Resolve command at a time, only on the Resolve version the probe passed on.</li>
          <li>It saves a .drp backup before risky changes, and stops if the backup fails.</li>
          <li>It checks the right Resolve project and timeline are open before changing them.</li>
          <li>It never overwrites a render; the server checks the file&apos;s size, frame rate and length against the plan.</li>
        </ul>
      </section>
    </div>
  );
}
