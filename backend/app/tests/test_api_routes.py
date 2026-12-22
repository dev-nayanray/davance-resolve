"""Route-level smoke tests — every API route must answer without a 5xx.

The service layer is covered elsewhere. These tests exist because a broken
route handler (a response built with the wrong shape, a misused attribute)
passes every service-level test while the dashboard shows
"Internal Server Error".

Checks:
  1. The smoke list covers every route the app declares (and nothing else).
  2. The dashboard's project detail returns the task graph.
  3. Every route answers a real request without a 5xx.
  4. Unknown ids are a 4xx, not a crash.
  5. Protected routes reject anonymous callers.
"""
from __future__ import annotations

import os

import pytest

# (method, path, json body, query, auth). Paths use the app's own parameter
# names; `completed_project` below fills them from a project driven to
# completion.
OWNER, SERVICE, ANON = "owner", "service", "anon"
P = "/projects/{project_id}"
R = P + "/renders/{render_id}"
RS = P + "/research"
SMOKE_ROUTES = [
    ("GET", "/health", None, None, ANON),
    ("GET", "/health/ready", None, None, ANON),
    ("POST", "/auth/login", {"email": "owner@example.com", "password": "test1234"}, None, ANON),
    ("POST", "/auth/refresh", {"refresh_token": "{refresh_token}"}, None, ANON),
    ("GET", "/auth/me", None, None, OWNER),
    ("POST", "/auth/logout", None, None, ANON),
    ("GET", "/media/preview", None, {"p": "eA==", "e": 0, "s": "0"}, ANON),
    ("GET", "/dashboard/costs", None, None, OWNER),
    ("GET", "/dashboard/resolve", None, None, OWNER),
    ("GET", "/library/assets", None, {"q": "clip", "kind": "video"}, OWNER),
    ("GET", "/library/duplicates", None, None, OWNER),
    ("GET", "/library/luts", None, None, OWNER),
    ("GET", "/library/licences", None, {"only_problems": "true"}, OWNER),
    ("GET", "/users", None, None, OWNER),
    ("GET", "/tasks", None, None, OWNER),
    ("GET", "/tasks/{task_id}", None, None, OWNER),
    ("POST", P + "/pause", {"reason": "smoke"}, None, OWNER),
    ("POST", P + "/resume", None, None, OWNER),
    ("PATCH", "/tasks/{task_id}/assign", {"user_id": None}, None, OWNER),
    ("POST", "/tasks/{task_id}/lock", {"note": "smoke"}, None, OWNER),
    ("GET", "/tasks/{task_id}/compare", None, {"other": "{task_id}"}, OWNER),
    ("DELETE", "/tasks/{task_id}/lock", None, None, OWNER),
    ("POST", "/tasks/{task_id}/stop", {"reason": "smoke"}, None, OWNER),
    ("GET", "/dashboard/stats", None, None, OWNER),
    ("GET", "/dashboard/licences", None, None, OWNER),
    ("POST", "/projects", {"name": "Routes", "type": "youtube_essay"}, None, OWNER),
    ("GET", "/projects", None, None, OWNER),
    ("GET", P, None, None, OWNER),
    ("POST", P + "/advance", None, None, OWNER),
    ("POST", P + "/media_intake", {"project_root": "{project_root}"}, None, OWNER),
    ("GET", P + "/assets", None, None, OWNER),
    ("PATCH", P + "/assets/{asset_id}", {"license_type": "owner-owned", "evidence_pointer": "{evidence}"}, None, OWNER),
    ("GET", P + "/renders", None, None, OWNER),
    ("GET", R, None, None, OWNER),
    ("POST", P + "/renders/dispatch", {"preset": "shorts_9x16"}, None, OWNER),
    ("POST", P + "/renders/post_render_qc", {"render_id": "{render_id}"}, None, OWNER),
    ("POST", P + "/renders/delivery_report", None, None, OWNER),
    ("GET", R + "/download", None, None, OWNER),
    ("GET", R + "/progress", None, None, OWNER),
    ("POST", R + "/cancel", None, None, OWNER),
    ("GET", P + "/publishing/packages", None, None, OWNER),
    ("GET", P + "/publishing", None, None, OWNER),
    ("POST", P + "/publishing/manual_delivery", {"platform": "manual"}, None, OWNER),
    ("GET", P + "/publishing/manual_delivery/download", None, None, OWNER),
    ("GET", P + "/publishing/pending", None, None, SERVICE),
    ("POST", P + "/publishing/result", {"publication_id": "{publication_id}", "ok": False, "error": "smoke"}, None, SERVICE),
    ("POST", "/approvals", {"project_id": "{project_id}", "approval_type": "editing_plan", "artifact_ref": "agent_outputs:{output_id}", "artifact_version": "v1", "decision": "APPROVE"}, None, OWNER),
    ("GET", "/approvals/pending", None, {"project_id": "{project_id}"}, OWNER),
    ("GET", "/approvals", None, {"project_id": "{project_id}"}, OWNER),
    ("GET", "/workers/claim", None, {"agent_id": "A01"}, SERVICE),
    ("POST", "/workers/{task_id}/heartbeat", {"claim_token": "not-the-claim"}, None, SERVICE),
    ("POST", "/workers/{task_id}/complete", {"agent_id": "A01", "claim_token": "not-the-claim"}, None, SERVICE),
    ("POST", "/workers/{task_id}/fail", {"error_type": "smoke", "message": "smoke", "claim_token": "not-the-claim"}, None, SERVICE),
    ("GET", "/agents", None, None, OWNER),
    ("GET", "/agents/catalog", None, None, OWNER),
    ("PATCH", "/agents/catalog/{catalog_id}", {"enabled": True}, None, OWNER),
    ("PATCH", P + "/mode", {"mode": "HYBRID"}, None, OWNER),
    ("POST", P + "/restart", {"stage": 18, "reason": "smoke"}, None, OWNER),
    ("POST", "/tasks/{task_id}/start", None, None, OWNER),
    ("POST", "/tasks/{task_id}/retry", None, None, OWNER),
    ("PATCH", "/tasks/{task_id}/mode", {"mode": None}, None, OWNER),
    ("GET", "/errors", None, {"project_id": "{project_id}"}, OWNER),
    ("GET", "/events", None, {"project_id": "{project_id}"}, OWNER),
    ("GET", "/controller/heartbeat", None, None, SERVICE),
    ("POST", "/controller/heartbeat", {"status": {}}, None, SERVICE),
    ("GET", "/controller/pending_commands", None, None, SERVICE),
    ("POST", "/controller/result", {"command_id": "00000000-0000-0000-0000-000000000000", "ok": True}, None, SERVICE),
    ("GET", "/library/research", None, {"q": "castle"}, OWNER),
    ("GET", RS, None, None, OWNER),
    ("POST", RS + "/sources", {"name": "Smoke source", "reference": "https://example.org/smoke", "text": "Smoke text."}, None, OWNER),
    ("POST", RS + "/sources/wikipedia", {"title": "Sendai"}, None, OWNER),  # switched off in tests: 422, no network
    ("GET", RS + "/sources/{source_id}", None, None, OWNER),
    ("PATCH", RS + "/sources/{source_id}", {"verification_status": "RELIABLE"}, None, OWNER),
    ("POST", RS + "/reports", {"topic": "Smoke topic"}, None, OWNER),
    ("GET", RS + "/reports/{report_id}", None, None, OWNER),
    ("POST", RS + "/reports/{report_id}/claims/{claim_id}/review", {"review": "VERIFIED"}, None, OWNER),
    ("POST", RS + "/reports/{report_id}/decision", {"decision": "APPROVED"}, None, OWNER),
    ("GET", RS + "/reports/{report_id}/export", None, None, OWNER),
    ("GET", P + "/shots", None, None, OWNER),
    ("POST", P + "/shots/{sha256}/label", {"label": "GOOD"}, None, OWNER),
    ("GET", "/shots/agreement", None, None, OWNER),
    ("GET", P + "/plan", None, None, OWNER),
    ("GET", P + "/edit", None, None, OWNER),
    ("PUT", P + "/edit/changes/{sha256}", {"role": "B_ROLL"}, None, OWNER),  # unknown clip: 404
    ("DELETE", P + "/edit/changes/{sha256}", None, None, OWNER),  # no change in force: 404
    ("GET", P + "/edit/compare", None, {"a": 1, "b": 1}, OWNER),
    ("PUT", P + "/edit/look", {"look": "warm_documentary"}, None, OWNER),
    ("GET", P + "/finish", None, None, OWNER),
    ("PUT", P + "/finish/settings", {"music_mood": "calm"}, None, OWNER),
    ("PUT", P + "/finish/transcripts/{sha256}", {"format": "text", "content": "Hello."}, None, OWNER),  # unknown: 404
    ("DELETE", P + "/finish/transcripts/{sha256}", None, None, OWNER),  # none in force: 404
    ("GET", P + "/finish/subtitles/{kind}", None, {"format": "srt"}, OWNER),
    ("GET", P + "/review", None, None, OWNER),
    ("PUT", P + "/review/changes", {"title": "Smoke title"}, None, OWNER),
    ("POST", P + "/review/revision", {"comment": "smoke revision"}, None, OWNER),  # nothing waiting: 409
    ("POST", P + "/review/decision", {"gate": "package", "decision": "APPROVE"}, None, OWNER),  # nothing waiting: 409
    ("GET", P + "/review/compare", None, {"a": "{task_id}", "b": "{task_id}"}, OWNER),  # not an SEO version: 404
    # Photos (Phase 10): the smoke project is a video project, so these answer 409 "not a photo project".
    ("GET", P + "/photos", None, None, OWNER),
    ("GET", P + "/photos/file", None, {"path": "{project_root}"}, OWNER),
    ("PUT", P + "/photos/choices", {"photo": "*", "changes": {"text": "Smoke"}}, None, OWNER),
    ("POST", P + "/photos/revision", {"gate": "plan", "comment": "smoke revision"}, None, OWNER),
    ("POST", P + "/photos/decision", {"gate": "plan", "decision": "APPROVE"}, None, OWNER),
    ("GET", P + "/photos/download", None, None, OWNER),
]

