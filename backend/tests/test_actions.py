"""Action types: defining them in the ontology and running them as one transaction."""

import pytest

from app.actions import ActionForbidden, ActionService
from app.auth import User
from app.instances import InstanceService, ValidationFailed
from app.namespaces import audit_graph
from app.ontology import OntologyError, OntologyService

SITE = "site-a"
EDITOR = User("erin", frozenset({"data-editor"}))
ADMIN = User("amir", frozenset({"ontology-admin"}))


@pytest.fixture
def world(store_factory):
    store = store_factory()
    onto, inst, acts = OntologyService(store), InstanceService(store), ActionService(store)
    pump = onto.create_class("Pump")
    tag = onto.add_attribute(pump, "Tag", "string")
    status = onto.add_attribute(pump, "Status", "string")
    power = onto.add_attribute(pump, "Power", "decimal")
    area = onto.create_class("Area")
    code = onto.add_attribute(area, "Code", "string")
    located = onto.add_relation(pump, "located at", area, single=True)
    onto.publish()
    w = dict(pump=pump, tag=tag, status=status, power=power, area=area, code=code, located=located)
    w["p1"] = inst.create(SITE, pump, {tag: "P-1", status: "OPERATING"}).uri
    w["a1"] = inst.create(SITE, area, {code: "A-1"}).uri
    return store, onto, inst, acts, w


def replace_pump(w):
    return {
        "parameters": [
            {"id": "old", "label": "Pump to replace", "kind": "instance", "class": w["pump"], "required": True},
            {"id": "newTag", "label": "New tag", "kind": "value", "datatype": "string", "required": True},
            {"id": "area", "label": "Area", "kind": "instance", "class": w["area"], "required": True},
        ],
        "criteria": [{"param": "old", "attribute": w["status"], "operator": "eq", "value": "OPERATING",
                      "message": "Only operating pumps can be replaced"}],
        "rules": [
            {"type": "create_instance", "id": "fresh", "class": w["pump"],
             "set": {w["tag"]: {"param": "newTag"}, w["status"]: {"value": "OPERATING"}}},
            {"type": "create_link", "relation": w["located"], "source": {"rule": "fresh"}, "target": {"param": "area"}},
            {"type": "update_instance", "target": {"param": "old"}, "set": {w["status"]: {"value": "DECOMMISSIONED"}}},
        ],
    }


def published(world, definition, role="data-editor", label="Replace pump"):
    _, onto, _, acts, _ = world
    uri = acts.create(label, definition, "Swap a pump for a new one", role)
    onto.publish("with action")
    return uri


def pumps(inst, w):
    return {r["values"].get(w["tag"]): r["values"].get(w["status"]) for r in inst.list_by_class(SITE, w["pump"])}


# -- definitions ---------------------------------------------------------------------------------


def test_a_valid_action_is_stored_in_the_draft_and_published_with_the_ontology(world):
    _, _, _, acts, w = world
    uri = acts.create("Replace pump", replace_pump(w))
    assert [a["label"] for a in acts.list(draft=True)] == ["Replace pump"]
    assert acts.list(draft=False) == []  # not runnable until published
    with pytest.raises(ValidationFailed):
        acts.run(SITE, uri, {}, EDITOR)
    world[1].publish()
    assert [a["label"] for a in acts.list(draft=False)] == ["Replace pump"]


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d, w: d["rules"][0].update({"class": "urn:nope"}), "unknown class"),
        (lambda d, w: d["rules"][0]["set"].update({w["power"]: {"param": "newTag"}}), "is string but 'Power' is decimal"),
        (lambda d, w: d["rules"][1].update({"source": {"rule": "later"}}), "not created by an earlier rule"),
        (lambda d, w: d["rules"][1].update({"relation": w["tag"]}), "unknown relation"),
        (lambda d, w: d["rules"][1].update({"target": {"param": "old"}}), "not an instance of the relation's target class"),
        (lambda d, w: d["parameters"].append(d["parameters"][0]), "used twice"),
        (lambda d, w: d["criteria"][0].update({"operator": "gt"}), "needs a number or a date"),
        (lambda d, w: d["criteria"][0].update({"message": ""}), "a message is required"),
        (lambda d, w: d.update({"rules": []}), "at least one rule"),
    ],
)
def test_invalid_definitions_are_refused_with_a_reason(world, mutate, message):
    _, _, _, acts, w = world
    definition = replace_pump(w)
    mutate(definition, w)
    with pytest.raises(OntologyError, match=message):
        acts.create("Broken", definition)


