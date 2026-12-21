"use client";

/** Owner controls: the decision form, the operating mode selector and the licence form. */

import { useState } from "react";
import { api, type Asset, type Decision, type Licence, type Mode, type PendingApproval } from "../lib/api";
import { STAGE_LABELS, fileName } from "../lib/workflow";
import { DecisionFacts, PreviewGallery } from "./previews";

const MODE_HELP: Record<Mode, string> = {
  AUTO: "Agents work by themselves. Plan, color and audio approve themselves when there is nothing to report. Rights, final render, package and publishing always wait for you.",
  HYBRID: "Agents work by themselves and you decide at every approval.",
  MANUAL: "Nothing runs until you press Start on each step.",
  CUSTOM: "Every agent follows its own mode from the Agents page.",
};

export function ModeSelect({
  id,
  value,
  onChange,
  allowCustom = false,
  inheritLabel,
  disabled,
  showHelp = false,
}: {
  id: string;
  value: Mode | null;
  onChange: (mode: Mode | null) => void;
  allowCustom?: boolean;
  inheritLabel?: string;
  disabled?: boolean;
  showHelp?: boolean;
}) {
  return (
    <>
      <select id={id} aria-label="Operating mode" value={value || ""} disabled={disabled} onChange={(e) => onChange((e.target.value || null) as Mode | null)}>
        {inheritLabel && <option value="">{inheritLabel}</option>}
        <option value="AUTO">Auto</option>
        <option value="HYBRID">Hybrid</option>
        <option value="MANUAL">Manual</option>
        {allowCustom && <option value="CUSTOM">Custom</option>}
      </select>
      {showHelp && value && <p className="hint">{MODE_HELP[value]}</p>}
    </>
  );
}

const DECIDED: Record<Decision, string> = {
  APPROVE: "Approved",
  REQUEST_CHANGES: "Changes requested",
  REJECT: "Rejected",
};

export function DecisionCard({
  item,
  showProject = true,
  onDecided,
}: {
  item: PendingApproval;
  showProject?: boolean;
  onDecided: (message: string) => void;
}) {
  const [comments, setComments] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fieldId = `comments-${item.task_id}`;

  async function decide(decision: Decision) {
    if (decision === "REQUEST_CHANGES" && !comments.trim()) {
      setError("Write what should change first.");
      return;
    }
    if (decision === "REJECT" && !confirm("Reject this result? The project stops here until you retry or restart it.")) return;
    setSaving(true);
    setError(null);
    try {
      await api.recordApproval({
        project_id: item.project_id,
        approval_type: item.approval_type,
        artifact_ref: item.artifact_ref,
        artifact_version: item.artifact_version,
        decision,
        comments: comments.trim() || undefined,
      });
      onDecided(`${DECIDED[decision]}: ${STAGE_LABELS[item.stage]} for ${item.project_name}`);
    } catch (e: any) {
      setError(e.message);
      setSaving(false);
    }
  }

  return (
    <section className="card" style={{ borderColor: "#92400e" }} data-testid={`decision-${item.approval_type}`}>
      <div className="row">
        <h3 style={{ fontWeight: 600 }}>{STAGE_LABELS[item.stage]}</h3>
        {showProject && <span className="muted">{item.project_name}</span>}
        <span className="muted" style={{ marginLeft: "auto" }}>
          waiting since {new Date(item.waiting_since).toLocaleString()}
        </span>
      </div>
      <p style={{ margin: "0.5rem 0", fontSize: "0.9rem" }}>{item.summary || "The agent gave no summary. Open the full result below."}</p>
      {item.warnings.length > 0 && (
        <ul className="warnings">
          {item.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      <PreviewGallery previews={item.previews} />
      <DecisionFacts type={item.approval_type} details={item.details} />
      <details style={{ margin: "0.75rem 0" }}>
        <summary className="muted" style={{ cursor: "pointer" }}>
          Full result (version {item.artifact_version})
        </summary>
        <pre className="result">{JSON.stringify(item.details, null, 2)}</pre>
      </details>
      <label htmlFor={fieldId}>Comment (required for changes)</label>
      <textarea id={fieldId} rows={2} value={comments} onChange={(e) => setComments(e.target.value)} />
      {error && <p role="alert" className="error-text">{error}</p>}
      <div className="row" style={{ marginTop: "0.75rem" }}>
        <button className="btn btn-success" disabled={saving} onClick={() => decide("APPROVE")}>
          Approve
        </button>
        <button className="btn" disabled={saving} onClick={() => decide("REQUEST_CHANGES")}>
          Request changes
        </button>
        <button className="btn btn-danger" disabled={saving} onClick={() => decide("REJECT")}>
          Reject
        </button>
      </div>
    </section>
  );
}

export function LicenceForm({
  projectId,
  assets,
  licences,
  onSaved,
  onCancel,
}: {
  projectId: string;
  assets: Asset[];
  licences: Licence[];
  onSaved: () => void;
  onCancel: () => void;
}) {
  const first = assets[0];
  const [licence, setLicence] = useState(first.license_type || "");
  const [evidence, setEvidence] = useState(first.evidence_pointer || "");
  const [attribution, setAttribution] = useState(first.attribution || "");
  const [expires, setExpires] = useState(first.expires_at?.slice(0, 10) || "");
  const [commercial, setCommercial] = useState(first.commercial_use);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const chosen = licences.find((l) => l.id === licence);
  const key = `licence-${first.id}`;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      for (const asset of assets) {
        await api.updateAssetRights(projectId, asset.id, {
          license_type: licence,
          evidence_pointer: evidence.trim(),
          attribution: attribution.trim() || undefined,
          expires_at: expires || undefined,
          commercial_use: commercial,
        });
      }
      onSaved();
    } catch (err: any) {
      setError(err.message);
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className="card" style={{ display: "grid", gap: "0.75rem" }}>
      <strong style={{ fontSize: "0.9rem" }}>
        Licence for {assets.length === 1 ? fileName(first.file_path) : `${assets.length} files in ${first.folder}`}
      </strong>
      <div className="form-grid">
        <div>
          <label htmlFor={`${key}-type`}>Licence *</label>
          <select id={`${key}-type`} required value={licence} onChange={(e) => setLicence(e.target.value)}>
            <option value="">Choose…</option>
            {licences.map((l) => (
              <option key={l.id} value={l.id}>
                {l.id === "owner-owned" ? "I made this (owner-owned)" : l.id}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={`${key}-evidence`}>Proof: file or link *</label>
          <input
            id={`${key}-evidence`}
            required
            value={evidence}
            onChange={(e) => setEvidence(e.target.value)}
            placeholder="12_License_Evidence/licence.pdf"
          />
        </div>
        <div>
          <label htmlFor={`${key}-attribution`}>Credit text{chosen?.needs_attribution ? " (this licence needs it)" : ""}</label>
          <input id={`${key}-attribution`} value={attribution} onChange={(e) => setAttribution(e.target.value)} />
        </div>
        <div>
          <label htmlFor={`${key}-expires`}>Expires on</label>
          <input id={`${key}-expires`} type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
        </div>
      </div>
      <label className="check">
        <input type="checkbox" checked={commercial} onChange={(e) => setCommercial(e.target.checked)} /> Used in a commercial project
      </label>
      {chosen?.non_commercial && commercial && (
        <p className="error-text">This licence forbids commercial use, so the rights check will block the file.</p>
      )}
      {error && <p role="alert" className="error-text">{error}</p>}
      <div className="row">
        <button type="submit" className="btn btn-primary" disabled={saving}>
          {saving ? "Saving…" : "Save licence"}
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
