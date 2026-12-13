"""Editing and deleting instances and links, and the audit trail that records them."""

import pytest

from app.instances import InstanceService, ValidationFailed
from app.ontology import OntologyService

SITE = "site-a"


@pytest.fixture
def world(store_factory):
    store = store_factory()
    onto, inst = OntologyService(store), InstanceService(store)
    pump = onto.create_class("Pump")
    tank = onto.create_class("Tank")
    tag = onto.add_attribute(pump, "Tag", "string", required=True)
    power = onto.add_attribute(pump, "Power", "decimal")
    feeds = onto.add_relation(pump, "feeds", tank, inverse_label="fed by")
    since = onto.add_relation_attribute(feeds, "Since", "date")
    onto.publish()
    p = inst.create(SITE, pump, {tag: "P-1", power: 5}).uri
    t = inst.create(SITE, tank, {}).uri
    return onto, inst, dict(pump=pump, tank=tank, tag=tag, power=power, feeds=feeds, since=since, p=p, t=t)


def _value(inst, w, attr):
    row = next(r for r in inst.list_by_class(SITE, w["pump"]) if r["uri"] == w["p"])
    return row["values"].get(attr)


def test_update_changes_and_clears_values(world):
    _, inst, w = world
    inst.update(SITE, w["p"], {w["tag"]: "P-2", w["power"]: None})
    assert _value(inst, w, w["tag"]) == "P-2"
    assert _value(inst, w, w["power"]) is None


def test_update_wrong_type_is_rejected_and_nothing_changes(world):
    _, inst, w = world
    with pytest.raises(ValidationFailed):
        inst.update(SITE, w["p"], {w["power"]: "lots"})
    assert _value(inst, w, w["power"]) == 5


def test_update_clearing_a_required_value_warns_but_saves(world):
    _, inst, w = world
    warnings = inst.update(SITE, w["p"], {w["tag"]: None})
    assert len(warnings) == 1
    assert _value(inst, w, w["tag"]) is None


def test_update_rejects_unknown_attribute_and_unknown_instance(world):
    _, inst, w = world
    with pytest.raises(ValidationFailed):
        inst.update(SITE, w["p"], {"urn:nope": "x"})
    with pytest.raises(ValidationFailed):
        inst.update(SITE, "urn:missing", {w["tag"]: "x"})


def test_update_keeps_links(world):
    _, inst, w = world
    inst.link(SITE, w["p"], w["feeds"], w["t"])
    inst.update(SITE, w["p"], {w["tag"]: "P-9"})
    assert [r["other"] for r in inst.relations_of(SITE, w["p"])] == [w["t"]]


def test_unlink_removes_the_link_and_its_hidden_node(world):
    _, inst, w = world
    inst.link(SITE, w["p"], w["feeds"], w["t"], {w["since"]: "2020-01-01"})
    inst.unlink(SITE, w["p"], w["feeds"], w["t"])
    assert inst.relations_of(SITE, w["p"]) == []
    assert inst.relations_of(SITE, w["t"]) == []
    # the link can be created again (the hidden node did not stay behind)
    inst.link(SITE, w["p"], w["feeds"], w["t"])
    with pytest.raises(ValidationFailed):
        inst.unlink(SITE, w["t"], w["feeds"], w["p"])


def test_impact_counts_links_in_both_directions(world):
    _, inst, w = world
    inst.link(SITE, w["p"], w["feeds"], w["t"], {w["since"]: "2020-01-01"})
    assert inst.impact(SITE, w["p"]) == {"outgoing": 1, "incoming": 0}
    assert inst.impact(SITE, w["t"]) == {"outgoing": 0, "incoming": 1}


def test_delete_removes_instance_and_all_its_links(world):
    _, inst, w = world
    inst.link(SITE, w["p"], w["feeds"], w["t"], {w["since"]: "2020-01-01"})
    assert inst.delete(SITE, w["t"]) == {"outgoing": 0, "incoming": 1}
    assert inst.list_by_class(SITE, w["tank"]) == []
    assert inst.relations_of(SITE, w["p"]) == []
    # the pump itself is untouched
    assert _value(inst, w, w["tag"]) == "P-1"
    with pytest.raises(ValidationFailed):
        inst.delete(SITE, w["t"])


def test_audit_trail_records_every_change(world):
    _, inst, w = world
    inst.update(SITE, w["p"], {w["tag"]: "P-2"})
    inst.link(SITE, w["p"], w["feeds"], w["t"])
    inst.unlink(SITE, w["p"], w["feeds"], w["t"])
    inst.delete(SITE, w["p"])

    events = inst.history(SITE, w["p"])
    assert [e["action"] for e in events] == ["delete", "unlink", "link", "update", "create"]
    update = events[3]
    assert update["detail"]["changes"][w["tag"]] == ["P-1", "P-2"]
    assert update["actor"] == "anonymous"
    # deleted instances keep their history, including what they held
    assert events[0]["detail"]["values"][w["tag"]] == "P-2"


def test_history_of_the_other_end_includes_links(world):
    _, inst, w = world
    inst.link(SITE, w["p"], w["feeds"], w["t"])
    assert [e["action"] for e in inst.history(SITE, w["t"])] == ["link", "create"]


