"""First vertical slice: class + attribute -> publish -> instance -> listed."""

import pytest

from app.instances import InstanceService, ValidationFailed
from app.ontology import OntologyError, OntologyService
from app.store import MemoryStore

SITE = "site-a"


@pytest.fixture
def services(store_factory):
    store = store_factory()
    return OntologyService(store), InstanceService(store)


def _pump_class(onto):
    cls = onto.create_class("Pump")
    tag = onto.add_attribute(cls, "Tag", "string", required=True)
    power = onto.add_attribute(cls, "Power", "decimal")
    return cls, tag, power


def test_publish_and_create_instance(services):
    onto, inst = services
    cls, tag, _ = _pump_class(onto)
    assert onto.publish() == 1

    result = inst.create(SITE, cls, {tag: "P-101"})
    assert result.warnings == []

    rows = inst.list_by_class(SITE, cls)
    assert len(rows) == 1
    assert rows[0]["values"][tag] == "P-101"


def test_unpublished_class_is_unknown(services):
    onto, inst = services
    cls = onto.create_class("Pump")  # still in draft
    with pytest.raises(OntologyError):
        inst.create(SITE, cls, {})


def test_missing_required_warns_but_saves(services):
    onto, inst = services
    cls, _, power = _pump_class(onto)
    onto.publish()

    result = inst.create(SITE, cls, {power: 12.5})
    assert len(result.warnings) == 1
    assert len(inst.list_by_class(SITE, cls)) == 1


def test_wrong_datatype_blocks_saving(services):
    onto, inst = services
    cls, tag, power = _pump_class(onto)
    onto.publish()

    with pytest.raises(ValidationFailed):
        inst.create(SITE, cls, {tag: "P-102", power: "not a number"})
    assert inst.list_by_class(SITE, cls) == []


def test_subclass_inherits_attributes_and_is_listed_under_parent(services):
    onto, inst = services
    pump, tag, _ = _pump_class(onto)
    centrifugal = onto.create_class("Centrifugal pump", parent=pump)
    onto.publish()

    inst.create(SITE, centrifugal, {tag: "P-201"})
    assert len(inst.list_by_class(SITE, pump)) == 1


def test_publish_increments_version_and_empty_draft_is_rejected(services):
    onto, _ = services
    with pytest.raises(OntologyError):
        onto.publish()
    onto.create_class("A")
    assert onto.publish() == 1
    onto.create_class("B")
    assert onto.publish() == 2
    assert {c.label for c in onto.list_classes()} == {"A", "B"}


# -- relations ---------------------------------------------------------------


def _plant(onto):
    pump = onto.create_class("Pump")
    tank = onto.create_class("Tank")
    tag = onto.add_attribute(pump, "Tag", "string")
    onto.add_attribute(tank, "Tag", "string")
    return pump, tank, tag


def test_link_instances_and_read_both_directions(services):
    onto, inst = services
    pump, tank, tag = _plant(onto)
    feeds = onto.add_relation(pump, "feeds", tank, inverse_label="fed by")
    onto.publish()

    p = inst.create(SITE, pump, {tag: "P-101"}).uri
    t = inst.create(SITE, tank, {}).uri
    inst.link(SITE, p, feeds, t)

    out = inst.relations_of(SITE, p)
    assert [(r["label"], r["direction"], r["other"]) for r in out] == [("feeds", "out", t)]
    back = inst.relations_of(SITE, t)
    assert [(r["label"], r["direction"], r["other"]) for r in back] == [("fed by", "in", p)]


def test_link_rejects_wrong_target_class(services):
    onto, inst = services
    pump, tank, _ = _plant(onto)
    feeds = onto.add_relation(pump, "feeds", tank)
    onto.publish()

    p1 = inst.create(SITE, pump, {}).uri
    p2 = inst.create(SITE, pump, {}).uri
    with pytest.raises(ValidationFailed):
        inst.link(SITE, p1, feeds, p2)