def test_role_and_name_are_checked(world):
    _, _, _, acts, w = world
    with pytest.raises(OntologyError, match="role"):
        acts.create("X", replace_pump(w), required_role="viewer")
    with pytest.raises(OntologyError, match="name"):
        acts.create("  ", replace_pump(w))


def test_update_and_delete_work_on_the_draft(world):
    _, _, _, acts, w = world
    uri = acts.create("Replace pump", replace_pump(w))
    acts.update(uri, label="Swap pump", description="d", required_role="ontology-admin")
    info = acts.get(uri, draft=True)
    assert (info["label"], info["description"], info["required_role"]) == ("Swap pump", "d", "ontology-admin")
    with pytest.raises(OntologyError):
        acts.update(uri, definition={"rules": []})
    acts.delete(uri)
    assert acts.list() == []


# -- running -------------------------------------------------------------------------------------


def test_running_applies_every_rule_and_audits_it(world):
    _, _, inst, acts, w = world
    uri = published(world, replace_pump(w))
    result = acts.run(SITE, uri, {"old": w["p1"], "newTag": "P-2", "area": w["a1"]}, EDITOR)
    assert result["committed"] and len(result["effects"]) == 3
    assert pumps(inst, w) == {"P-1": "DECOMMISSIONED", "P-2": "OPERATING"}
    new = next(r for r in inst.list_by_class(SITE, w["pump"]) if r["values"][w["tag"]] == "P-2")
    assert [r["other"] for r in inst.relations_of(SITE, new["uri"])] == [w["a1"]]
    events = [e for e in inst.history(SITE, w["p1"]) if e["action"] == "action"]
    assert events and events[0]["detail"]["label"] == "Replace pump" and events[0]["actor"]


def test_preview_shows_the_effects_and_changes_nothing(world):
    store, _, inst, acts, w = world
    uri = published(world, replace_pump(w))
    audit_size = len(store.graph(audit_graph(SITE)))
    result = acts.run(SITE, uri, {"old": w["p1"], "newTag": "P-2", "area": w["a1"]}, EDITOR, commit=False)
    assert result["committed"] is False and len(result["effects"]) == 3
    assert pumps(inst, w) == {"P-1": "OPERATING"}
    assert inst.relations_of(SITE, w["a1"]) == []
    assert len(store.graph(audit_graph(SITE))) == audit_size


def test_criteria_block_the_action_with_their_message(world):
    _, _, inst, acts, w = world
    uri = published(world, replace_pump(w))
    acts.run(SITE, uri, {"old": w["p1"], "newTag": "P-2", "area": w["a1"]}, EDITOR)  # now decommissioned
    with pytest.raises(ValidationFailed, match="Only operating pumps"):
        acts.run(SITE, uri, {"old": w["p1"], "newTag": "P-3", "area": w["a1"]}, EDITOR)
    assert set(pumps(inst, w)) == {"P-1", "P-2"}


def test_parameters_are_checked(world):
    _, _, _, acts, w = world
    uri = published(world, replace_pump(w))
    with pytest.raises(ValidationFailed) as e:
        acts.run(SITE, uri, {"old": w["a1"], "area": "urn:missing", "extra": 1}, EDITOR)
    text = "; ".join(e.value.violations)
    assert "New tag: a value is required" in text
    assert "Pump to replace: choose an existing Pump" in text
    assert "Area: choose an existing Area" in text
    assert "Unknown parameter 'extra'" in text


def test_a_failing_rule_undoes_the_whole_action(world):
    store, _, inst, acts, w = world
    definition = {
        "parameters": [{"id": "tag", "label": "Tag", "kind": "value", "datatype": "string", "required": True}],
        "rules": [
            {"type": "create_instance", "id": "fresh", "class": w["pump"], "set": {w["tag"]: {"param": "tag"}}},
            {"type": "update_instance", "target": {"rule": "fresh"}, "set": {w["power"]: {"value": "lots"}}},
        ],
    }
    uri = published(world, definition, label="Doomed")
    audit_size = len(store.graph(audit_graph(SITE)))
    with pytest.raises(ValidationFailed, match="Rule 2"):
        acts.run(SITE, uri, {"tag": "P-9"}, EDITOR)
    assert pumps(inst, w) == {"P-1": "OPERATING"}  # the instance created by rule 1 is gone again
    assert len(store.graph(audit_graph(SITE))) == audit_size


