"""Editing, deprecation, deletion and impact analysis of the ontology."""

import pytest
from rdflib import OWL, RDF, URIRef

from app.instances import InstanceService, ValidationFailed
from app.namespaces import EASY, G_DRAFT, G_PUBLISHED, SH
from app.ontology import OntologyError, OntologyService
from app.store import MemoryStore

SITE = "site-a"


@pytest.fixture
def env(store_factory):
    store = store_factory()
    return store, OntologyService(store), InstanceService(store)


def _cls(onto, label, draft=True):
    return next(c for c in onto.describe(draft=draft)["classes"] if c["label"] == label)


def _plant(onto):
    """Published: Pump(Tag) --feeds--> Tank."""
    pump = onto.create_class("Pump")
    tank = onto.create_class("Tank")
    tag = onto.add_attribute(pump, "Tag", "string")
    feeds = onto.add_relation(pump, "feeds", tank)
    onto.publish()
    return pump, tank, tag, feeds


# -- editing -------------------------------------------------------------------


def test_rename_class_attribute_and_relation_in_draft_only_until_publish(env):
    _, onto, _ = env
    pump = onto.create_class("Pmp")
    tank = onto.create_class("Tank")
    tag = onto.add_attribute(pump, "Tg", "string")
    feeds = onto.add_relation(pump, "feds", tank)
    onto.publish()

    onto.update_class(pump, label="Pump")
    onto.update_attribute(tag, label="Tag")
    onto.update_relation(feeds, label="feeds", inverse_label="fed by")

    d = _cls(onto, "Pump")
    assert [a["label"] for a in d["attributes"]] == ["Tag"]
    assert [(r["label"], r["inverse_label"]) for r in d["relations"]] == [("feeds", "fed by")]
    assert {c.label for c in onto.list_classes()} == {"Pmp", "Tank"}  # published unchanged

    onto.publish()
    assert {c.label for c in onto.list_classes()} == {"Pump", "Tank"}
    assert [a.label for a in onto.list_attributes(pump)] == ["Tag"]


def test_inverse_label_can_be_added_renamed_and_removed(env):
    _, onto, _ = env
    pump, _, _, feeds = _plant(onto)
    inv = lambda: _cls(onto, "Pump")["relations"][0]["inverse_label"]

    onto.update_relation(feeds, inverse_label="fed by")
    assert inv() == "fed by"
    onto.update_relation(feeds, inverse_label="supplied by")
    assert inv() == "supplied by"
    onto.update_relation(feeds, inverse_label=None)
    assert inv() is None
    onto.update_relation(feeds, label="pumps into")  # leaving inverse untouched keeps it removed
    assert inv() is None


def test_required_flag_can_be_toggled(env):
    _, onto, inst = env
    pump, _, tag, _ = _plant(onto)

    onto.update_attribute(tag, required=True)
    assert _cls(onto, "Pump")["attributes"][0]["required"] is True
    onto.publish()
    assert len(inst.create(SITE, pump, {}).warnings) == 1

    onto.update_attribute(tag, required=False)
    onto.publish()
    assert inst.create(SITE, pump, {}).warnings == []


def test_datatype_can_change_only_while_unused(env):
    _, onto, inst = env
    pump, _, tag, _ = _plant(onto)

    onto.update_attribute(tag, datatype="integer")  # no values yet
    assert _cls(onto, "Pump")["attributes"][0]["datatype"] == "integer"
    onto.publish()
    inst.create(SITE, pump, {tag: 7})

    with pytest.raises(OntologyError, match="1 stored value"):
        onto.update_attribute(tag, datatype="string")


def test_single_relation_blocked_when_a_source_already_has_two_targets(env):
    _, onto, inst = env
    pump, tank, _, feeds = _plant(onto)
    p = inst.create(SITE, pump, {}).uri
    t1, t2 = (inst.create(SITE, tank, {}).uri for _ in range(2))
    inst.link(SITE, p, feeds, t1)
    inst.link(SITE, p, feeds, t2)

    with pytest.raises(OntologyError, match="more than one"):
        onto.update_relation(feeds, single=True)


def test_unknown_element_and_bad_datatype_are_rejected(env):
    _, onto, _ = env
    with pytest.raises(OntologyError):
        onto.update_class("https://easy.example/id/nope", label="x")
    pump, _, tag, _ = _plant(onto)
    with pytest.raises(OntologyError):
        onto.update_attribute(tag, datatype="blob")
    with pytest.raises(OntologyError):
        onto.update_attribute(pump, label="not an attribute")


# -- deprecation ---------------------------------------------------------------


def test_deprecated_class_keeps_instances_but_takes_no_new_ones(env):
    _, onto, inst = env
    pump, _, tag, _ = _plant(onto)
    inst.create(SITE, pump, {tag: "P-1"})

    onto.deprecate(pump)
    assert _cls(onto, "Pump")["deprecated"] is True
    onto.publish()

    with pytest.raises(OntologyError, match="deprecated"):
        inst.create(SITE, pump, {tag: "P-2"})
    with pytest.raises(OntologyError, match="deprecated"):
        onto.create_class("Sub", parent=pump)
    assert len(inst.list_by_class(SITE, pump)) == 1  # history stays readable
    assert {c.label: c.deprecated for c in onto.list_classes()}["Pump"] is True

    onto.deprecate(pump, False)
    onto.publish()
    inst.create(SITE, pump, {tag: "P-3"})


