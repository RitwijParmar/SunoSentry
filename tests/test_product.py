from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient

from sunosentry.product import create_app


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def turn(text, version=0):
    return {"text": text, "version": version, "request_id": uuid4().hex}


def test_proposal_retries_and_dispatcher_media(tmp_path):
    path = tmp_path / "calls.db"
    with TestClient(create_app(path, "inprocess")) as client:
        call = client.post("/v1/calls").json()
        url = f"/v1/calls/{call['id']}"
        caller, operator = auth(call["caller"]), auth(call["dispatcher"])
        assert client.get(url, headers=auth("wrong")).status_code == 403
        assert client.get(url, headers=operator).json()["turns"] == []
        assert client.post(f"{url}/dispatcher/accept", headers=caller).status_code == 403
        assert client.post(f"{url}/turns", headers=operator, json=turn("No heat")).status_code == 403

        first = turn("Water is leaking under the sink. Email me at sample@example.net.")
        draft = client.post(f"{url}/turns", headers=caller, json=first).json()
        assert draft["status"] == "draft"
        assert "sample@example.net" not in str(draft)
        assert client.post(f"{url}/turns", headers=caller, json=first).json()["version"] == 1
        assert client.post(f"{url}/turns", headers=caller, json={**first, "text": "No heat"}).status_code == 409
        assert client.post(f"{url}/confirm", headers=caller, json={"draft_id": "stale-proposal", "version": 1,
                                                                 "request_id": uuid4().hex}).status_code == 409
        confirmation = {"draft_id": draft["draft"]["id"], "version": draft["version"], "request_id": uuid4().hex}
        queued = client.post(f"{url}/confirm", headers=caller, json=confirmation).json()
        assert queued["status"] == "queued"
        assert client.post(f"{url}/confirm", headers=caller, json=confirmation).json()["version"] == 2

    with TestClient(create_app(path, "inprocess")) as client:
        brief = client.get(url, headers=operator).json()["brief"]
        assert brief["issue"] == "water leak"
        assert client.post(f"{url}/dispatcher/accept", headers=operator).json()["status"] == "accepted"
        with client.websocket_connect(f"{url}/media") as call_ws:
            call_ws.send_text(call["caller"])
            with client.websocket_connect(f"{url}/media") as operator_ws:
                operator_ws.send_text(call["dispatcher"])
                assert operator_ws.receive_json()["type"] == "pair"
                assert call_ws.receive_json()["type"] == "pair"
                call_ws.send_json({"type": "offer", "payload": {"sdp": "test"}})
                assert operator_ws.receive_json()["type"] == "offer"
                assert client.get(url, headers=caller).json()["status"] == "accepted"
                call_ws.send_json({"type": "media_ready"})
                call_ws.send_json({"type": "ice"})
                assert operator_ws.receive_json()["type"] == "ice"
                operator_ws.send_json({"type": "media_ready"})
                operator_ws.send_json({"type": "ice"})
                assert call_ws.receive_json()["type"] == "ice"
                assert client.get(url, headers=caller).json()["status"] == "connected"
                # Deliver the simulated disconnect before TestClient cancels its ASGI task.
                operator_ws.close()
                assert call_ws.receive_json()["type"] == "peer_left"


def test_timeout_and_new_attempt(tmp_path, monkeypatch):
    from sunosentry import dispatch_store

    now = dispatch_store.time.time()
    monkeypatch.setattr(dispatch_store.time, "time", lambda: now)
    with TestClient(create_app(tmp_path / "calls.db", "inprocess", 1)) as client:
        call = client.post("/v1/calls").json()
        url = f"/v1/calls/{call['id']}"
        caller = auth(call["caller"])
        queued = client.post(f"{url}/turns", headers=caller, json=turn("I need a human.")).json()
        now += 2
        timed_out = client.get(url, headers=caller).json()
        assert timed_out["status"] == "timed_out"
        assert timed_out["version"] == queued["version"] + 1
        assert client.post(f"{url}/dispatcher/accept", headers=auth(call["dispatcher"])).status_code == 409
        again = client.post(f"{url}/turns", headers=caller, json=turn("Can I speak to a dispatcher?", timed_out["version"]))
        assert again.json()["status"] == "queued"


def test_concurrent_requests_and_policy_failure(tmp_path):
    with TestClient(create_app(tmp_path / "calls.db", "failure")) as client:
        call = client.post("/v1/calls").json()
        url = f"/v1/calls/{call['id']}"
        caller = auth(call["caller"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: client.post(f"{url}/turns", headers=caller, json=turn("No heat")), range(2)))
        assert sorted(response.status_code for response in results) == [200, 409]
        state = client.get(url, headers=caller).json()
        assert state["status"] == "queued"
        assert state["brief"]["reason"] == "Policy or capacity unavailable"
        assert sum(event["event"] == "handoff.queued" for event in state["events"]) == 1


def test_ordinary_smell_does_not_trigger_safety(tmp_path):
    with TestClient(create_app(tmp_path / "calls.db", "inprocess")) as client:
        call = client.post("/v1/calls").json()
        response = client.post(f"/v1/calls/{call['id']}/turns", headers=auth(call["caller"]),
                               json=turn("I like the smell of fresh paint."))
        assert response.json()["status"] == "intake"