# Reachable without credentials by design.
PUBLIC_ROUTES = {
    ("GET", "/health"), ("GET", "/health/ready"), ("POST", "/auth/login"), ("POST", "/auth/refresh"), ("POST", "/auth/logout"),
    ("GET", "/media/preview"),  # the signed link is the permission
}

# Routes that take an id which may not exist, with the body each needs.
UNKNOWN_ID_ROUTES = {
    "GET " + P: None,
    "POST " + P + "/advance": None,
    "POST " + P + "/media_intake": {"project_root": "{project_root}"},
    "GET " + P + "/assets": None,
    "PATCH " + P + "/assets/{asset_id}": {"license_type": "owner-owned"},
    "GET " + P + "/renders": None,
    "GET " + R: None,
    "POST " + P + "/renders/dispatch": {"preset": "shorts_9x16"},
    "POST " + P + "/renders/post_render_qc": {"render_id": 0},
    "POST " + P + "/renders/delivery_report": None,
    "GET " + R + "/download": None,
    "GET " + R + "/progress": None,
    "POST " + R + "/cancel": None,
    "GET " + P + "/publishing/packages": None,
    "GET " + P + "/publishing": None,
    "POST " + P + "/publishing/manual_delivery": {"platform": "manual"},
    "GET " + P + "/publishing/manual_delivery/download": None,
    "PATCH /agents/catalog/{catalog_id}": {"enabled": True},
    "PATCH " + P + "/mode": {"mode": "AUTO"},
    "POST " + P + "/restart": {"stage": 5, "reason": "smoke"},
    "POST /tasks/{task_id}/start": None,
    "POST /tasks/{task_id}/retry": None,
    "PATCH /tasks/{task_id}/mode": {"mode": "AUTO"},
    "GET /tasks/{task_id}": None,
    "POST /tasks/{task_id}/stop": {"reason": "smoke"},
    "PATCH /tasks/{task_id}/assign": {"user_id": None},
    "POST /tasks/{task_id}/lock": {"note": "smoke"},
    "DELETE /tasks/{task_id}/lock": None,
    "POST " + P + "/pause": {"reason": "smoke"},
    "POST " + P + "/resume": None,
    "POST " + P + "/publishing/result": {"publication_id": 0, "ok": True},
    "POST /workers/{task_id}/heartbeat": {"claim_token": "x"},
    "POST /workers/{task_id}/complete": {"agent_id": "A01", "claim_token": "x"},
    "POST /workers/{task_id}/fail": {"error_type": "smoke", "message": "smoke", "claim_token": "x"},
    "GET " + RS: None,
    "POST " + RS + "/sources": {"name": "x", "reference": "x"},
    "GET " + RS + "/sources/{source_id}": None,
    "PATCH " + RS + "/sources/{source_id}": {"notes": "x"},
    "POST " + RS + "/reports": {"topic": "Smoke topic"},
    "GET " + RS + "/reports/{report_id}": None,
    "POST " + RS + "/reports/{report_id}/claims/{claim_id}/review": {"review": None},
    "POST " + RS + "/reports/{report_id}/decision": {"decision": "APPROVED"},
    "GET " + RS + "/reports/{report_id}/export": None,
    "GET " + P + "/shots": None,
    "POST " + P + "/shots/{sha256}/label": {"label": "BAD"},
    "GET " + P + "/plan": None,
    "GET " + P + "/edit": None,
    "PUT " + P + "/edit/changes/{sha256}": {"role": "A_ROLL"},
    "DELETE " + P + "/edit/changes/{sha256}": None,
    "GET " + P + "/edit/compare": None,
    "PUT " + P + "/edit/look": {"look": "cool"},
    "GET " + P + "/finish": None,
    "PUT " + P + "/finish/settings": {"music_mood": "calm"},
    "PUT " + P + "/finish/transcripts/{sha256}": {"format": "text", "content": "Hello."},
    "DELETE " + P + "/finish/transcripts/{sha256}": None,
    "GET " + P + "/finish/subtitles/{kind}": None,
    "GET " + P + "/review": None,
    "PUT " + P + "/review/changes": {"title": "x"},
    "POST " + P + "/review/revision": {"comment": "smoke revision"},
    "POST " + P + "/review/decision": {"gate": "package", "decision": "APPROVE"},
    "GET " + P + "/review/compare": None,
    "GET " + P + "/photos": None,
    "GET " + P + "/photos/file": None,
    "PUT " + P + "/photos/choices": {"photo": "*", "changes": {"text": "x"}},
    "POST " + P + "/photos/revision": {"gate": "plan", "comment": "smoke revision"},
    "POST " + P + "/photos/decision": {"gate": "plan", "decision": "APPROVE"},
    "GET " + P + "/photos/download": None,
}
SERVICE_ONLY = ("/publishing/result", "/publishing/pending", "/workers/", "/controller/")