def test_delete_instance_and_unlink_rules(world):
    _, _, inst, acts, w = world
    inst.link(SITE, w["p1"], w["located"], w["a1"])
    definition = {
        "parameters": [{"id": "pump", "label": "Pump", "kind": "instance", "class": w["pump"], "required": True}],
        "rules": [{"type": "delete_instance", "target": {"param": "pump"}}],
    }
    uri = published(world, definition, label="Scrap pump")
    result = acts.run(SITE, uri, {"pump": w["p1"]}, EDITOR)
    assert "Deleted P-1" in result["effects"][0]
    assert pumps(inst, w) == {} and inst.relations_of(SITE, w["a1"]) == []


def test_roles_decide_who_may_run_an_action(world):
    _, _, _, acts, w = world
    uri = published(world, replace_pump(w), role="ontology-admin")
    args = {"old": w["p1"], "newTag": "P-2", "area": w["a1"]}
    with pytest.raises(ActionForbidden, match="ontology-admin"):
        acts.run(SITE, uri, args, EDITOR)
    assert acts.run(SITE, uri, args, ADMIN)["committed"]


def test_deprecated_actions_cannot_run(world):
    _, onto, _, acts, w = world
    uri = published(world, replace_pump(w))
    acts.update(uri, deprecated=True)
    onto.publish()
    with pytest.raises(ValidationFailed, match="deprecated"):
        acts.run(SITE, uri, {"old": w["p1"], "newTag": "P-2", "area": w["a1"]}, EDITOR)


# -- impact on the ontology ----------------------------------------------------------------------


def test_elements_used_by_an_action_cannot_be_deleted(world):
    _, onto, _, acts, w = world
    acts.create("Replace pump", replace_pump(w))
    usage = onto.usage(w["status"])
    assert usage["actions"] == ["Replace pump"] and not usage["can_delete"]
    with pytest.raises(OntologyError, match="action type"):
        onto.delete_element(w["status"])
    with pytest.raises(OntologyError, match="action type"):
        onto.delete_element(w["area"])


def test_publish_is_blocked_when_a_change_breaks_an_action(world):
    _, onto, _, acts, w = world
    definition = {
        "parameters": [{"id": "kw", "label": "Power", "kind": "value", "datatype": "decimal", "required": True},
                       {"id": "pump", "label": "Pump", "kind": "instance", "class": w["pump"], "required": True}],
        "rules": [{"type": "update_instance", "target": {"param": "pump"}, "set": {w["power"]: {"param": "kw"}}}],
    }
    published(world, definition, label="Set power")
    onto.update_attribute(w["power"], datatype="integer")  # no values stored yet, so this edit is allowed
    preview = onto.preview_publish()
    assert any("Set power" in b and "no longer valid" in b for b in preview["blockers"])
    with pytest.raises(OntologyError, match="no longer valid"):
        onto.publish()


def test_actions_show_up_in_the_version_history(world):
    _, onto, _, acts, w = world
    uri = published(world, replace_pump(w))
    first = onto.diff_versions(1, 2)
    assert [(c["kind"], c["label"], c["change"]) for c in first] == [("action", "Replace pump", "added")]
    acts.update(uri, definition={**replace_pump(w), "criteria": []})
    onto.publish()
    assert onto.diff_versions(2, 3)[0]["details"] == ["definition changed"]


# -- API -----------------------------------------------------------------------------------------