def test_link_rejects_wrong_source_class(services):
    onto, inst = services
    pump, tank, _ = _plant(onto)
    feeds = onto.add_relation(pump, "feeds", tank)
    onto.publish()

    t1 = inst.create(SITE, tank, {}).uri
    t2 = inst.create(SITE, tank, {}).uri
    with pytest.raises(ValidationFailed):
        inst.link(SITE, t1, feeds, t2)


def test_subclass_instances_satisfy_relation_range_and_domain(services):
    onto, inst = services
    pump, tank, _ = _plant(onto)
    centrifugal = onto.create_class("Centrifugal pump", parent=pump)
    feeds = onto.add_relation(pump, "feeds", tank)
    onto.publish()

    p = inst.create(SITE, centrifugal, {}).uri
    t = inst.create(SITE, tank, {}).uri
    inst.link(SITE, p, feeds, t)
    assert len(inst.relations_of(SITE, p)) == 1


def test_single_valued_relation_blocks_second_link(services):
    onto, inst = services
    pump, tank, _ = _plant(onto)
    feeds = onto.add_relation(pump, "feeds", tank, single=True)
    onto.publish()

    p = inst.create(SITE, pump, {}).uri
    t1 = inst.create(SITE, tank, {}).uri
    t2 = inst.create(SITE, tank, {}).uri
    inst.link(SITE, p, feeds, t1)
    with pytest.raises(ValidationFailed):
        inst.link(SITE, p, feeds, t2)
    assert len(inst.relations_of(SITE, p)) == 1


def test_relations_are_listed_with_inheritance_and_not_mixed_with_attributes(services):
    onto, _ = services
    pump, tank, _ = _plant(onto)
    sub = onto.create_class("Centrifugal pump", parent=pump)
    onto.add_relation(pump, "feeds", tank)
    onto.publish()

    assert [r.label for r in onto.list_relations(sub)] == ["feeds"]
    assert [a.label for a in onto.list_attributes(sub)] == ["Tag"]


def test_unknown_classes_are_rejected_for_relations(services):
    onto, _ = services
    pump, _, _ = _plant(onto)
    with pytest.raises(OntologyError):
        onto.add_relation(pump, "feeds", "https://easy.example/id/nope")


# -- draft view ----------------------------------------------------------------


def test_describe_draft_shows_own_members_only_and_flags_draft(services):
    onto, _ = services
    pump, tank, _ = _plant(onto)
    sub = onto.create_class("Centrifugal pump", parent=pump)
    onto.add_relation(pump, "feeds", tank, inverse_label="fed by")

    view = onto.describe(draft=True)
    assert view["draft"] is True
    by_label = {c["label"]: c for c in view["classes"]}
    assert [a["label"] for a in by_label["Pump"]["attributes"]] == ["Tag"]
    assert [r["label"] for r in by_label["Pump"]["relations"]] == ["feeds"]
    assert by_label["Pump"]["relations"][0]["inverse_label"] == "fed by"
    assert by_label["Centrifugal pump"]["attributes"] == []  # inherited, not repeated
    assert by_label["Centrifugal pump"]["parent"] == pump
    assert sub == by_label["Centrifugal pump"]["uri"]


def test_describe_falls_back_to_published_when_no_draft(services):
    onto, _ = services
    _plant(onto)
    onto.publish()
    view = onto.describe(draft=True)
    assert view["draft"] is False
    assert {c["label"] for c in view["classes"]} == {"Pump", "Tank"}


# -- relation attributes -------------------------------------------------------


def _installed_at(onto):
    pump = onto.create_class("Pump")
    loc = onto.create_class("Location")
    rel = onto.add_relation(pump, "installed at", loc)
    since = onto.add_relation_attribute(rel, "Since", "date", required=True)
    note = onto.add_relation_attribute(rel, "Note", "string")
    return pump, loc, rel, since, note


def test_link_with_attributes_is_stored_and_read_back(services):
    onto, inst = services
    pump, loc, rel, since, note = _installed_at(onto)
    onto.publish()
    p = inst.create(SITE, pump, {}).uri
    l = inst.create(SITE, loc, {}).uri

    warnings = inst.link(SITE, p, rel, l, {since: "2024-03-01", note: "after overhaul"})
    assert warnings == []
    (r,) = inst.relations_of(SITE, p)
    assert r["other"] == l
    assert r["values"] == {"Since": "2024-03-01", "Note": "after overhaul"}