def _headers(auth: str, token: str) -> dict:
    if auth == OWNER:
        return {"Authorization": f"Bearer {token}"}
    if auth == SERVICE:
        return {"X-Service-Token": "test-service-token"}
    return {}


def _fill(value, ctx: dict):
    """Replace {placeholder} strings inside paths, bodies and query params."""
    if isinstance(value, str):
        return value.format(**ctx)
    if isinstance(value, dict):
        return {key: _fill(item, ctx) for key, item in value.items()}
    return value


def _call(client, method, path, body, params, headers):
    """Return (status, detail). TestClient re-raises server errors, so catch them."""
    try:
        resp = client.request(method, path, json=body, params=params, headers=headers)
        return resp.status_code, resp.text[:300]
    except Exception as exc:  # noqa: BLE001
        return 500, f"{type(exc).__name__}: {exc}"


def _smoke(client, token: str, ctx: dict, routes, expect) -> list[str]:
    """Call `routes` [(method, path, body, query, auth)] and report each one that fails `expect`."""
    report = []
    for method, path, body, params, auth in routes:
        status, detail = _call(client, method, _fill(path, ctx), _fill(body, ctx), _fill(params, ctx), _headers(auth, token))
        if not expect(status):
            report.append(f"{method:6} {path} -> {status} {detail}")
    return report