def test_deprecated_attribute_is_kept_readable_but_not_writable(env):
    _, onto, inst = env
    pump, _, tag, _ = _plant(onto)
    inst.create(SITE, pump, {tag: "P-1"})

    onto.deprecate(tag)
    onto.publish()

    assert onto.list_attributes(pump)[0].deprecated is True
    assert inst.list_by_class(SITE, pump)[0]["values"][tag] == "P-1"
    with pytest.raises(ValidationFailed, match="deprecated"):
        inst.create(SITE, pump, {tag: "P-2"})
    inst.create(SITE, pump, {})  # other attributes and empty values still fine


def test_deprecated_relation_keeps_links_but_takes_no_new_ones(env):
    _, onto, inst = env
    pump, tank, _, feeds = _plant(onto)
    p = inst.create(SITE, pump, {}).uri
    t1, t2 = (inst.create(SITE, tank, {}).uri for _ in range(2))
    inst.link(SITE, p, feeds, t1)

    onto.deprecate(feeds)
    onto.publish()

    assert onto.list_relations(pump)[0].deprecated is True
    assert len(inst.relations_of(SITE, p)) == 1
    with pytest.raises(ValidationFailed, match="deprecated"):
        inst.link(SITE, p, feeds, t2)


def test_deprecated_relation_attribute_cannot_be_filled_on_new_links(env):
    _, onto, inst = env
    pump, tank, _, feeds = _plant(onto)
    note = onto.add_relation_attribute(feeds, "Note", "string")
    onto.publish()
    p = inst.create(SITE, pump, {}).uri
    t = inst.create(SITE, tank, {}).uri

    onto.deprecate(note)
    onto.publish()
    with pytest.raises(ValidationFailed, match="deprecated"):
        inst.link(SITE, p, feeds, t, {note: "x"})
    inst.link(SITE, p, feeds, t)  # linking without the deprecated value is fine


def test_cannot_add_members_to_or_point_at_a_deprecated_class(env):
    _, onto, _ = env
    pump, tank, _, _ = _plant(onto)
    onto.deprecate(tank)
    with pytest.raises(OntologyError, match="deprecated"):
        onto.add_attribute(tank, "Volume", "decimal")
    with pytest.raises(OntologyError, match="deprecated"):
        onto.add_relation(pump, "drains to", tank)


# -- usage / impact ------------------------------------------------------------


def test_usage_counts_instances_values_and_links(env):
    _, onto, inst = env
    pump, tank, tag, feeds = _plant(onto)
    sub = onto.create_class("Centrifugal pump", parent=pump)
    onto.publish()
    p1 = inst.create(SITE, pump, {tag: "P-1"}).uri
    inst.create(SITE, sub, {tag: "P-2"})  # subclass instance counts for the parent
    inst.create("site-b", tank, {})  # other sites count too
    inst.link(SITE, p1, feeds, inst.create(SITE, tank, {}).uri)

    assert onto.usage(pump)["instances"] == 2
    assert onto.usage(sub)["instances"] == 1
    assert onto.usage(tank)["instances"] == 2
    assert onto.usage(tag)["values"] == 2
    assert onto.usage(feeds)["links"] == 1
    assert onto.usage(pump)["subclasses"] == ["Centrifugal pump"]
    assert onto.usage(tank)["referenced_by"] == ["feeds (Pump)"]


def test_usage_reports_blockers_for_deleting(env):
    _, onto, inst = env
    pump, tank, tag, feeds = _plant(onto)
    inst.create(SITE, pump, {tag: "P-1"})

    assert onto.usage(pump)["can_delete"] is False
    assert onto.usage(tag)["can_delete"] is False
    assert onto.usage(feeds)["can_delete"] is True
    assert onto.usage(tank)["can_delete"] is False  # a relation points at it
    assert "feeds" in " ".join(onto.usage(tank)["blockers"])


# -- deletion ------------------------------------------------------------------


def test_delete_unused_attribute_removes_all_its_triples(env):
    store, onto, _ = env
    pump, _, tag, _ = _plant(onto)

    onto.delete_element(tag)
    assert _cls(onto, "Pump")["attributes"] == []
    onto.publish()
    g = store.graph(G_PUBLISHED)
    assert onto.list_attributes(pump) == []
    assert (URIRef(tag), None, None) not in g
    assert not any(g.triples((None, SH.path, URIRef(tag))))


def test_delete_relation_removes_inverse_and_hidden_link_class(env):
    store, onto, _ = env
    pump, tank, tag, feeds = _plant(onto)
    onto.update_relation(feeds, inverse_label="fed by")
    onto.add_relation_attribute(feeds, "Note", "string")

    onto.delete_element(feeds)
    g = store.graph(G_DRAFT)
    assert not any(g.triples((None, OWL.inverseOf, None)))
    assert not any(g.triples((None, EASY.linkOf, None)))
    assert set(g.objects(None, SH.path)) == {URIRef(tag)}  # only the untouched attribute is left
    assert _cls(onto, "Pump")["relations"] == []


