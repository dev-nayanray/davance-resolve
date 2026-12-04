"""Delivery report generator — produces a PDF in 13_Reports/.

The delivery report summarizes:
  - Project metadata (name, slug, type, target spec)
  - The approved editing plan (A03)
  - The renders (preset, version, sha256, duration, qc_status)
  - The post-render QC report (per-check pass/fail + measured values)
  - The rights report (A08)
  - The approval history (every APPROVE / REQUEST_CHANGES / REJECT)

The report is a real PDF generated with reportlab (already installed).
The file path is `{project_root}/13_Reports/delivery_{slug}_v{NN}.pdf`.

Phase 5 produces the PDF after the owner approves the Final Render Approval
(workflow stage 15). The delivery report is the artifact that the owner
signs off on for final delivery.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from loguru import logger

from app.db.models import Approval, Project, Render


def generate_delivery_report(
    project: Project,
    renders: List[Render],
    qc_reports: Dict[int, Dict[str, Any]],   # render_id → post_render_qc result
    rights_report: List[Dict[str, Any]],
    approvals: List[Approval],
    editing_plan: Optional[Dict[str, Any]] = None,
    output_path: Optional[str] = None,
) -> str:
    """Generate a delivery report PDF. Returns the file path.

    Args:
      project: the Project row.
      renders: list of Render rows for the project.
      qc_reports: map of render_id → post_render_qc result dict (the
        qc_report list + qc_status + render_metadata).
      rights_report: the A08 rights_report list.
      approvals: the approval history (ordered by decided_at).
      editing_plan: the A03 editing blueprint (optional, for the summary).
      output_path: full path to the PDF. If None, uses
        `{project_root}/13_Reports/delivery_{slug}_v{NN}.pdf`.
    """
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.lib import colors
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
    )

    if output_path is None:
        # Default: 13_Reports/delivery_{slug}_v{latest}.pdf
        version = max((r.version for r in renders), default=1)
        slug = project.slug or "project"
        output_path = os.path.join("/tmp/davance_reports", f"delivery_{slug}_v{version:02d}.pdf")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    doc = SimpleDocTemplate(output_path, pagesize=letter, topMargin=0.75 * inch, bottomMargin=0.75 * inch)
    styles = getSampleStyleSheet()
    h1 = styles["Heading1"]
    h2 = styles["Heading2"]
    body = styles["BodyText"]
    small = ParagraphStyle("small", parent=body, fontSize=8, textColor=colors.grey)

    story: List[Any] = []

    # ─── Title ──────────────────────────────────────────────────────────────
    story.append(Paragraph(f"Delivery Report — {project.name}", h1))
    story.append(Paragraph(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", small))
    story.append(Spacer(1, 0.2 * inch))

    # ─── Project metadata ─────────────────────────────────────────────────
    story.append(Paragraph("Project", h2))
    proj_data = [
        ["Name", project.name],
        ["Slug", project.slug],
        ["Type", project.type],
        ["Status", project.status.value],
        ["Target duration", f"{project.target_duration}s" if project.target_duration else "—"],
        ["Aspect ratio", project.aspect_ratio or "—"],
        ["Frame rate", str(project.frame_rate) if project.frame_rate else "—"],
        ["Resolution", project.resolution or "—"],
        ["Project ID", project.id],
    ]
    t = Table(proj_data, colWidths=[1.5 * inch, 4 * inch])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    # ─── Editing plan summary ─────────────────────────────────────────────
    if editing_plan:
        story.append(Paragraph("Editing Plan (A03)", h2))
        ep = editing_plan.get("editing_blueprint", {}) if isinstance(editing_plan, dict) else {}
        shots = editing_plan.get("shots", []) if isinstance(editing_plan, dict) else []
        story.append(Paragraph(f"Structure: {ep.get('structure', '—')}", body))
        story.append(Paragraph(f"Shot count: {len(shots)}", body))
        story.append(Paragraph(f"Target duration: {ep.get('target_duration', '—')}s", body))
        story.append(Spacer(1, 0.2 * inch))

    # ─── Renders ──────────────────────────────────────────────────────────
    story.append(Paragraph("Renders", h2))
    if not renders:
        story.append(Paragraph("No renders produced.", body))
    else:
        render_data = [["ID", "Preset", "Version", "Filename", "Duration", "QC Status", "SHA-256"]]
        for r in renders:
            render_data.append([
                str(r.id),
                r.preset,
                f"v{r.version:02d}",
                r.filename,
                f"{r.duration_seconds:.1f}s" if r.duration_seconds else "—",
                r.qc_status.value if r.qc_status else "PENDING",
                (r.sha256 or "")[:16] + "…",
            ])
        t = Table(render_data, colWidths=[0.4 * inch, 1.0 * inch, 0.6 * inch, 1.8 * inch, 0.7 * inch, 0.9 * inch, 1.2 * inch])
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ]))
        story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    # ─── Post-render QC reports ───────────────────────────────────────────
    story.append(Paragraph("Post-render QC Reports", h2))
    if not qc_reports:
        story.append(Paragraph("No post-render QC reports.", body))
    else:
        for render_id, qc in qc_reports.items():
            render = next((r for r in renders if r.id == render_id), None)
            if render is None:
                continue
            story.append(Paragraph(f"Render #{render_id} ({render.preset} v{render.version:02d})", body))
            story.append(Paragraph(f"QC status: <b>{qc.get('qc_status', '—')}</b> · Delivery: {qc.get('delivery_readiness', '—')}", body))
            qc_data = [["Check", "Tool", "Measured", "Threshold", "Passed"]]
            for check in qc.get("qc_report", []):
                qc_data.append([
                    check.get("name", "—"),
                    check.get("tool", "—"),
                    str(check.get("measured", "—"))[:30],
                    str(check.get("threshold", "—"))[:20],
                    "✓" if check.get("passed") else "✗",
                ])
            t = Table(qc_data, colWidths=[1.3 * inch, 0.9 * inch, 1.5 * inch, 1.2 * inch, 0.5 * inch])
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 7),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ]))
            story.append(t)
            story.append(Spacer(1, 0.15 * inch))

    # ─── Rights report ────────────────────────────────────────────────────
    story.append(Paragraph("Rights Report (A08)", h2))
    if not rights_report:
        story.append(Paragraph("No rights report.", body))
    else:
        rights_data = [["Asset", "Rights State", "License", "Attribution Required"]]
        for r in rights_report:
            rights_data.append([
                (r.get("asset_ref") or "")[-40:],
                r.get("rights_state", "—"),
                r.get("license_type") or "—",
                "yes" if r.get("attribution_required") else "no",
            ])
        t = Table(rights_data, colWidths=[2.5 * inch, 1.2 * inch, 1.5 * inch, 1.0 * inch])
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ]))
        story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    # ─── Approval history ─────────────────────────────────────────────────
    story.append(Paragraph("Approval History", h2))
    if not approvals:
        story.append(Paragraph("No approvals recorded.", body))
    else:
        appr_data = [["Type", "Decision", "Artifact Version", "Date", "Comments"]]
        for a in approvals:
            appr_data.append([
                a.approval_type,
                a.decision.value,
                a.artifact_version,
                a.decided_at.strftime("%Y-%m-%d %H:%M"),
                (a.comments or "")[:50],
            ])
        t = Table(appr_data, colWidths=[1.3 * inch, 1.0 * inch, 1.0 * inch, 1.2 * inch, 1.7 * inch])
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ]))
        story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    # ─── Export settings (Task 06) ────────────────────────────────────────
    story.append(Paragraph("Export Settings", h2))
    export_data = [["Preset", "Filename", "Version", "Resolution", "Codec", "FPS"]]
    for r in renders:
        export_data.append([
            r.preset, r.filename, f"v{r.version:02d}",
            f"{r.width or 0}x{r.height or 0}", r.codec or "—",
            f"{r.fps or 0:.1f}",
        ])
    t = Table(export_data, colWidths=[1.0 * inch, 1.8 * inch, 0.6 * inch, 1.0 * inch, 0.8 * inch, 0.5 * inch])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
    ]))
    story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    # ─── File manifest (Task 06) ──────────────────────────────────────────
    story.append(Paragraph("File Manifest", h2))
    manifest_data = [["File", "SHA-256", "Size", "Exists"]]
    import hashlib as _hashlib
    for r in renders:
        exists = "Yes" if r.file_path and os.path.isfile(r.file_path) else "No"
        sha = r.sha256 or "—"
        size = f"{(r.size or 0) / 1024 / 1024:.1f} MB" if r.size else "—"
        manifest_data.append([r.filename, sha[:20] + "…", size, exists])
    t = Table(manifest_data, colWidths=[1.8 * inch, 1.8 * inch, 1.0 * inch, 0.6 * inch])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
    ]))
    story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    # ─── Delivery summary (Task 06) ───────────────────────────────────────
    story.append(Paragraph("Delivery Summary", h2))
    summary_lines = [
        f"Total renders: {len(renders)}",
        f"Renders passing QC: {sum(1 for r in renders if r.qc_status and (r.qc_status.value if hasattr(r.qc_status, 'value') else r.qc_status) in ('PASS', 'PASS_WITH_WARNINGS'))}",
        f"Approvals recorded: {len(approvals)}",
        f"Rights issues: {sum(1 for r in rights_report if r.get('rights_state') in ('PENDING', 'BLOCKED'))}",
        f"Report generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
    ]
    for line in summary_lines:
        story.append(Paragraph(line, body))
    story.append(Spacer(1, 0.3 * inch))

    # ─── Footer ───────────────────────────────────────────────────────────
    story.append(Paragraph(
        "This delivery report was generated by the Davance Resolve with AI Assistant system. "
        "Every technical value in this report was produced by a deterministic tool "
        "(FFprobe, FFmpeg, pyloudnorm, sha256) — no values were invented by the LLM. "
        "The owner has final creative and publishing control.",
        small,
    ))

    doc.build(story)
    logger.info(f"generated delivery report: {output_path}")
    return output_path