@pytest.fixture(scope="function")
def completed_project(db, owner_token, tmp_path):
    """Drive one project from intake to delivery through the production worker path."""
    from app.db.models import Project, ProjectAsset, Publication, Render, Task
    from scripts.run_e2e_project import run_e2e_project

    project_root = str(tmp_path / "routes_project")
    result = run_e2e_project(
        project_name="Routes", project_type="youtube_essay",
        project_root=project_root, preset_name="youtube_16x9", verbose=False,
    )
    project_id = result["project_id"]
    editing_output_id = (
        db.query(Task).filter(Task.project_id == project_id, Task.agent_id == "A03").first().output_id
    )
    return {
        "project_id": project_id,
        "project_root": project_root,
        "task_id": db.query(Task).filter(Task.project_id == project_id).first().id,
        "asset_id": db.query(ProjectAsset).filter(ProjectAsset.project_id == project_id).first().id,
        "render_id": db.query(Render).filter(Render.project_id == project_id).first().id,
        "publication_id": db.query(Publication).filter(Publication.project_id == project_id).first().id,
        "output_id": editing_output_id,
        "catalog_id": "agent-04",
        "source_id": 0,  # research: unknown ids, so the routes answer 404
        "report_id": 0,
        "claim_id": "c1",
        "sha256": "0" * 64,  # shots: a clip that is not in the analysis, so the label route answers 404
        "kind": "main",  # finish: the main cut's subtitles
        "evidence": os.path.join(project_root, "12_License_Evidence", "owner-owned.txt"),
        "_status": db.get(Project, project_id).status.value,
    }


