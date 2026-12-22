"""Copyright check for research sources: what may be done with a source's own words, pictures and footage.

Facts are not protected by copyright, so a finding may always be told in your own words with its source
named. This check is about copying: quoting the text, or showing a source's pictures or footage.
It uses the same licence names as the rights check on project files.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.agents.a08_real import ATTRIBUTION_LICENSES, NON_COMMERCIAL_LICENSES, RECOGNIZED_LICENSES

ALL_RIGHTS_RESERVED = "all-rights-reserved"
RESEARCH_LICENSES = sorted(RECOGNIZED_LICENSES | {ALL_RIGHTS_RESERVED}, key=str.lower)

FREE = {"CC0-1.0", "public-domain", "owner-owned"}
SOFTWARE = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause"}

# usage code -> (may copy, plain-language rule)
USAGE = {
    "free": (True, "May be copied and shown freely."),
    "credit": (True, "May be copied and shown with the credit below."),
    "credit_share_alike": (True, "May be copied with the credit below; a changed version must carry the same licence."),
    "credit_no_changes": (True, "May be shown unchanged with the credit below; no edited versions."),
    "non_commercial": (False, "Non-commercial use only: do not copy it into a video that earns money."),
    "check_terms": (False, "Covered by a subscription or product licence: check its terms before copying."),
    "reference_only": (False, "All rights reserved: use it as a reference only; do not copy its text, pictures or footage."),
    "unknown": (False, "No licence recorded: use it as a reference only until you record one."),
}


def usage_for(license_type: Optional[str]) -> str:
    licence = (license_type or "").strip()
    if not licence:
        return "unknown"
    if licence == ALL_RIGHTS_RESERVED:
        return "reference_only"
    if licence not in RECOGNIZED_LICENSES:
        return "unknown"
    if licence in NON_COMMERCIAL_LICENSES:
        return "non_commercial"
    if licence in FREE:
        return "free"
    if licence == "CC-BY-SA-4.0":
        return "credit_share_alike"
    if licence == "CC-BY-ND-4.0":
        return "credit_no_changes"
    if licence in ATTRIBUTION_LICENSES or licence in SOFTWARE:
        return "credit"
    return "check_terms"


def credit_line(source: Dict[str, Any]) -> str:
    """The credit to show: the source's own attribution if it has one, else name, publisher, licence and link."""
    if (source.get("attribution") or "").strip():
        return source["attribution"].strip()
    parts = [source.get("name") or "Untitled"]
    if source.get("publisher"):
        parts.append(source["publisher"])
    if source.get("license_type"):
        parts.append(source["license_type"])
    line = ", ".join(parts)
    reference = source.get("reference") or ""
    return f"{line} ({reference})" if reference.startswith("http") else line


def check(sources: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The copyright table of a report, and the credits a video must show if it copies from these sources."""
    rows = []
    credits = []
    for source in sources:
        code = usage_for(source.get("license_type"))
        may_copy, rule = USAGE[code]
        needs_credit = code in {"credit", "credit_share_alike", "credit_no_changes"}
        restrictions = (source.get("usage_restrictions") or "").strip()
        rows.append({
            "source_id": source["id"],
            "name": source.get("name"),
            "license_type": source.get("license_type"),
            "usage": code,
            "may_copy": may_copy,
            "rule": rule + (f" Also: {restrictions}" if restrictions else ""),
            "needs_credit": needs_credit,
        })
        if needs_credit:
            credits.append(credit_line(source))
    return {
        "note": "Facts may always be told in your own words with the source named. "
                "This table is about copying a source's words, pictures or footage.",
        "sources": rows,
        "credits": credits,
        "reference_only": [row["name"] for row in rows if not row["may_copy"]],
    }