def test_api_flow_and_permissions(monkeypatch, store_factory):
    import time

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi.testclient import TestClient

    from app import auth, main

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def hdr(*roles):
        t = jwt.encode({"iss": "i", "aud": "a", "exp": int(time.time()) + 600, "preferred_username": "u",
                        "realm_access": {"roles": list(roles)}}, key, algorithm="RS256", headers={"kid": "k"})
        return {"Authorization": f"Bearer {t}"}

    monkeypatch.setattr(main, "store_factory", store_factory)
    auth.configure(auth.OidcVerifier("i", "a", lambda t: key.public_key()))
    try:
        c = TestClient(main.app)
        admin, editor, viewer = hdr("ontology-admin"), hdr("data-editor"), hdr("viewer")
        pump = c.post("/api/ontology/classes", json={"label": "Pump"}, headers=admin).json()["uri"]
        tag = c.post("/api/ontology/classes/attributes", params={"class_uri": pump},
                     json={"label": "Tag", "datatype": "string"}, headers=admin).json()["uri"]
        definition = {
            "parameters": [{"id": "t", "label": "Tag", "kind": "value", "datatype": "string", "required": True}],
            "rules": [{"type": "create_instance", "id": "n", "class": pump, "set": {tag: {"param": "t"}}}],
        }
        body = {"label": "Add pump", "definition": definition}
        assert c.post("/api/ontology/actions", json=body, headers=editor).status_code == 403
        bad = c.post("/api/ontology/actions", json={**body, "definition": {"rules": []}}, headers=admin)
        assert bad.status_code == 422 and "at least one rule" in bad.json()["detail"]
        uri = c.post("/api/ontology/actions", json=body, headers=admin).json()["uri"]
        c.post("/api/ontology/publish", headers=admin)
        assert [a["label"] for a in c.get("/api/ontology/actions", params={"draft": "false"}, headers=viewer).json()] == ["Add pump"]

        run = f"/api/sites/{SITE}/actions/run"
        args = {"parameters": {"t": "P-1"}}
        assert c.post(run, params={"action_uri": uri}, json=args, headers=viewer).status_code == 403
        preview = c.post(run, params={"action_uri": uri, "commit": "false"}, json=args, headers=editor).json()
        assert preview["committed"] is False
        assert c.get(f"/api/sites/{SITE}/instances", params={"class_uri": pump}, headers=viewer).json() == []
        assert c.post(run, params={"action_uri": uri}, json=args, headers=editor).json()["committed"] is True
        assert len(c.get(f"/api/sites/{SITE}/instances", params={"class_uri": pump}, headers=viewer).json()) == 1
        missing = c.post(run, params={"action_uri": uri}, json={"parameters": {}}, headers=editor)
        assert missing.status_code == 422 and "a value is required" in missing.json()["violations"][0]
    finally:
        auth.configure(None)


# -- copying and moving links --------------------------------------------------------------------


@pytest.fixture
def linked(world):
    store, onto, inst, acts, w = world
    w["since"] = onto.add_relation_attribute(w["located"], "Since", "date")
    order = onto.create_class("Work order")
    w["order"] = order
    w["wo_tag"] = onto.add_attribute(order, "Number", "string")
    w["concerns"] = onto.add_relation(order, "concerns", w["pump"])
    onto.publish()
    w["p2"] = inst.create(SITE, w["pump"], {w["tag"]: "P-2", w["status"]: "OPERATING"}).uri
    inst.link(SITE, w["p1"], w["located"], w["a1"], {w["since"]: "2020-05-01"})
    w["wo1"] = inst.create(SITE, order, {w["wo_tag"]: "WO-1"}).uri
    inst.link(SITE, w["wo1"], w["concerns"], w["p1"])
    return world


def handover(w, relation, direction, mode):
    return {
        "parameters": [
            {"id": "old", "label": "Old", "kind": "instance", "class": w["pump"], "required": True},
            {"id": "new", "label": "New", "kind": "instance", "class": w["pump"], "required": True},
        ],
        "rules": [{"type": "copy_links", "relation": relation, "direction": direction, "mode": mode,
                   "from": {"param": "old"}, "to": {"param": "new"}}],
    }


def test_move_outgoing_links_carries_the_link_attributes(linked):
    _, _, inst, acts, w = linked
    uri = published(linked, handover(w, w["located"], "out", "move"), label="Move location")
    result = acts.run(SITE, uri, {"old": w["p1"], "new": w["p2"]}, EDITOR)
    assert result["effects"] == ["Moved 1 'located at' link(s) from P-1 to P-2"]
    assert inst.relations_of(SITE, w["p1"]) == [r for r in inst.relations_of(SITE, w["p1"]) if r["direction"] == "in"]
    moved = next(r for r in inst.relations_of(SITE, w["p2"]) if r["label"] == "located at")
    assert moved["other"] == w["a1"] and list(moved["values"].values()) == ["2020-05-01"]