def test_smoke_list_matches_the_app_routes(client):
    """The smoke list covers every declared route, so a new route cannot ship unexercised."""
    from app.main import app

    # The OpenAPI document is FastAPI's public description of its routes. The
    # internal `app.routes` list changed shape between releases.
    declared = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    covered = {(method, path) for method, path, _, _, _ in SMOKE_ROUTES}
    assert covered == declared, (
        f"routes missing from SMOKE_ROUTES: {sorted(declared - covered)}\n"
        f"routes in SMOKE_ROUTES but not in the app: {sorted(covered - declared)}"
    )


def test_project_detail_returns_the_task_graph(client, owner_token):
    """GET /projects/{id} backs the dashboard's project page: 200 with its tasks, 404 when missing."""
    headers = _headers(OWNER, owner_token[0])
    created = client.post("/projects", json={"name": "Detail", "type": "youtube_essay"}, headers=headers)
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]

    resp = client.get(f"/projects/{project_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] == project_id
    stages = [task["stage"] for task in body["tasks"]]
    assert stages and stages == sorted(stages), "project detail must include the task graph"
    assert {"id", "stage", "stage_name", "agent_id", "status", "retry_count", "cost_usd"} <= set(body["tasks"][0])

    assert client.get("/projects/does-not-exist", headers=headers).status_code == 404


def test_every_route_answers_without_a_5xx(client, completed_project, owner_token):
    token = owner_token[0]
    login = client.post("/auth/login", json={"email": "owner@example.com", "password": "test1234"}).json()
    ctx = {**completed_project, "refresh_token": login["refresh_token"]}
    report = _smoke(client, token, ctx, SMOKE_ROUTES, lambda status: status < 500)
    assert not report, "routes returning 5xx:\n" + "\n".join(report)


def test_unknown_ids_are_a_client_error_not_a_crash(client, completed_project, owner_token):
    ctx = {
        **completed_project,
        "project_id": "00000000-0000-0000-0000-000000000000",
        "render_id": 0,
        "asset_id": 0,
        "task_id": "unknown",
        "catalog_id": "agent-99",
    }
    routes = []
    for key, body in UNKNOWN_ID_ROUTES.items():
        method, path = key.split(" ", 1)
        routes.append((method, path, body, None, _auth_of(path)))
    report = _smoke(client, owner_token[0], ctx, routes, lambda status: 400 <= status < 500)
    assert not report, "unknown ids must be a 4xx:\n" + "\n".join(report)


def test_protected_routes_reject_anonymous_callers(client, completed_project):
    routes = [
        (method, path, body, params, ANON)
        for method, path, body, params, _ in SMOKE_ROUTES
        if (method, path) not in PUBLIC_ROUTES
    ]
    report = _smoke(client, "", completed_project, routes, lambda status: status in (401, 403))
    assert not report, "protected routes reachable without credentials:\n" + "\n".join(report)


def _auth_of(path: str) -> str:
    """Credentials a route needs when the caller is not stated by SMOKE_ROUTES."""
    return SERVICE if any(part in path for part in SERVICE_ONLY) else OWNER