def test_noop_update_writes_no_event(world):
    _, inst, w = world
    inst.update(SITE, w["p"], {w["tag"]: "P-1"})
    assert [e["action"] for e in inst.history(SITE, w["p"])] == ["create"]


def test_rejected_changes_leave_no_audit_event(world):
    _, inst, w = world
    with pytest.raises(ValidationFailed):
        inst.update(SITE, w["p"], {w["power"]: "lots"})
    assert [e["action"] for e in inst.history(SITE, w["p"])] == ["create"]


def test_audit_events_do_not_count_as_ontology_usage(world):
    onto, inst, w = world
    inst.update(SITE, w["p"], {w["tag"]: "P-2"})  # writes an audit event that mentions the old value
    assert onto.usage(w["tag"])["values"] == 1
    inst.delete(SITE, w["p"])
    assert onto.usage(w["tag"])["values"] == 0  # history keeps the data, usage does not see it


def test_api_edit_delete_and_history(monkeypatch, store_factory):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(main, "store_factory", store_factory)
    c = TestClient(main.app)
    pump = c.post("/api/ontology/classes", json={"label": "Pump"}).json()["uri"]
    tag = c.post("/api/ontology/classes/attributes", params={"class_uri": pump},
                 json={"label": "Tag", "datatype": "string"}).json()["uri"]
    c.post("/api/ontology/publish")
    uri = c.post(f"/api/sites/{SITE}/instances", json={"class_uri": pump, "values": {tag: "P-1"}}).json()["uri"]

    r = c.patch(f"/api/sites/{SITE}/instances", params={"instance": uri}, json={"values": {tag: "P-2"}})
    assert r.status_code == 200 and r.json()["warnings"] == []
    bad = c.patch(f"/api/sites/{SITE}/instances", params={"instance": uri}, json={"values": {"urn:x": 1}})
    assert bad.status_code == 422

    assert c.get(f"/api/sites/{SITE}/instances/impact", params={"instance": uri}).json() == {"outgoing": 0, "incoming": 0}
    history = c.get(f"/api/sites/{SITE}/history", params={"instance": uri}).json()
    assert [e["action"] for e in history] == ["update", "create"]

    assert c.delete(f"/api/sites/{SITE}/instances", params={"instance": uri}).status_code == 200
    assert c.get(f"/api/sites/{SITE}/instances", params={"class_uri": pump}).json() == []
    assert c.delete(f"/api/sites/{SITE}/instances", params={"instance": uri}).status_code == 422


# -- identifier attribute ------------------------------------------------------------------------


def test_identifier_defaults_to_the_first_attribute_and_can_be_chosen(store_factory):
    store = store_factory()
    onto, inst = OntologyService(store), InstanceService(store)
    pump = onto.create_class("Pump")
    tag = onto.add_attribute(pump, "Tag", "string")
    serial = onto.add_attribute(pump, "Serial", "string")
    onto.publish()
    assert onto.identifier_attribute(pump).uri == tag  # nothing chosen yet: the first one

    onto.update_attribute(serial, identifier=True)
    onto.publish()
    assert onto.identifier_attribute(pump).uri == serial
    uri = inst.create(SITE, pump, {tag: "P-1", serial: "SN-9"}).uri
    row = next(r for r in inst.list_by_class(SITE, pump) if r["uri"] == uri)
    assert row["label"] == "SN-9"

    onto.update_attribute(tag, identifier=True)  # only one per class: this replaces the other
    flagged = [a["label"] for a in onto.describe()["classes"][0]["attributes"] if a["identifier"]]
    assert flagged == ["Tag"]
    onto.publish()
    assert onto.identifier_attribute(pump).uri == tag
    assert next(r for r in inst.list_by_class(SITE, pump))["label"] == "P-1"


def test_a_subclass_inherits_the_identifier_unless_it_flags_its_own(store_factory):
    store = store_factory()
    onto = OntologyService(store)
    base = onto.create_class("Asset")
    code = onto.add_attribute(base, "Code", "string")
    onto.add_attribute(base, "Name", "string")
    sub = onto.create_class("Pump", parent=base)
    own = onto.add_attribute(sub, "Tag", "string")
    onto.update_attribute(code, identifier=True)
    onto.publish()
    assert onto.identifier_attribute(sub).uri == code
    onto.update_attribute(own, identifier=True)
    onto.publish()
    assert onto.identifier_attribute(sub).uri == own and onto.identifier_attribute(base).uri == code


def test_an_unlabelled_instance_falls_back_to_the_end_of_its_id(store_factory):
    store = store_factory()
    onto, inst = OntologyService(store), InstanceService(store)
    pump = onto.create_class("Pump")
    onto.add_attribute(pump, "Tag", "string")
    onto.publish()
    uri = inst.create(SITE, pump, {}).uri
    assert inst.list_by_class(SITE, pump)[0]["label"] == uri[-8:]


def test_changing_the_identifier_shows_in_the_version_diff(store_factory):
    store = store_factory()
    onto = OntologyService(store)
    pump = onto.create_class("Pump")
    onto.add_attribute(pump, "Tag", "string")
    serial = onto.add_attribute(pump, "Serial", "string")
    onto.publish()
    onto.update_attribute(serial, identifier=True)
    onto.publish()
    assert onto.diff_versions(1, 2)[0]["details"] == ["identifier: False -> True"]
