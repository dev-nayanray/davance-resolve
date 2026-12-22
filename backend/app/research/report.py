"""Research reports: run one, export it, and give the agents what the owner approved.

A report copies its sources in when it runs, so it never changes afterwards; running again makes a new
version. Only a report the owner APPROVED reaches the agents, and from it only what is safe to use:
facts with support, and interpretations, legends and disputed claims clearly labelled as such.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.ai.budget import ai_purpose
from app.ai.client import LLMConfigurationError, get_llm, track_usage
from app.config import get_settings
from app.db.models import Project, ResearchReport, ResearchSource
from app.research import claims as claim_rules
from app.research import copyright

RULES_LABEL = "built-in rules (no AI provider chosen)"
FOCUS = {"history": "History", "location": "Location", "nature": "Nature and wildlife", "science": "Science", "general": "General"}
SECTION_TITLES = [
    ("facts", "Facts"),
    ("interpretations", "Interpretations (what scholars or the source conclude)"),
    ("legends", "Legends and tradition (not facts)"),
    ("disputed", "Disputed (sources disagree)"),
    ("uncertain", "Uncertain (no usable source yet)"),
]

SYSTEM_PROMPT = """You are the research specialist of a documentary studio.
Use ONLY the sources given in the facts. Do not use anything you know from elsewhere.
Write findings ("claims") that help answer the brief. For every claim:
- quote the exact words of each source that supports it (copy them character for character; a quote that
  is not in the source will be rejected);
- give its kind: FACT (stated as fact by the source), INTERPRETATION (what scholars or the source conclude
  or believe), LEGEND (tradition, myth, folklore; never present these as facts) or DISPUTED (sources disagree,
  or the source says it is contested);
- give its topic: history, location, nature, science or general;
- add a short note on any uncertainty.
List the questions of the brief that the sources do not answer under open_questions."""


class ResearchError(RuntimeError):
    pass


def source_dict(source: ResearchSource, *, with_text: bool) -> Dict[str, Any]:
    data = {
        "id": source.id,
        "name": source.name,
        "reference": source.reference,
        "publisher": source.publisher,
        "kind": source.kind,
        "origin": source.origin,
        "researched_on": source.researched_on.date().isoformat() if source.researched_on else None,
        "verification_status": source.verification_status,
        "license_type": source.license_type,
        "usage_restrictions": source.usage_restrictions,
        "attribution": source.attribution,
        "notes": source.notes,
        "text_chars": len(source.text or ""),
        "text_sha256": hashlib.sha256((source.text or "").encode("utf-8")).hexdigest() if source.text else None,
    }
    if with_text:
        data["text"] = source.text or ""
    return data


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _summary(claims: List[Dict[str, Any]], parts: Dict[str, List[str]], sources: int, rejected: int) -> str:
    by_id = {c["id"]: c for c in claims}
    supported = sum(by_id[i]["check"] == "SUPPORTED" for i in parts["facts"])
    return (
        f"{_count(len(claims), 'finding', 'findings')} from {_count(sources, 'source', 'sources')}: "
        f"{_count(len(parts['facts']), 'fact', 'facts')} ({supported} supported by two or more independent publishers), "
        f"{_count(len(parts['interpretations']), 'interpretation', 'interpretations')}, "
        f"{_count(len(parts['legends']), 'legend', 'legends')}, "
        f"{len(parts['disputed'])} disputed, {len(parts['uncertain'])} uncertain; "
        f"{rejected} rejected by the quote check."
    )


def build_result(brief: Dict[str, Any], sources: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Make the report's content. Returns the result, who made it, and what the AI cost."""
    warnings: List[str] = []
    llm = get_llm()  # LLMConfigurationError stops the report with its reason
    summary_from_ai = ""
    open_questions: List[str] = []
    cost = 0.0
    if llm.name == "mock":
        raw = claim_rules.rule_claims(brief, sources)
        made_by = RULES_LABEL
    else:
        with track_usage() as usage:
            result = llm.structured(
                SYSTEM_PROMPT,
                "Research brief: " + str({k: brief.get(k) for k in ("topic", "questions", "focus", "notes")}),
                claim_rules.ResearchClaimsOutput,
                facts={"brief": brief, "sources": claim_rules.ai_source_view(sources)},
                max_tokens=4096,
            )
        cost = usage.cost_usd
        if result.ok and result.output is not None:
            raw = claim_rules.as_raw(result.output)
            made_by = f"{result.provider} / {result.model}"
            summary_from_ai = result.output.summary
            open_questions = list(result.output.open_questions)
        else:
            warnings.append(f"The AI could not be used ({(result.error or 'no answer')[:200]}); built-in rules made this report.")
            raw = claim_rules.rule_claims(brief, sources)
            made_by = RULES_LABEL
    found, rejected = claim_rules.check_claims(raw, sources)
    parts = claim_rules.sections(found)
    answers = claim_rules.answer_questions(brief.get("questions") or [], found)
    open_questions += [a["question"] for a in answers if a["open"] and a["question"] not in open_questions]
    if not found:
        warnings.append("No finding survived the checks. Add sources whose text speaks to the brief, or widen the brief.")
    return {
        "made_by": made_by,
        "cost_usd": cost,
        "result": {
            "summary": _summary(found, parts, len(sources), len(rejected)),
            "ai_summary": summary_from_ai,
            "claims": found,
            "rejected": rejected,
            "sections": parts,
            "answers": answers,
            "open_questions": open_questions,
            "copyright": copyright.check(sources),
            "sources": [{k: v for k, v in s.items() if k != "text"} for s in sources],
            "warnings": warnings,
        },
    }


