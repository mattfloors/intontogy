"""Version history of the published ontology and comparison between versions."""

import pytest

from app.ontology import OntologyError, OntologyService


@pytest.fixture
def onto(store_factory):
    return OntologyService(store_factory())


def _three_versions(onto):
    pump = onto.create_class("Pump")
    tag = onto.add_attribute(pump, "Tag", "string")
    assert onto.publish("First model") == 1

    power = onto.add_attribute(pump, "Power", "decimal")
    onto.update_attribute(tag, label="Tag number")
    assert onto.publish() == 2

    onto.delete_element(power)
    tank = onto.create_class("Tank")
    assert onto.publish("Tanks, drop power") == 3
    return pump, tag, power, tank


def test_every_publish_is_recorded_newest_first(onto):
    _three_versions(onto)
    versions = onto.versions()
    assert [v["version"] for v in versions] == [3, 2, 1]
    assert [v["note"] for v in versions] == ["Tanks, drop power", "", "First model"]
    assert all(v["at"] and v["actor"] for v in versions)
    assert (versions[2]["added"], versions[2]["changed"], versions[2]["removed"]) == (2, 0, 0)
    assert (versions[1]["added"], versions[1]["changed"]) == (1, 1)
    assert (versions[0]["added"], versions[0]["removed"]) == (1, 1)


def test_diff_between_neighbouring_versions(onto):
    _, tag, power, _ = _three_versions(onto)
    changes = {c["label"]: c for c in onto.diff_versions(1, 2)}
    assert changes["Power"]["change"] == "added"
    assert changes["Tag number"]["change"] == "changed"
    assert changes["Tag number"]["details"] == ["renamed 'Tag' to 'Tag number'"]
    assert set(changes) == {"Power", "Tag number"}


def test_diff_across_several_versions_nets_out_changes(onto):
    _three_versions(onto)
    changes = {c["label"]: c["change"] for c in onto.diff_versions(1, 3)}
    # Power was added in 2 and removed in 3: it never existed as far as 1 -> 3 is concerned
    assert changes == {"Tag number": "changed", "Tank": "added"}


def test_diff_in_reverse_order_flips_the_direction(onto):
    _three_versions(onto)
    changes = {c["label"]: c["change"] for c in onto.diff_versions(3, 1)}
    assert changes == {"Tag": "changed", "Tank": "removed"}


def test_old_versions_stay_readable_after_later_changes(onto):
    _three_versions(onto)
    onto.create_class("Valve")
    onto.publish()
    assert {c["label"] for c in onto.diff_versions(1, 4)} >= {"Tank", "Valve"}
    assert onto.diff_versions(2, 2) == []


def test_unknown_version_is_an_error(onto):
    _three_versions(onto)
    with pytest.raises(OntologyError):
        onto.diff_versions(1, 99)
    with pytest.raises(OntologyError):
        onto.diff_versions(0, 3)


def test_blocked_publish_records_nothing(onto):
    pump = onto.create_class("Pump")
    onto.publish()
    before = onto.versions()
    with pytest.raises(OntologyError):
        onto.publish()  # empty draft
    assert onto.versions() == before


def test_version_published_before_history_existed_is_still_listed(store_factory):
    from app.namespaces import G_HISTORY

    store = store_factory()
    onto = OntologyService(store)
    onto.create_class("Pump")
    onto.publish()
    store.clear_graph(G_HISTORY)  # as if the version predated the history feature
    versions = onto.versions()
    assert [v["version"] for v in versions] == [1]
    assert "before history" in versions[0]["note"]


def test_api_publish_note_versions_and_diff(monkeypatch, store_factory):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(main, "store_factory", store_factory)
    c = TestClient(main.app)
    pump = c.post("/api/ontology/classes", json={"label": "Pump"}).json()["uri"]
    assert c.post("/api/ontology/publish", json={"note": "Initial"}).json() == {"version": 1}
    c.post("/api/ontology/classes/attributes", params={"class_uri": pump}, json={"label": "Tag", "datatype": "string"})
    assert c.post("/api/ontology/publish").json() == {"version": 2}  # no body at all still works

    versions = c.get("/api/ontology/versions").json()
    assert [(v["version"], v["note"]) for v in versions] == [(2, ""), (1, "Initial")]
    diff = c.get("/api/ontology/versions/diff", params={"older": 1, "newer": 2}).json()
    assert [(d["label"], d["change"]) for d in diff] == [("Tag", "added")]
    assert c.get("/api/ontology/versions/diff", params={"older": 1, "newer": 9}).status_code == 422


# -- restoring an old version ---------------------------------------------------------------------


def test_restore_makes_a_draft_that_publishes_as_a_new_version_with_the_old_content(onto):
    _three_versions(onto)  # v1: Pump(Tag); v2: + Power, Tag number; v3: - Power, + Tank
    onto.restore_version(1)
    preview = onto.preview_publish()
    changes = {c["label"]: c["change"] for c in preview["changes"]}
    assert changes == {"Tag": "changed", "Tank": "removed"} and preview["blockers"] == []

    assert onto.publish() == 4  # numbered from the latest, not from version 1
    assert onto.versions()[0]["note"] == "Restored from version 1"
    assert onto.diff_versions(1, 4) == []  # same content as version 1
    assert [v["version"] for v in onto.versions()] == [4, 3, 2, 1]  # history intact
    assert onto.preview_publish()["has_draft"] is False


def test_restore_refuses_while_a_draft_exists_or_for_the_current_or_unknown_versions(onto):
    _three_versions(onto)
    with pytest.raises(OntologyError, match="already the published"):
        onto.restore_version(3)
    with pytest.raises(OntologyError, match="not available"):
        onto.restore_version(99)
    onto.create_class("Valve")  # starts a draft
    with pytest.raises(OntologyError, match="draft is in progress"):
        onto.restore_version(1)


def test_restore_is_blocked_at_publish_when_data_uses_what_the_old_version_lacks(store_factory):
    from app.instances import InstanceService

    store = store_factory()
    onto, inst = OntologyService(store), InstanceService(store)
    pump = onto.create_class("Pump")
    tag = onto.add_attribute(pump, "Tag", "string")
    onto.publish()  # v1
    power = onto.add_attribute(pump, "Power", "decimal")
    onto.publish()  # v2
    inst.create("s", pump, {tag: "P-1", power: 5})

    onto.restore_version(1)
    preview = onto.preview_publish()
    assert any("Power" in b and "1 value(s)" in b for b in preview["blockers"])
    with pytest.raises(OntologyError, match="Cannot publish"):
        onto.publish()
    onto.discard_draft()
    assert onto.current_version() == 2  # nothing was lost


def test_api_restore(monkeypatch, store_factory):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(main, "store_factory", store_factory)
    c = TestClient(main.app)
    pump = c.post("/api/ontology/classes", json={"label": "Pump"}).json()["uri"]
    c.post("/api/ontology/publish")
    c.post("/api/ontology/classes/attributes", params={"class_uri": pump}, json={"label": "Tag", "datatype": "string"})
    c.post("/api/ontology/publish")
    assert c.post("/api/ontology/versions/restore", params={"version": 1}).status_code == 200
    assert c.post("/api/ontology/versions/restore", params={"version": 1}).status_code == 422  # a draft exists now
    assert c.post("/api/ontology/publish").json() == {"version": 3}
    assert c.get("/api/ontology/versions").json()[0]["note"] == "Restored from version 1"
