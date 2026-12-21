"use client";

/** What a decision is about: media to look at and the key facts, per approval type. */

import type { Preview } from "../lib/api";

export function PreviewGallery({ previews }: { previews: Preview[] }) {
  if (previews.length === 0) return null;
  const paired = previews.some((p) => p.group);
  const groups = paired ? Object.values(groupBy(previews)) : previews.map((p) => [p]);
  return (
    <div className={paired ? "preview-pairs" : "preview-grid"}>
      {groups.map((items) => (
        <div key={items[0].url} className={paired ? "preview-pair" : undefined}>
          {items.map((p) => (
            <figure key={p.url} className="preview">
              {p.kind === "image" && (
                // eslint-disable-next-line @next/next/no-img-element -- signed, short-lived links; nothing to optimise
                <img src={`/api${p.url}`} alt={p.label} loading="lazy" />
              )}
              {p.kind === "video" && <video src={`/api${p.url}`} controls preload="metadata" aria-label={p.label} />}
              {p.kind === "audio" && <audio src={`/api${p.url}`} controls preload="none" aria-label={p.label} />}
              <figcaption>
                <strong>{p.label}</strong>
                {p.caption && <span> · {p.caption}</span>}
              </figcaption>
            </figure>
          ))}
        </div>
      ))}
    </div>
  );
}

function groupBy(previews: Preview[]) {
  return previews.reduce<Record<string, Preview[]>>((acc, p) => {
    (acc[p.group || p.url] ||= []).push(p);
    return acc;
  }, {});
}

type Row = (string | number | null | undefined)[];

function Table({ head, rows }: { head: string[]; rows: Row[] }) {
  if (rows.length === 0) return null;
  return (
    <div className="table-wrap">
      <table className="facts">
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) => (
                <td key={j}>{c ?? "—"}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const num = (v: unknown, digits = 1) => (typeof v === "number" ? v.toFixed(digits) : null);
const base = (path: unknown) => (typeof path === "string" ? path.split(/[\\/]/).pop() : null);
const tick = (ok: unknown) => (ok ? "pass" : "FAIL");

/** The facts that matter for each decision, taken from the agent's result. */
export function DecisionFacts({ type, details }: { type: string; details: Record<string, any> }) {
  switch (type) {
    case "editing_plan":
      return (
        <Table
          head={["Shot", "Role", "In", "Out", "Length"]}
          rows={(details.shots || []).map((s: any) => [
            s.shot_id,
            s.role,
            num(s.in_point_seconds),
            num(s.out_point_seconds),
            num((s.out_point_seconds ?? 0) - (s.in_point_seconds ?? 0)),
          ])}
        />
      );
    case "color_grade":
      return (
        <>
          <Table
            head={["Shot", "Picture profile", "How sure", "From"]}
            rows={(details.color_correction_plan?.per_shot || [])
              .filter((p: any) => p.camera_profile)
              .map((p: any, i: number) => [
                i + 1,
                p.camera_profile.profile + (p.camera_profile.camera ? ` (${p.camera_profile.camera})` : ""),
                p.camera_profile.confidence,
                (p.camera_profile.evidence || []).join("; "),
              ])}
          />
          <Table
            head={["LUT", "Type", "Purpose"]}
            rows={(details.lut_suggestions || []).map((l: any) => [l.name, l.type, l.purpose])}
          />
        </>
      );
    case "audio_mix": {
      const qc = details.audio_qc || {};
      return (
        <Table
          head={["Audio check", "Value"]}
          rows={[
            ["Result", qc.status],
            ["Loudness after mix (LUFS)", num(qc.lufs)],
            ["Target (LUFS)", Array.isArray(qc.target_range) ? qc.target_range.join(" to ") : null],
            ["Clips cleaned", (details.audio_editing_plan?.processed_audio_files || []).length],
            ["Music placed", (details.music_placement || []).length],
          ]}
        />
      );
    }
    case "final_rights_review":
      return (
        <Table
          head={["File", "Licence", "State", "Note"]}
          rows={(details.rights_report || []).map((r: any) => [base(r.asset_ref), r.license_type, r.rights_state, r.risk_note])}
        />
      );
    case "final_render":
      return (
        <Table
          head={["Check", "Measured", "Expected", ""]}
          rows={(details.qc_report || []).map((c: any) => [c.name.replaceAll("_", " "), fmt(c.measured), fmt(c.threshold), tick(c.passed)])}
        />
      );
    case "package":
    case "publish":
      return (
        <Table
          head={["Platform", "Title", "Video", "Thumbnail"]}
          rows={(details.platform_packages || []).map((p: any) => [p.platform, p.title, base(p.video_file_ref), base(p.thumbnail_ref)])}
        />
      );
    default:
      return null;
  }
}

function fmt(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