def run_report(db: Session, report: ResearchReport) -> None:
    """Fill in a QUEUED or RUNNING report (the caller has claimed it)."""
    rows = db.query(ResearchSource).filter(ResearchSource.project_id == report.project_id).order_by(ResearchSource.id).all()
    chosen = set(report.brief.get("source_ids") or [])
    sources = [source_dict(row, with_text=True) for row in rows if not chosen or row.id in chosen]
    if not sources:
        raise ResearchError("add at least one source before running a report")
    with ai_purpose("research", report.project_id):
        made = build_result(report.brief, sources)
    report.result = made["result"]
    report.made_by = made["made_by"]
    report.cost_usd = made["cost_usd"]


# ─── queue ────────────────────────────────────────────────────────────────


def claim_next(db: Session, worker_id: str) -> Optional[ResearchReport]:
    """Take the oldest waiting report (or one whose worker went quiet) for this worker."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=get_settings().RESEARCH_RUN_TIMEOUT_SECONDS)
    waiting = or_(ResearchReport.status == "QUEUED", (ResearchReport.status == "RUNNING") & (ResearchReport.started_at < stale))
    candidate = db.query(ResearchReport.id).filter(waiting).order_by(ResearchReport.id).first()
    if candidate is None:
        return None
    token = f"{worker_id[:40]}:{uuid.uuid4().hex[:16]}"
    taken = (
        db.query(ResearchReport)
        .filter(ResearchReport.id == candidate.id, waiting)
        .update({"status": "RUNNING", "claim_token": token, "started_at": datetime.now(timezone.utc), "error": None},
                synchronize_session=False)
    )
    db.commit()
    if not taken:
        return None
    return db.get(ResearchReport, candidate.id)


def run_next(db: Session, worker_id: str) -> Optional[int]:
    """Run one waiting report, if there is one. Returns its id."""
    report = claim_next(db, worker_id)
    if report is None:
        return None
    token = report.claim_token
    try:
        run_report(db, report)
        status, error = "DONE", None
    except (ResearchError, LLMConfigurationError) as exc:
        db.rollback()
        status, error = "FAILED", str(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception(f"research report {report.id} failed")
        db.rollback()
        status, error = "FAILED", f"the report could not be made: {exc!r}"[:1000]
    report = db.get(ResearchReport, report.id)
    if report is None or report.claim_token != token:
        db.rollback()
        return None  # another worker took it over; its result stands
    report.status, report.error, report.finished_at = status, error, datetime.now(timezone.utc)
    if status == "FAILED":
        report.result = None
    db.commit()
    logger.info(f"research report {report.id} (project {report.project_id[:8]}, v{report.version}): {status}")
    return report.id


# ─── export and use ───────────────────────────────────────────────────────


def _cite(claim: Dict[str, Any], names: Dict[int, str]) -> str:
    return "; ".join(f"[{e['source_id']}] {names.get(e['source_id'], '?')}" for e in claim["evidence"])


def markdown(report: ResearchReport, project_name: str) -> str:
    """The report as a Markdown document."""
    result = report.result or {}
    brief = report.brief or {}
    names = {s["id"]: s["name"] for s in result.get("sources", [])}
    by_id = {c["id"]: c for c in result.get("claims", [])}
    lines = [
        f"# Research report: {brief.get('topic') or project_name}",
        "",
        f"Project: {project_name} · version {report.version} · made {report.finished_at.date().isoformat() if report.finished_at else '-'} "
        f"by {report.made_by or '-'} · status: {report.decision or 'waiting for the owner'}",
        "",
        result.get("summary", ""),
        "",
    ]
    if brief.get("questions"):
        lines += ["## Questions", ""]
        for answer in result.get("answers", []):
            where = ", ".join(answer["claims"]) if answer["claims"] else "not answered by these sources"
            lines.append(f"- {answer['question']} ({where})")
        lines.append("")
    for key, title in SECTION_TITLES:
        ids = (result.get("sections") or {}).get(key) or []
        if not ids:
            continue
        lines += [f"## {title}", ""]
        for claim_id in ids:
            claim = by_id[claim_id]
            check = {"SUPPORTED": "two or more independent sources", "SINGLE_SOURCE": "one source", "UNCERTAIN": "no usable source"}[claim["check"]]
            reviewed = f", checked by a person: {claim['review'].lower()}" if claim.get("review") else ""
            lines.append(f"- **{claim['id']}** {claim['text']} ({FOCUS.get(claim['topic'], claim['topic'])}; {check}{reviewed}). Sources: {_cite(claim, names)}")
            if claim.get("note"):
                lines.append(f"  - Note: {claim['note']}")
        lines.append("")
    if result.get("open_questions"):
        lines += ["## Open questions", ""] + [f"- {q}" for q in result["open_questions"]] + [""]
    rights = result.get("copyright") or {}
    lines += ["## Sources and copyright", "", rights.get("note", ""), ""]
    usage = {row["source_id"]: row for row in rights.get("sources", [])}
    for source in result.get("sources", []):
        row = usage.get(source["id"], {})
        lines.append(
            f"- [{source['id']}] **{source['name']}**, {source.get('publisher') or 'publisher not recorded'}; "
            f"{source['reference']}; researched {source.get('researched_on') or '-'}; source checked: "
            f"{source['verification_status'].lower()}; licence: {source.get('license_type') or 'not recorded'}. {row.get('rule', '')}"
        )
        if source.get("notes"):
            lines.append(f"  - Notes: {source['notes']}")
    if rights.get("credits"):
        lines += ["", "### Credits to show if you copy from these sources", ""] + [f"- {c}" for c in rights["credits"]]
    if result.get("rejected"):
        lines += ["", "## Rejected by the quote check", ""]
        lines += [f"- {c['text']} ({c['reason']})" for c in result["rejected"]]
    if result.get("warnings"):
        lines += ["", "## Warnings", ""] + [f"- {w}" for w in result["warnings"]]
    return "\n".join(lines).rstrip() + "\n"


def save_to_project(report: ResearchReport, project: Project) -> Optional[str]:
    """Write the approved report into the project's brief folder; never over an existing file."""
    if not project.root_path:
        return None
    folder = os.path.join(project.root_path, "01_Project_Brief", "research")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"research_report_v{report.version:02d}.md")
    if os.path.exists(path):
        return path
    with open(path, "x", encoding="utf-8") as handle:
        handle.write(markdown(report, project.name))
    return path


