"""Real A08 Copyright & Content Rights agent.

Phase 3 implementation. Reads the asset registry (from Media Intake) and
produces a rights report. The hard rule (from the system prompt):

  "Never declare an asset CLEARED unless you have a stored license-evidence
   file and the license type is recognizable. Unknown licenses stay PENDING."

The agent does NOT provide legal opinions — it is a rights-evidence and
risk-review system. CLEARED requires:
  - A non-empty evidence_pointer (a file in 12_License_Evidence/).
  - A recognized license type (from a small built-in allow-list).

The agent does NOT call the LLM in Phase 3; it applies deterministic rules
to the asset registry. Phase 4+ can add an LLM that interprets license
text fetched from the web (still requiring the evidence pointer).

Rights states: CLEARED, CLEARED_WITH_ATTRIBUTION, PENDING, BLOCKED.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List

from app.agents.base import BaseAgent
from app.agents.schemas import A08Output

# Recognized license types (allow-list). An asset is CLEARED only if its
# license type is in this set AND it has a non-empty evidence pointer.
RECOGNIZED_LICENSES = {
    "CC0-1.0",
    "CC-BY-4.0",
    "CC-BY-SA-4.0",
    "CC-BY-ND-4.0",
    "CC-BY-NC-4.0",
    "CC-BY-NC-SA-4.0",
    "CC-BY-NC-ND-4.0",
    "MIT",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "public-domain",
    "YouTube-Audio-Library",
    "Epidemic-Sound-License",
    "Artlist-License",
    "Pexels-License",
    "Unsplash-License",
    "Pixabay-License",
    "owner-owned",  # owner-created content (license = the owner's rights)
}

# Licenses that require attribution.
ATTRIBUTION_LICENSES = {
    "CC-BY-4.0",
    "CC-BY-SA-4.0",
    "CC-BY-ND-4.0",
    "CC-BY-NC-4.0",
    "CC-BY-NC-SA-4.0",
    "CC-BY-NC-ND-4.0",
    "Pexels-License",
    "Unsplash-License",
    "Pixabay-License",
}

# Licenses that BLOCK commercial use.
NON_COMMERCIAL_LICENSES = {
    "CC-BY-NC-4.0",
    "CC-BY-NC-SA-4.0",
    "CC-BY-NC-ND-4.0",
}


def _resolve_rights_state(
    *,
    license_type: str | None,
    evidence_pointer: str | None,
    evidence_exists: bool,
    commercial_use: bool = True,
) -> tuple[str, bool, str | None]:
    """Apply the deterministic rights rules.

    Returns (rights_state, attribution_required, risk_note).
    """
    if not license_type or not evidence_pointer:
        return "PENDING", False, "license type or evidence pointer missing"
    if not evidence_exists:
        return "PENDING", False, f"evidence file not found: {evidence_pointer}"
    if license_type not in RECOGNIZED_LICENSES:
        return "PENDING", False, f"unrecognized license type: {license_type!r}"
    if license_type in NON_COMMERCIAL_LICENSES and commercial_use:
        return "BLOCKED", True, f"non-commercial license {license_type!r} cannot be used in commercial project"
    if license_type in ATTRIBUTION_LICENSES:
        return "CLEARED_WITH_ATTRIBUTION", True, None
    return "CLEARED", False, None


class A08Real(BaseAgent):
    AGENT_ID = "A08"
    OUTPUT_MODEL = A08Output

    def produce_output(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the A08 rights report from the asset registry.

        `input_data["assets"]` is a list of dicts, each with:
          - asset_ref: a path or sha256
          - license_type (optional): e.g. "CC-BY-4.0"
          - evidence_pointer (optional): a path in 12_License_Evidence/
          - commercial_use (optional, default True)
        """
        assets: List[Dict[str, Any]] = input_data.get("assets", [])
        project_root = input_data.get("project_root", "")
        report: List[Dict[str, Any]] = []
        attributions: List[str] = []
        has_pending = False
        has_blocked = False

        for a in assets:
            asset_ref = a.get("asset_ref", "")
            license_type = a.get("license_type")
            evidence_pointer = a.get("evidence_pointer")
            commercial_use = a.get("commercial_use", True)

            # Check if the evidence file actually exists on disk.
            evidence_exists = False
            if evidence_pointer:
                full_path = (
                    os.path.join(project_root, evidence_pointer)
                    if project_root and not os.path.isabs(evidence_pointer)
                    else evidence_pointer
                )
                evidence_exists = os.path.isfile(full_path)

            state, attribution_required, risk_note = _resolve_rights_state(
                license_type=license_type,
                evidence_pointer=evidence_pointer,
                evidence_exists=evidence_exists,
                commercial_use=commercial_use,
            )
            if state == "PENDING":
                has_pending = True
            if state == "BLOCKED":
                has_blocked = True
            if attribution_required and license_type:
                attributions.append(f"{asset_ref}: {license_type} (attribution required)")

            # Gap G: AI-content disclosure — assets in 06_AI_Assets are AI-generated.
            ai_generated = "06_AI_Assets" in asset_ref or a.get("ai_generated", False)

            # Task 05: License expiry tracking.
            # If the asset has an expires_at date, check if it's expired.
            expires_at = a.get("expires_at")
            license_expired = False
            if expires_at:
                try:
                    from datetime import datetime, timezone
                    expiry_date = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                    if expiry_date.tzinfo is None:
                        expiry_date = expiry_date.replace(tzinfo=timezone.utc)
                    if expiry_date < datetime.now(timezone.utc):
                        license_expired = True
                        # An expired license → BLOCKED (cannot be used).
                        if state in ("CLEARED", "CLEARED_WITH_ATTRIBUTION"):
                            state = "BLOCKED"
                            risk_note = f"license expired on {expires_at}"
                            has_blocked = True
                except (ValueError, TypeError, AttributeError):
                    # An unreadable expiry date cannot prove the licence is valid.
                    if state in ("CLEARED", "CLEARED_WITH_ATTRIBUTION"):
                        state = "PENDING"
                        risk_note = f"licence expiry date {expires_at!r} is not a valid date (use YYYY-MM-DD)"
                        has_pending = True

            report.append(
                {
                    "asset_ref": asset_ref,
                    "rights_state": state,
                    "license_type": license_type,
                    "evidence_pointer": evidence_pointer,
                    "attribution_required": attribution_required,
                    "risk_note": risk_note,
                    "ai_generated": ai_generated,
                    # Task 05: license expiry tracking
                    "expires_at": expires_at,
                    "license_expired": license_expired,
                }
            )

        if has_blocked:
            risk_status = "BLOCKED — one or more assets cannot be used"
        elif has_pending:
            risk_status = "PENDING — one or more assets need evidence"
        else:
            risk_status = "LOW — all assets cleared"

        summary = f"Rights review complete: {len(report)} asset(s) — " + risk_status.split("—")[0].strip()

        return {
            "agent_id": "A08",
            "schema_version": "0.1.0",
            "summary": summary,
            "warnings": [
                "BLOCKED asset — replace or supply evidence" if has_blocked else "",
                "PENDING asset — supply evidence before render" if has_pending else "",
            ],
            "rights_report": report,
            "attribution_list": attributions,
            "copyright_risk_status": risk_status,
        }
