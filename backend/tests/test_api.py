"""HTTP layer: routing, status codes and error shapes for editing and impact analysis."""

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client(monkeypatch, store_factory):
    """Runs every API test on each store; per-request stores prove persistence across requests."""
    monkeypatch.setattr(main, "store_factory", store_factory)
    return TestClient(main.app)


def _ok(r):
    assert r.status_code < 300, r.text
    return r.json()


def _setup(c):
    pump = _ok(c.post("/api/ontology/classes", json={"label": "Pump"}))["uri"]
    tank = _ok(c.post("/api/ontology/classes", json={"label": "Tank"}))["uri"]
    tag = _ok(c.post("/api/ontology/classes/attributes", params={"class_uri": pump},
                     json={"label": "Tag", "datatype": "string"}))["uri"]
    feeds = _ok(c.post("/api/ontology/classes/relations", params={"class_uri": pump},
                       json={"label": "feeds", "range_uri": tank}))["uri"]
    _ok(c.post("/api/ontology/publish"))
    return pump, tank, tag, feeds


def test_patch_endpoints_update_the_draft_and_publish_preview_reports_them(client):
    pump, tank, tag, feeds = _setup(client)

    _ok(client.patch("/api/ontology/classes", params={"class_uri": pump}, json={"label": "Pumps"}))
    _ok(client.patch("/api/ontology/classes/attributes", params={"attribute_uri": tag},
                     json={"label": "Tag no.", "required": True}))
    _ok(client.patch("/api/ontology/classes/relations", params={"relation_uri": feeds},
                     json={"inverse_label": "fed by", "single": True}))

    d = _ok(client.get("/api/ontology/describe"))
    pumps = next(c for c in d["classes"] if c["label"] == "Pumps")
    assert pumps["attributes"][0] == {**pumps["attributes"][0], "label": "Tag no.", "required": True}
    assert pumps["relations"][0]["inverse_label"] == "fed by"

    preview = _ok(client.get("/api/ontology/publish/preview"))
    assert preview["has_draft"] and preview["blockers"] == []
    assert {c["kind"] for c in preview["changes"]} == {"class", "attribute", "relation"}


def test_inverse_label_is_only_touched_when_sent(client):
    _, _, _, feeds = _setup(client)
    _ok(client.patch("/api/ontology/classes/relations", params={"relation_uri": feeds},
                     json={"inverse_label": "fed by"}))
    _ok(client.patch("/api/ontology/classes/relations", params={"relation_uri": feeds},
                     json={"label": "pumps into"}))  # no inverse_label key: unchanged
    rel = _ok(client.get("/api/ontology/describe"))["classes"]
    assert [r["inverse_label"] for c in rel for r in c["relations"]] == ["fed by"]

    _ok(client.patch("/api/ontology/classes/relations", params={"relation_uri": feeds},
                     json={"inverse_label": None}))  # explicit null removes it
    rel = _ok(client.get("/api/ontology/describe"))["classes"]
    assert [r["inverse_label"] for c in rel for r in c["relations"]] == [None]


def test_usage_delete_and_deprecate_over_http(client):
    pump, tank, tag, feeds = _setup(client)
    p = _ok(client.post("/api/sites/s1/instances", json={"class_uri": pump, "values": {tag: "P-1"}}))

    u = _ok(client.get("/api/ontology/usage", params={"element_uri": tag}))
    assert u["values"] == 1 and u["can_delete"] is False

    r = client.delete("/api/ontology/elements", params={"element_uri": tag})
    assert r.status_code == 422 and "Deprecate it instead" in r.json()["detail"]

    _ok(client.post("/api/ontology/deprecate", params={"element_uri": tag}))
    _ok(client.post("/api/ontology/publish"))
    r = client.post("/api/sites/s1/instances", json={"class_uri": pump, "values": {tag: "P-2"}})
    assert r.status_code == 422 and "deprecated" in r.json()["violations"][0]

    _ok(client.delete("/api/ontology/elements", params={"element_uri": feeds}))
    assert p["uri"]


def test_publish_blocked_returns_422_with_reason(client):
    pump, _, tag, _ = _setup(client)
    _ok(client.delete("/api/ontology/elements", params={"element_uri": tag}))
    _ok(client.post("/api/sites/s1/instances", json={"class_uri": pump, "values": {tag: "P-1"}}))
    r = client.post("/api/ontology/publish")
    assert r.status_code == 422 and "Cannot publish" in r.json()["detail"]


def test_discard_draft(client):
    _setup(client)
    _ok(client.post("/api/ontology/classes", json={"label": "Scratch"}))
    assert _ok(client.get("/api/ontology/describe"))["draft"] is True
    _ok(client.post("/api/ontology/draft/discard"))
    assert _ok(client.get("/api/ontology/describe"))["draft"] is False


def test_unreachable_store_is_a_clear_503(monkeypatch):
    import httpx
    from fastapi.testclient import TestClient

    from app import main

    def broken():
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(main, "store_factory", lambda: type("S", (), {
        "graph": staticmethod(lambda name: broken()),
        "flush": staticmethod(lambda: None),
        "discard": staticmethod(lambda: None),
        "graph_names": staticmethod(lambda: []),
    })())
    response = TestClient(main.app, raise_server_exceptions=False).get("/api/ontology/classes")
    assert response.status_code == 503
    assert "Fuseki" in response.json()["detail"]
