"""Workspace authorization, routing and immutable call snapshots."""

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from sunosentry.product import create_app


def ws(key):
    return {"X-Workspace-Key": key}


def auth(key):
    return {"Authorization": "Bearer " + key}


A = "a" * 64
B = "b" * 64
CONFIG = "/v1/workspace"
CALLS = "/v1/calls"
INBOX = "/v1/inbox"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("SUNOSENTRY_OPERATORS", raising=False)
    monkeypatch.delenv("SUNOSENTRY_ADMIN_KEY", raising=False)
    with TestClient(create_app(tmp_path / "desk.db", "inprocess")) as client:
        yield client


def publish(app, version=0, key=A, **profile):
    return app.put(CONFIG, headers=ws(key), json={"version": version, "profile": profile})


def turn(app, call, text):
    return app.post(
        CALLS + "/" + call["id"] + "/turns",
        headers=auth(call["caller"]),
        json={"version": 0, "text": text, "request_id": uuid4().hex},
    ).json()


def test_publication_race_and_retention(app):
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda name: publish(app, name=name).status_code, ["North", "South"]))
    assert sorted(codes) == [200, 409]
    for i in range(1, 10):
        result = publish(app, i, name=f"West {i}").json()
    assert [item["version"] for item in result["history"]] == list(range(3, 11))
    assert app.get(CONFIG, headers=ws(B)).json()["version"] == 0
    assert app.get(CONFIG).json()["editable"] is False
    assert publish(app, key="").status_code == 403


@pytest.mark.parametrize(
    "bad",
    [
        {"wait": 29},
        {"wait": 601},
        {"agent": "<script>"},
        {"safety": False},
        {"voice": "unknown"},
        {"leak": {"team": "other"}},
        {"follow_up": "true"},
    ],
)
def test_invalid_publications(app, bad):
    assert publish(app, **bad).status_code == 422
    assert app.get(CONFIG, headers=ws(A)).json()["version"] == 0


def test_personal_preview_call_snapshot_and_isolation(app, monkeypatch):
    profile = {
        "name": "North",
        "voice": "af_bella",
        "agent": "Nia",
        "wait": 35,
        "follow_up": False,
        "leak": {"team": "Facilities", "priority": "Standard", "review": True},
    }
    route = app.post(CONFIG + "/preview", json={"profile": profile, "issue": "leak"}).json()
    assert route == {"team": "Facilities", "priority": "Standard", "handling": "Team review"}
    assert app.get(CONFIG, headers=ws(A)).json()["version"] == 0
    assert not app.get(INBOX, headers=auth(A)).json()["items"]
    assert publish(app, **profile).status_code == 200
    call = app.post(CALLS, headers=ws(A)).json()
    path = CALLS + "/" + call["id"]
    assert publish(app, 1, name="East").status_code == 200
    monkeypatch.setattr("sunosentry.channels.speak", lambda text, voice: (text + voice).encode())
    audio = app.get(path + "/speech?version=0", headers=auth(call["caller"]))
    assert b"Nia" in audio.content and audio.content.endswith(b"af_bella")
    state = turn(app, call, "Water is leaking in the kitchen")
    assert state["status"] == "queued" and state["draft"] is None and state["revision"] == 1
    assert state["brief"]["team"] == route["team"]
    assert state["deadline"] - state["queued_at"] == pytest.approx(35, abs=0.1)
    assert not any(e["event"] == "mcp.completed" for e in state["events"])
    assert app.get(path, headers=auth(B)).status_code == 403
    assert not app.get(INBOX, headers=auth(B)).json()["items"]
    assert not app.get(path, headers=auth(A)).json()["turns"]
    assert app.get(INBOX, headers=auth(call["dispatcher"])).status_code == 403
    assert (
        app.post(
            path + "/caller/callback",
            headers=auth(call["caller"]),
            json={"request_id": uuid4().hex, "version": 1},
        ).status_code
        == 409
    )
    second = app.post(CALLS, headers=ws(A)).json()
    assert second["profile"]["name"] == "East"
    assert app.get(CALLS + "/" + second["id"], headers=auth(call["dispatcher"])).status_code == 403
    assert turn(app, second, "Water leak")["draft"]


def test_hard_limits_and_priority(app):
    publish(app, access="Facilities", general="Front desk")
    for text in ("speak to a human", "I am locked out", "I smell gas"):
        assert turn(app, app.post(CALLS, headers=ws(A)).json(), text)["status"] == "queued"
    items = app.get(INBOX, headers=auth(A)).json()["items"]
    assert [(r["brief"]["team"], r["brief"]["priority"]) for r in items] == [
        ("Safety", "Urgent"),
        ("Facilities", "High"),
        ("Front desk", "Standard"),
    ]
    assert items[1]["brief"]["reason"] == "Identity verification required"


def test_separate_staff_admin_and_caller(tmp_path, monkeypatch):
    monkeypatch.setenv("SUNOSENTRY_OPERATORS", json.dumps({"desk": B}))
    monkeypatch.setenv("SUNOSENTRY_ADMIN_KEY", A)
    with TestClient(create_app(tmp_path / "shared.db", "inprocess")) as app:
        assert publish(app, key=B).status_code == 403
        assert publish(app, name="West").status_code == 200
        assert app.get(CONFIG, headers=ws(B)).json()["history"] == []
        assert app.get(CONFIG, headers=ws(A)).json()["editable"]
        assert app.get(INBOX, headers=auth(A)).status_code == 403
        call = app.post(CALLS).json()
        assert call["profile"]["name"] == "West" and not call["dispatcher"]
        turn(app, call, "dispatcher")
        assert app.get(INBOX, headers=auth(B)).json()["items"][0]["id"] == call["id"]
    monkeypatch.setenv("SUNOSENTRY_ADMIN_KEY", B)
    with pytest.raises(ValueError):
        create_app(tmp_path / "shared.db", "inprocess")
