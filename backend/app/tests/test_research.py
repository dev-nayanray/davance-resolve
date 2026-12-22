"""Phase 5: research sources, findings and their checks, copyright, reports, the library, and agents using research."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.db.models import ResearchReport, ResearchSource, User, UserRole
from app.media import engine as media_engine
from app.research import claims as claim_rules
from app.research import report as reports
from app.research.copyright import check as copyright_check, usage_for
from app.workflow import machine

CITY = (
    "Sendai is located in Miyagi Prefecture in the Tohoku region of Japan.\n"
    "Sendai was founded in 1600 by the daimyo Date Masamune.\n"
    "According to legend, the founder of Sendai lost his right eye to smallpox as a child.\n"
    "Some historians argue that the founding date of Sendai is disputed because building began earlier.\n"
    "Scholars believe the tree-lined avenues of Sendai were planned to give shade and timber."
)
NATURE = (
    "The castle town of Sendai was founded in 1600 by Date Masamune.\n"
    "Japanese serows and Asian black bears live in the forests west of Sendai.\n"
    "The Hirose River flows through the centre of the city."
)
BRIEF = {"topic": "Sendai history and nature", "questions": ["When was Sendai founded?", "What wildlife lives near Sendai?"], "focus": []}


def _source(sid, text, publisher, **extra):
    return {"id": sid, "name": f"Source {sid}", "publisher": publisher, "reference": f"https://example.org/{sid}",
            "text": text, "verification_status": "UNCHECKED", "license_type": None, **extra}


# ─── copyright ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("licence,usage,may_copy", [
    (None, "unknown", False),
    ("something-made-up", "unknown", False),
    ("all-rights-reserved", "reference_only", False),
    ("CC0-1.0", "free", True),
    ("public-domain", "free", True),
    ("CC-BY-4.0", "credit", True),
    ("CC-BY-SA-4.0", "credit_share_alike", True),
    ("CC-BY-ND-4.0", "credit_no_changes", True),
    ("CC-BY-NC-4.0", "non_commercial", False),
    ("CC-BY-NC-SA-4.0", "non_commercial", False),
    ("Epidemic-Sound-License", "check_terms", False),
])
def test_each_licence_gets_its_copyright_rule(licence, usage, may_copy):
    assert usage_for(licence) == usage
    row = copyright_check([_source(1, "", "P", license_type=licence)])["sources"][0]
    assert row["usage"] == usage and row["may_copy"] is may_copy


def test_copyright_lists_credits_and_reference_only_sources():
    table = copyright_check([
        _source(1, "", "Wikipedia contributors", license_type="CC-BY-SA-4.0", attribution='"Sendai", Wikipedia contributors, CC BY-SA 4.0'),
        _source(2, "", "City Archive", license_type="CC-BY-4.0"),
        _source(3, "", "Newspaper", license_type="all-rights-reserved", usage_restrictions="Quote at most two sentences."),
    ])
    assert table["credits"] == ['"Sendai", Wikipedia contributors, CC BY-SA 4.0', "Source 2, City Archive, CC-BY-4.0 (https://example.org/2)"]
    assert table["reference_only"] == ["Source 3"]
    assert table["sources"][2]["rule"].endswith("Also: Quote at most two sentences.")


# ─── findings and their checks ────────────────────────────────────────────


def test_built_in_rules_separate_fact_interpretation_legend_and_disputed():
    sources = [_source(1, CITY, "City Archive"), _source(2, NATURE, "Nature Society")]
    found, rejected = claim_rules.check_claims(claim_rules.rule_claims(BRIEF, sources), sources)
    assert rejected == []
    by_text = {c["text"]: c for c in found}
    founding = by_text["Sendai was founded in 1600 by the daimyo Date Masamune."]
    assert founding["kind"] == "FACT" and founding["check"] == "SUPPORTED" and founding["independent_sources"] == 2
    assert {e["source_id"] for e in founding["evidence"]} == {1, 2}
    assert by_text["Sendai is located in Miyagi Prefecture in the Tohoku region of Japan."]["check"] == "SINGLE_SOURCE"
    kinds = {c["text"].split()[0] + " " + c["text"].split()[1]: c["kind"] for c in found}
    assert kinds["According to"] == "LEGEND"
    assert kinds["Some historians"] == "DISPUTED"
    assert kinds["Scholars believe"] == "INTERPRETATION"
    parts = claim_rules.sections(found)
    assert len(parts["legends"]) == len(parts["disputed"]) == len(parts["interpretations"]) == 1
    answers = claim_rules.answer_questions(BRIEF["questions"], found)
    assert all(not a["open"] for a in answers)


def test_two_articles_from_one_publisher_are_not_independent():
    sources = [_source(1, CITY, "Wikipedia contributors"), _source(2, NATURE, "Wikipedia contributors")]
    found, _ = claim_rules.check_claims(claim_rules.rule_claims(BRIEF, sources), sources)
    founding = next(c for c in found if "founded in 1600" in c["text"])
    assert founding["check"] == "SINGLE_SOURCE" and founding["independent_sources"] == 1


def test_a_made_up_quote_is_rejected_and_never_shown_as_a_finding():
    sources = [_source(1, CITY, "City Archive"), _source(2, NATURE, "Nature Society")]
    raw = [
        {"text": "Sendai was founded in 1601.", "kind": "FACT", "evidence": [{"source_id": 1, "quote": "Sendai was founded in 1601 by Date Masamune."}]},
        {"text": "Bears live near Sendai.", "kind": "FACT", "evidence": [{"source_id": 9, "quote": "Asian black bears live in the forests west of Sendai."}]},
        {"text": "Short.", "kind": "FACT", "evidence": [{"source_id": 2, "quote": "Sendai"}]},
        {"text": "Bears live in the forests west of Sendai.", "kind": "FACT", "evidence": [
            {"source_id": 2, "quote": "Japanese  serows and Asian black bears live in the forests west of Sendai."},
            {"source_id": 1, "quote": "bears are everywhere in Sendai, all year round"},
        ]},
    ]
    found, rejected = claim_rules.check_claims(raw, sources)
    assert [r["text"] for r in rejected] == ["Sendai was founded in 1601.", "Bears live near Sendai.", "Short."]
    assert "not in source 1" in rejected[0]["reason"]
    assert "not in this report" in rejected[1]["reason"]
    assert "too short" in rejected[2]["reason"]
    kept = found[0]
    assert kept["check"] == "SINGLE_SOURCE" and [e["source_id"] for e in kept["evidence"]] == [2]
    assert "Some quotes were dropped" in kept["note"]


def test_questionable_and_text_less_sources_count_only_when_a_person_says_so():
    book = _source(2, "", "University Press", kind="book")
    sources = [_source(1, CITY, "City Archive", verification_status="QUESTIONABLE"), book]
    raw = [{"text": "Sendai was founded in 1600.", "kind": "FACT", "evidence": [
        {"source_id": 1, "quote": "Sendai was founded in 1600 by the daimyo Date Masamune."},
        {"source_id": 2, "quote": "p. 14: the town was laid out in 1600"},
    ]}]
    found, _ = claim_rules.check_claims(raw, sources)
    assert found[0]["check"] == "UNCERTAIN" and found[0]["evidence"][1]["found"] is None
    assert claim_rules.sections(found)["uncertain"] == ["c1"]
    book["verification_status"] = "RELIABLE"
    found, _ = claim_rules.check_claims(raw, sources)
    assert found[0]["check"] == "SINGLE_SOURCE"
    found[0]["check"], found[0]["review"] = "UNCERTAIN", "VERIFIED"
    assert claim_rules.sections(found)["facts"] == ["c1"]  # a person's check is enough to state it
    found[0]["review"] = "WRONG"
    assert all("c1" not in ids for ids in claim_rules.sections(found).values())


def test_the_ai_cannot_claim_more_confidence_than_its_sources_allow():
    sources = [_source(1, CITY, "City Archive")]
    raw = [{"text": "Sendai is in Miyagi.", "kind": "FACT", "confidence": "high",
            "evidence": [{"source_id": 1, "quote": "Sendai is located in Miyagi Prefecture"}]},
           {"text": "Sendai is in Tohoku.", "kind": "FACT", "confidence": "low",
            "evidence": [{"source_id": 1, "quote": "in the Tohoku region of Japan"}]}]
    found, _ = claim_rules.check_claims(raw, sources)
    assert [c["confidence"] for c in found] == ["medium", "low"]


def test_focus_keeps_only_the_chosen_topics():
    sources = [_source(1, CITY, "City Archive"), _source(2, NATURE, "Nature Society")]
    found = claim_rules.rule_claims({**BRIEF, "focus": ["nature"]}, sources)
    assert found and all(claim_rules.topic_of(c["text"]) in {"nature", "general"} for c in found)
    assert not any("1600" in c["text"] for c in found)


# ─── reports through the API ──────────────────────────────────────────────


@pytest.fixture
def research_project(db, tmp_path, owner_token):
    project = machine.create_project(db, name="Sendai Nature Documentary", slug="sendai", project_type="documentary",
                                     owner_id=owner_token[1], target_duration=60, aspect_ratio="16:9", frame_rate=30.0, resolution="1920x1080")
    root = tmp_path / "sendai"
    media_engine.init_project_folders(str(root))
    project.root_path = str(root)
    db.commit()
    return project


def _h(token):
    return {"Authorization": f"Bearer {token[0]}"}


def _add(client, token, project_id, **fields):
    response = client.post(f"/projects/{project_id}/research/sources", json=fields, headers=_h(token))
    assert response.status_code == 201, response.text
    return response.json()


def _run_all(db):
    while reports.run_next(db, "test-worker") is not None:
        pass


def test_owner_runs_reviews_and_approves_a_report(client, db, research_project, owner_token, editor_token, viewer_token):
    pid = research_project.id
    assert client.post(f"/projects/{pid}/research/reports", json={"topic": "Sendai"}, headers=_h(owner_token)).status_code == 409
    city = _add(client, editor_token, pid, name="Sendai city history", reference="City archive, box 12", publisher="City Archive",
                kind="archive", license_type="all-rights-reserved", notes="Written by the city itself.", text=CITY, researched_on="2026-12-20")
    _add(client, owner_token, pid, name="Wildlife of Miyagi", reference="https://example.org/miyagi", publisher="Nature Society",
         license_type="CC-BY-4.0", text=NATURE)
    assert client.post(f"/projects/{pid}/research/sources", json={"name": "x", "reference": "y"}, headers=_h(viewer_token)).status_code == 403
    bad = client.post(f"/projects/{pid}/research/sources", json={"name": "x", "reference": "y", "license_type": "free-ish"}, headers=_h(owner_token))
    assert bad.status_code == 422 and "unknown licence" in bad.text
    assert city["usage"] == "reference_only" and city["researched_on"] == "2026-12-20"

    started = client.post(f"/projects/{pid}/research/reports", json=BRIEF, headers=_h(editor_token))
    assert started.status_code == 201 and started.json()["status"] == "QUEUED" and started.json()["version"] == 1
    rid = started.json()["id"]
    _run_all(db)
    report = client.get(f"/projects/{pid}/research/reports/{rid}", headers=_h(viewer_token)).json()
    assert report["status"] == "DONE" and report["made_by"] == reports.RULES_LABEL
    result = report["result"]
    assert result["sections"]["facts"] and result["sections"]["legends"] and result["sections"]["disputed"]
    assert [s["name"] for s in result["sources"]] == ["Sendai city history", "Wildlife of Miyagi"]
    assert "text" not in result["sources"][0] and result["sources"][0]["text_chars"] == len(CITY)
    assert result["copyright"]["credits"] == ["Wildlife of Miyagi, Nature Society, CC-BY-4.0 (https://example.org/miyagi)"]

    legend = result["sections"]["legends"][0]
    review = f"/projects/{pid}/research/reports/{rid}/claims/{legend}/review"
    assert client.post(review, json={"review": "WRONG"}, headers=_h(editor_token)).status_code == 422
    marked = client.post(review, json={"review": "WRONG", "note": "He lost it later, not as a child."}, headers=_h(editor_token)).json()
    assert legend not in marked["result"]["sections"]["legends"]
    assert client.post(review, json={"review": "VERIFIED"}, headers=_h(viewer_token)).status_code == 403

    decide = f"/projects/{pid}/research/reports/{rid}/decision"
    assert client.post(decide, json={"decision": "APPROVED"}, headers=_h(editor_token)).status_code == 403
    assert client.post(decide, json={"decision": "REJECTED"}, headers=_h(owner_token)).status_code == 422
    approved = client.post(decide, json={"decision": "APPROVED", "comment": "Good start"}, headers=_h(owner_token))
    assert approved.status_code == 200 and approved.json()["decision"] == "APPROVED"
    assert client.post(decide, json={"decision": "REJECTED", "comment": "x"}, headers=_h(owner_token)).status_code == 409
    assert client.post(review, json={"review": None}, headers=_h(owner_token)).status_code == 409

    saved = research_project.root_path + "/01_Project_Brief/research/research_report_v01.md"
    with open(saved, encoding="utf-8") as handle:
        text = handle.read()
    exported = client.get(f"/projects/{pid}/research/reports/{rid}/export", headers=_h(viewer_token))
    assert exported.status_code == 200 and exported.text == text
    for heading in ("## Facts", "## Interpretations", "## Disputed (sources disagree)", "## Sources and copyright",
                    "### Credits to show if you copy from these sources"):
        assert heading in text
    assert "## Legends" not in text  # its only legend was marked wrong
    assert "lost his right eye" not in text.split("## Sources")[0]  # marked wrong: left out
    assert "All rights reserved: use it as a reference only" in text

    # editing a source afterwards does not change the approved report; a new run is version 2
    client.patch(f"/projects/{pid}/research/sources/{city['id']}", json={"name": "Renamed", "verification_status": "RELIABLE"}, headers=_h(owner_token))
    again = client.get(f"/projects/{pid}/research/reports/{rid}", headers=_h(owner_token)).json()
    assert again["result"]["sources"][0]["name"] == "Sendai city history"
    second = client.post(f"/projects/{pid}/research/reports", json=BRIEF, headers=_h(owner_token)).json()
    assert second["version"] == 2
    overview = client.get(f"/projects/{pid}/research", headers=_h(viewer_token)).json()
    assert [r["version"] for r in overview["reports"]] == [2, 1] and overview["approved_report_id"] == rid
    events = [e.event_type for e in db.query(__import__("app.db.models", fromlist=["Event"]).Event).filter_by(project_id=pid)]
    for kind in ("research_source_added", "research_report_requested", "research_claim_reviewed", "research_report_decided", "research_source_edited"):
        assert kind in events


def test_agents_get_research_only_after_the_owner_approves(client, db, research_project, owner_token):
    from app.agents.a10_real import A10Real
    from app.agents.input_builder import build_agent_input
    from app.db.models import Task
    from app.workflow.stages import WorkflowStage

    pid = research_project.id
    _add(client, owner_token, pid, name="Wildlife of Miyagi", reference="https://example.org/miyagi", publisher="Nature Society",
         license_type="CC-BY-SA-4.0", attribution="Wildlife of Miyagi, Nature Society, CC BY-SA 4.0", text=NATURE)
    _add(client, owner_token, pid, name="City", reference="City archive", publisher="City Archive", text=CITY)
    rid = client.post(f"/projects/{pid}/research/reports", json=BRIEF, headers=_h(owner_token)).json()["id"]
    _run_all(db)
    task = db.query(Task).filter(Task.project_id == pid, Task.stage == int(WorkflowStage.PROJECT_INTAKE)).first()
    assert "research" not in build_agent_input(db, task)

    client.post(f"/projects/{pid}/research/reports/{rid}/decision", json={"decision": "APPROVED"}, headers=_h(owner_token))
    research = build_agent_input(db, task)["research"]
    assert research["report_id"] == rid and research["facts"] and research["legends"]
    assert all(f["check"] in {"SUPPORTED", "SINGLE_SOURCE"} for f in research["facts"])
    assert research["credits"] == ["Wildlife of Miyagi, Nature Society, CC BY-SA 4.0"]
    assert research["reference_only"] == ["City"]

    output = A10Real().run({"project_id": pid, "brief": {"name": "Sendai", "type": "documentary"}, "research": research}).output_json
    assert output["description"].endswith("Sources:\n- Wildlife of Miyagi, Nature Society, CC BY-SA 4.0")
    assert output["metadata_package"]["research_report"] == {"report_id": rid, "version": 1, "credits": 1}


def test_a_rejected_report_never_reaches_the_agents(client, db, research_project, owner_token):
    pid = research_project.id
    _add(client, owner_token, pid, name="City", reference="City archive", publisher="City Archive", text=CITY)
    rid = client.post(f"/projects/{pid}/research/reports", json=BRIEF, headers=_h(owner_token)).json()["id"]
    _run_all(db)
    client.post(f"/projects/{pid}/research/reports/{rid}/decision", json={"decision": "REJECTED", "comment": "too thin"}, headers=_h(owner_token))
    assert reports.approved_for_agents(db, pid) is None


def test_research_library_searches_sources_and_approved_findings_across_projects(client, db, research_project, owner_token, viewer_token):
    other = machine.create_project(db, name="Matsushima Bay", slug="matsushima", project_type="documentary", owner_id=owner_token[1],
                                   target_duration=60, aspect_ratio="16:9", frame_rate=30.0, resolution="1920x1080")
    db.commit()
    for pid, text, publisher in ((research_project.id, CITY, "City Archive"), (other.id, NATURE, "Nature Society")):
        _add(client, owner_token, pid, name=f"{publisher} notes", reference="ref", publisher=publisher, text=text)
        rid = client.post(f"/projects/{pid}/research/reports", json=BRIEF, headers=_h(owner_token)).json()["id"]
        _run_all(db)
        if pid == research_project.id:
            client.post(f"/projects/{pid}/research/reports/{rid}/decision", json={"decision": "APPROVED"}, headers=_h(owner_token))
    library = client.get("/library/research", params={"q": "nature society"}, headers=_h(viewer_token)).json()
    assert [s["project_name"] for s in library["sources"]] == ["Matsushima Bay"]
    founded = client.get("/library/research", params={"q": "founded"}, headers=_h(viewer_token)).json()["findings"]
    assert founded and {f["project_name"] for f in founded} == {"Sendai Nature Documentary"}  # the other report is not approved
    legends = client.get("/library/research", params={"kind": "LEGEND"}, headers=_h(viewer_token)).json()["findings"]
    assert legends and all(f["kind"] == "LEGEND" for f in legends)


def test_a_report_without_usable_findings_says_so_and_a_crashed_run_is_taken_over(client, db, research_project, owner_token):
    pid = research_project.id
    _add(client, owner_token, pid, name="Unrelated", reference="ref", text="Tokyo is the capital of Japan and has many trains.")
    rid = client.post(f"/projects/{pid}/research/reports", json={"topic": "Whales of Antarctica"}, headers=_h(owner_token)).json()["id"]
    row = db.get(ResearchReport, rid)
    row.status, row.claim_token, row.started_at = "RUNNING", "dead-worker:1", datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    assert reports.run_next(db, "new-worker") == rid
    db.refresh(row)
    assert row.status == "DONE" and row.claim_token.startswith("new-worker")
    assert any("No finding survived" in w for w in row.result["warnings"])
    assert row.result["open_questions"] == []


def test_worker_runs_waiting_research_when_no_step_is_waiting(client, db, research_project, owner_token):
    import importlib
    worker = importlib.import_module("scripts.worker_loop")
    pid = research_project.id
    _add(client, owner_token, pid, name="City", reference="ref", text=CITY)
    rid = client.post(f"/projects/{pid}/research/reports", json=BRIEF, headers=_h(owner_token)).json()["id"]
    assert worker._run_research(db, "w1") is True
    assert worker._run_research(db, "w1") is False
    db.expire_all()
    assert db.get(ResearchReport, rid).status == "DONE"


# ─── the AI path ──────────────────────────────────────────────────────────


class _FakeProvider:
    name = "paid-test"

    def __init__(self, output=None, error=None):
        self.output, self.error, self.calls = output, error, []

    def structured(self, system_prompt, user_prompt, output_model, images=None, facts=None, max_tokens=2048, temperature=0.2):
        from app.ai.client import LLMResult

        self.calls.append(facts)
        if self.error:
            return LLMResult(ok=False, error=self.error, provider=self.name, model="m1")
        return LLMResult(ok=True, output=output_model.model_validate(self.output), provider=self.name, model="m1",
                         prompt_tokens=1000, completion_tokens=200, cost_usd=0.012)


def test_ai_findings_go_through_the_same_checks(monkeypatch):
    from app.ai import client as ai_client

    fake = _FakeProvider({"summary": "Founding and wildlife.", "open_questions": ["Population today?"], "claims": [
        {"text": "Sendai was founded in 1600 by Date Masamune.", "kind": "FACT", "topic": "history", "confidence": "high",
         "evidence": [{"source_id": 1, "quote": "Sendai was founded in 1600 by the daimyo Date Masamune."},
                      {"source_id": 2, "quote": "The castle town of Sendai was founded in 1600 by Date Masamune."}]},
        {"text": "Sendai has 2 million bears.", "kind": "FACT", "evidence": [{"source_id": 2, "quote": "Sendai has two million bears in total."}]},
    ]})
    monkeypatch.setattr(ai_client, "_client", fake)
    sources = [_source(1, CITY, "City Archive"), _source(2, NATURE, "Nature Society")]
    made = reports.build_result(BRIEF, sources)
    assert made["made_by"] == "paid-test / m1"
    result = made["result"]
    assert [c["check"] for c in result["claims"]] == ["SUPPORTED"]
    assert [c["text"] for c in result["rejected"]] == ["Sendai has 2 million bears."]
    assert result["open_questions"][0] == "Population today?" and result["ai_summary"] == "Founding and wildlife."
    shown = fake.calls[0]["sources"]
    assert [s["id"] for s in shown] == [1, 2] and shown[0]["text"] == CITY


def test_when_the_ai_fails_the_built_in_rules_make_the_report_and_say_so(monkeypatch):
    from app.ai import client as ai_client

    monkeypatch.setattr(ai_client, "_client", _FakeProvider(error="ai_budget: the monthly AI limit is $1.00"))
    made = reports.build_result(BRIEF, [_source(1, CITY, "City Archive")])
    assert made["made_by"] == reports.RULES_LABEL
    assert made["result"]["claims"] and "monthly AI limit" in made["result"]["warnings"][0]


def test_a_misconfigured_provider_fails_the_report_with_the_reason(client, db, research_project, owner_token, monkeypatch):
    from app.ai import client as ai_client
    from app.config import get_settings

    pid = research_project.id
    _add(client, owner_token, pid, name="City", reference="ref", text=CITY)
    rid = client.post(f"/projects/{pid}/research/reports", json=BRIEF, headers=_h(owner_token)).json()["id"]
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "")
    get_settings.cache_clear()
    ai_client.reset_llm()
    try:
        reports.run_next(db, "w")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        ai_client.reset_llm()
    row = db.get(ResearchReport, rid)
    db.refresh(row)
    assert row.status == "FAILED" and "LLM_API_KEY is empty" in row.error and row.result is None


# ─── Wikipedia ────────────────────────────────────────────────────────────


def _wiki_client(payload, status=200, seen=None):
    def handle(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=payload)
    return httpx.Client(transport=httpx.MockTransport(handle))


def test_wikipedia_article_becomes_a_source_with_its_licence(monkeypatch):
    from app.config import get_settings
    from app.research.wikipedia import WikipediaError, fetch_article

    monkeypatch.setenv("RESEARCH_WIKIPEDIA_ENABLED", "false")
    get_settings.cache_clear()
    with pytest.raises(WikipediaError, match="switched off"):
        fetch_article("Sendai")
    monkeypatch.setenv("RESEARCH_WIKIPEDIA_ENABLED", "true")
    get_settings.cache_clear()
    try:
        seen = []
        page = {"query": {"pages": [{"title": "Sendai", "lastrevid": 123456, "fullurl": "https://en.wikipedia.org/wiki/Sendai",
                                     "extract": "Sendai is the capital city of Miyagi Prefecture.\n\n== History ==\nSendai was founded in 1600."}]}}
        fields = fetch_article("sendai", client=_wiki_client(page, seen=seen))
        assert seen[0].url.host == "en.wikipedia.org" and seen[0].url.params["titles"] == "sendai"
        assert fields["license_type"] == "CC-BY-SA-4.0" and fields["origin"] == "wikipedia"
        assert fields["reference"] == "https://en.wikipedia.org/w/index.php?title=Sendai&oldid=123456"
        assert fields["attribution"].startswith('"Sendai", Wikipedia contributors, CC BY-SA 4.0')
        assert "founded in 1600" in fields["text"]
        with pytest.raises(WikipediaError, match="no Wikipedia article"):
            fetch_article("Nowhere", client=_wiki_client({"query": {"pages": [{"title": "Nowhere", "missing": True}]}}))
        with pytest.raises(WikipediaError, match="answered 503"):
            fetch_article("Sendai", client=_wiki_client({}, status=503))
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_wikipedia_route_is_refused_while_switched_off(client, research_project, owner_token):
    response = client.post(f"/projects/{research_project.id}/research/sources/wikipedia", json={"title": "Sendai"}, headers=_h(owner_token))
    assert response.status_code == 422 and "switched off" in response.json()["detail"]


def test_sources_keep_every_blueprint_field(client, db, research_project, owner_token):
    added = _add(client, owner_token, research_project.id, name="Sendai city history", reference="https://example.org/a", publisher="City",
                 kind="article", researched_on="2026-12-01", verification_status="RELIABLE", license_type="CC-BY-4.0",
                 usage_restrictions="Credit the city.", attribution="City of Sendai", notes="Dates before 1600 are uncertain.", text=CITY)
    row = db.get(ResearchSource, added["id"])
    assert (row.name, row.reference, row.publisher, row.verification_status, row.license_type, row.usage_restrictions, row.notes) == (
        "Sendai city history", "https://example.org/a", "City", "RELIABLE", "CC-BY-4.0", "Credit the city.", "Dates before 1600 are uncertain.")
    assert row.researched_on.date().isoformat() == "2026-12-01" and row.created_by == owner_token[1]
    full = client.get(f"/projects/{research_project.id}/research/sources/{added['id']}", headers=_h(owner_token)).json()
    assert full["text"] == CITY and added["text"] is None and added["text_preview"] == CITY[:240]
    assert json.dumps(full)  # serialisable
    assert db.query(User).filter(User.role == UserRole.OWNER).count() == 1