def test_delete_class_cascades_to_its_own_members(env):
    store, onto, _ = env
    loc = onto.create_class("Location")
    pump = onto.create_class("Pump")
    onto.add_attribute(pump, "Tag", "string")
    rel = onto.add_relation(pump, "installed at", loc)
    onto.add_relation_attribute(rel, "Since", "date")
    onto.publish()

    onto.delete_element(pump)
    g = store.graph(G_DRAFT)
    assert [c["label"] for c in onto.describe(draft=True)["classes"]] == ["Location"]
    assert not any(g.triples((None, SH.path, None)))
    assert not any(g.triples((None, EASY.linkOf, None)))
    assert not any(g.triples((None, RDF.type, OWL.ObjectProperty)))


def test_cannot_delete_used_or_referenced_elements(env):
    _, onto, inst = env
    pump, tank, tag, feeds = _plant(onto)
    sub = onto.create_class("Centrifugal pump", parent=pump)
    onto.publish()
    p = inst.create(SITE, pump, {tag: "P-1"}).uri
    inst.link(SITE, p, feeds, inst.create(SITE, tank, {}).uri)

    with pytest.raises(OntologyError, match="stored value"):
        onto.delete_element(tag)
    with pytest.raises(OntologyError, match="link"):
        onto.delete_element(feeds)
    with pytest.raises(OntologyError, match="instance"):
        onto.delete_element(pump)
    with pytest.raises(OntologyError, match="subclass"):
        onto.delete_element(pump)
    onto.delete_element(sub)  # unused leaf is fine
    with pytest.raises(OntologyError, match="target of"):
        onto.delete_element(tank)


def test_deleting_a_class_whose_only_referrer_is_its_own_relation_is_allowed(env):
    _, onto, _ = env
    pump = onto.create_class("Pump")
    onto.add_relation(pump, "backs up", pump)
    onto.publish()
    onto.delete_element(pump)
    assert onto.describe(draft=True)["classes"] == []


# -- publish preview -----------------------------------------------------------


def test_preview_lists_changes_with_their_impact(env):
    _, onto, inst = env
    pump, tank, tag, feeds = _plant(onto)
    inst.create(SITE, pump, {tag: "P-1"})
    inst.create(SITE, pump, {tag: "P-2"})

    onto.update_attribute(tag, label="Tag number")
    onto.deprecate(tank)
    onto.create_class("Valve")
    preview = onto.preview_publish()

    assert preview["has_draft"] is True and preview["blockers"] == []
    by = {(c["kind"], c["label"]): c for c in preview["changes"]}
    renamed = by[("attribute", "Tag number")]
    assert renamed["change"] == "changed" and renamed["usage"]["values"] == 2
    assert any("renamed" in d and "Tag" in d for d in renamed["details"])
    assert "deprecated" in by[("class", "Tank")]["details"]
    assert by[("class", "Valve")]["change"] == "added"


def test_preview_without_a_draft_is_empty(env):
    _, onto, _ = env
    assert onto.preview_publish() == {"has_draft": False, "changes": [], "blockers": []}


def test_publish_is_blocked_when_data_arrived_after_a_delete_was_drafted(env):
    _, onto, inst = env
    pump, _, tag, _ = _plant(onto)

    onto.delete_element(tag)  # unused when drafted...
    inst.create(SITE, pump, {tag: "P-1"})  # ...but the published ontology still allows it

    preview = onto.preview_publish()
    assert any("Tag" in b and "deleted" in b for b in preview["blockers"])
    with pytest.raises(OntologyError, match="Cannot publish"):
        onto.publish()
    assert [a.label for a in onto.list_attributes(pump)] == ["Tag"]  # published untouched


def test_publish_is_blocked_when_datatype_change_meets_new_values(env):
    _, onto, inst = env
    pump, _, tag, _ = _plant(onto)

    onto.update_attribute(tag, datatype="integer")
    inst.create(SITE, pump, {tag: "not a number"})

    with pytest.raises(OntologyError, match="datatype"):
        onto.publish()


def test_publish_is_blocked_when_single_meets_existing_fanout(env):
    _, onto, inst = env
    pump, tank, _, feeds = _plant(onto)

    onto.update_relation(feeds, single=True)
    p = inst.create(SITE, pump, {}).uri
    inst.link(SITE, p, feeds, inst.create(SITE, tank, {}).uri)
    inst.link(SITE, p, feeds, inst.create(SITE, tank, {}).uri)

    with pytest.raises(OntologyError, match="more than one"):
        onto.publish()


def test_discard_draft_returns_to_the_published_version(env):
    _, onto, _ = env
    _plant(onto)
    onto.create_class("Scratch")
    assert onto.describe(draft=True)["draft"] is True
    onto.discard_draft()
    view = onto.describe(draft=True)
    assert view["draft"] is False
    assert {c["label"] for c in view["classes"]} == {"Pump", "Tank"}