def test_wrong_attribute_type_blocks_link_and_leaves_no_trace(services):
    onto, inst = services
    pump, loc, rel, since, _ = _installed_at(onto)
    onto.publish()
    p = inst.create(SITE, pump, {}).uri
    l = inst.create(SITE, loc, {}).uri

    with pytest.raises(ValidationFailed):
        inst.link(SITE, p, rel, l, {since: "not a date"})
    assert inst.relations_of(SITE, p) == []
    inst.link(SITE, p, rel, l, {since: "2024-03-01"})  # still possible afterwards


def test_missing_required_relation_attribute_warns_but_links(services):
    onto, inst = services
    pump, loc, rel, _, note = _installed_at(onto)
    onto.publish()
    p = inst.create(SITE, pump, {}).uri
    l = inst.create(SITE, loc, {}).uri

    warnings = inst.link(SITE, p, rel, l, {note: "x"})
    assert len(warnings) == 1
    assert len(inst.relations_of(SITE, p)) == 1


def test_duplicate_link_is_rejected(services):
    onto, inst = services
    pump, loc, rel, since, _ = _installed_at(onto)
    onto.publish()
    p = inst.create(SITE, pump, {}).uri
    l = inst.create(SITE, loc, {}).uri
    inst.link(SITE, p, rel, l, {since: "2024-03-01"})
    with pytest.raises(ValidationFailed):
        inst.link(SITE, p, rel, l, {since: "2025-01-01"})
    assert len(inst.relations_of(SITE, p)) == 1


def test_link_classes_are_hidden_and_relation_lists_its_attributes(services):
    onto, _ = services
    pump, _, rel, _, _ = _installed_at(onto)
    assert {c["label"] for c in onto.describe(draft=True)["classes"]} == {"Pump", "Location"}
    onto.publish()
    assert {c.label for c in onto.list_classes()} == {"Pump", "Location"}
    (r,) = onto.list_relations(pump)
    assert [a.label for a in r.attributes] == ["Since", "Note"]
    (dr,) = [r for c in onto.describe(draft=False)["classes"] for r in c["relations"]]
    assert [a["label"] for a in dr["attributes"]] == ["Since", "Note"]


def test_relation_attribute_on_unknown_relation_is_rejected(services):
    onto, _ = services
    with pytest.raises(OntologyError):
        onto.add_relation_attribute("https://easy.example/id/nope", "X", "string")


def test_unknown_attribute_on_link_is_rejected(services):
    onto, inst = services
    pump, loc, rel, since, _ = _installed_at(onto)
    onto.publish()
    p = inst.create(SITE, pump, {}).uri
    l = inst.create(SITE, loc, {}).uri
    with pytest.raises(ValidationFailed):
        inst.link(SITE, p, rel, l, {"https://easy.example/id/nope": "x"})


def test_wrong_datatype_on_a_required_attribute_still_blocks(services):
    """Required only downgrades the *missing* case to a warning, never a wrong type."""
    onto, inst = services
    cls = onto.create_class("Pump")
    since = onto.add_attribute(cls, "Installed on", "date", required=True)
    onto.publish()

    with pytest.raises(ValidationFailed):
        inst.create(SITE, cls, {since: "not a date"})
    assert inst.list_by_class(SITE, cls) == []
    assert onto.list_attributes(cls)[0].required is True


def test_validation_messages_name_the_field_not_its_uri(services):
    onto, inst = services
    cls = onto.create_class("Pump")
    tag = onto.add_attribute(cls, "Tag", "string", required=True)
    power = onto.add_attribute(cls, "Power", "decimal")
    onto.publish()

    warnings = inst.create(SITE, cls, {power: 1.5}).warnings
    assert warnings == ["Tag: a value is required"]

    with pytest.raises(ValidationFailed) as e:
        inst.create(SITE, cls, {tag: "P-1", power: "lots"})
    assert e.value.violations == ["Power: the value has the wrong type"]
    assert "http" not in str(e.value)