def approved_for_agents(db: Session, project_id: str) -> Optional[Dict[str, Any]]:
    """What the agents may use: the newest report the owner approved, without claims marked wrong."""
    report = (
        db.query(ResearchReport)
        .filter(ResearchReport.project_id == project_id, ResearchReport.decision == "APPROVED", ResearchReport.status == "DONE")
        .order_by(ResearchReport.version.desc())
        .first()
    )
    if report is None or not report.result:
        return None
    result = report.result
    names = {s["id"]: s["name"] for s in result.get("sources", [])}
    by_id = {c["id"]: c for c in result.get("claims", [])}

    def items(key: str) -> List[Dict[str, Any]]:
        return [
            {"id": by_id[i]["id"], "text": by_id[i]["text"], "topic": by_id[i]["topic"], "check": by_id[i]["check"],
             "sources": [names.get(e["source_id"]) for e in by_id[i]["evidence"]]}
            for i in (result.get("sections") or {}).get(key, [])
        ]

    return {
        "report_id": report.id,
        "version": report.version,
        "topic": (report.brief or {}).get("topic"),
        "rule": "Use facts as facts. Say 'scholars believe' for interpretations, 'according to legend' for legends, "
                "and 'it is disputed whether' for disputed claims. Do not copy text from reference-only sources.",
        "facts": items("facts"),
        "interpretations": items("interpretations"),
        "legends": items("legends"),
        "disputed": items("disputed"),
        "credits": (result.get("copyright") or {}).get("credits", []),
        "reference_only": (result.get("copyright") or {}).get("reference_only", []),
    }