def test_copy_keeps_the_original_links(linked):
    _, _, inst, acts, w = linked
    uri = published(linked, handover(w, w["located"], "out", "copy"), label="Copy location")
    acts.run(SITE, uri, {"old": w["p1"], "new": w["p2"]}, EDITOR)
    for pump in (w["p1"], w["p2"]):
        assert [r["other"] for r in inst.relations_of(SITE, pump) if r["label"] == "located at"] == [w["a1"]]


def test_move_incoming_links_re_points_the_work_orders(linked):
    _, _, inst, acts, w = linked
    uri = published(linked, handover(w, w["concerns"], "in", "move"), label="Move orders")
    acts.run(SITE, uri, {"old": w["p1"], "new": w["p2"]}, EDITOR)
    assert [r["other"] for r in inst.relations_of(SITE, w["wo1"]) if r["label"] == "concerns"] == [w["p2"]]


def test_links_the_destination_already_has_are_not_duplicated(linked):
    _, _, inst, acts, w = linked
    inst.link(SITE, w["p2"], w["located"], w["a1"])
    uri = published(linked, handover(w, w["located"], "out", "move"), label="Move location")
    acts.run(SITE, uri, {"old": w["p1"], "new": w["p2"]}, EDITOR)
    assert [r["other"] for r in inst.relations_of(SITE, w["p2"]) if r["label"] == "located at"] == [w["a1"]]
    assert [r for r in inst.relations_of(SITE, w["p1"]) if r["label"] == "located at"] == []


def test_a_failing_move_undoes_the_steps_before_it(linked):
    _, _, inst, acts, w = linked
    a2 = inst.create(SITE, w["area"], {w["code"]: "A-2"}).uri
    inst.link(SITE, w["p2"], w["located"], a2)  # 'located at' is single: p2 cannot also take a1
    definition = handover(w, w["located"], "out", "move")
    definition["rules"].insert(0, {"type": "update_instance", "target": {"param": "old"},
                                   "set": {w["status"]: {"value": "DECOMMISSIONED"}}})
    uri = published(linked, definition, label="Doomed move")
    with pytest.raises(ValidationFailed, match="Rule 2"):
        acts.run(SITE, uri, {"old": w["p1"], "new": w["p2"]}, EDITOR)
    assert pumps(inst, w)["P-1"] == "OPERATING"  # step 1 undone as well
    assert [r["other"] for r in inst.relations_of(SITE, w["p1"]) if r["label"] == "located at"] == [w["a1"]]


def test_preview_of_a_move_changes_nothing(linked):
    _, _, inst, acts, w = linked
    uri = published(linked, handover(w, w["located"], "out", "move"), label="Move location")
    result = acts.run(SITE, uri, {"old": w["p1"], "new": w["p2"]}, EDITOR, commit=False)
    assert "Moved 1" in result["effects"][0]
    assert [r["other"] for r in inst.relations_of(SITE, w["p1"]) if r["label"] == "located at"] == [w["a1"]]
    assert [r for r in inst.relations_of(SITE, w["p2"]) if r["label"] == "located at"] == []


def test_same_instance_is_refused(linked):
    _, _, _, acts, w = linked
    uri = published(linked, handover(w, w["located"], "out", "move"), label="Move location")
    with pytest.raises(ValidationFailed, match="same instance"):
        acts.run(SITE, uri, {"old": w["p1"], "new": w["p1"]}, EDITOR)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d, w: d["rules"][0].update({"direction": "sideways"}), "direction"),
        (lambda d, w: d["rules"][0].update({"mode": "teleport"}), "mode"),
        (lambda d, w: d["rules"][0].update({"relation": w["tag"]}), "unknown relation"),
        (lambda d, w: d["rules"][0].update({"relation": w["concerns"]}), "cannot start from"),  # a work order relation
        (lambda d, w: d["rules"][0].update({"direction": "in"}), "not of the relation's target class"),
    ],
)
def test_copy_links_definitions_are_validated(linked, mutate, message):
    _, _, _, acts, w = linked
    definition = handover(w, w["located"], "out", "move")
    mutate(definition, w)
    with pytest.raises(OntologyError, match=message):
        acts.create("Broken", definition)


def test_relations_used_by_copy_links_cannot_be_deleted(linked):
    _, onto, _, acts, w = linked
    acts.create("Move location", handover(w, w["located"], "out", "move"))
    with pytest.raises(OntologyError, match="action type"):
        onto.delete_element(w["located"])
