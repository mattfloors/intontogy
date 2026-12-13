"""Maximo connector: prepare the ontology, import fictitious data, stay idempotent."""

import copy

import pytest
from app.connectors import maximo
from app.instances import InstanceService
from app.namespaces import audit_graph, site_graph
from app.ontology import OntologyError, OntologyService

SITE = "plant-a"
MAXIMO_SITE = "PLANT1"


@pytest.fixture
def source():
    return maximo.default_source()


@pytest.fixture
def ready(store_factory, source):
    """A store with the Maximo elements prepared AND published."""
    store = store_factory()
    maximo.prepare(store, source)
    OntologyService(store).publish("Maximo elements")
    return store


def _import(store, source):
    return maximo.import_site(store, source, SITE, MAXIMO_SITE)


def _list_source(source):
    return maximo.ListSource(
        copy.deepcopy(source.locations()), copy.deepcopy(source.classifications()),
        copy.deepcopy(source.assets()), copy.deepcopy(source.workorders()),
    )


def _instances(store, class_label):
    onto = OntologyService(store)
    cls = next(c.uri for c in onto.list_classes() if c.label == class_label)
    return InstanceService(store).list_by_class(SITE, cls), cls


# -- prepare ----------------------------------------------------------------------------------


def test_prepare_builds_the_draft_and_is_idempotent(store_factory, source):
    store = store_factory()
    result = maximo.prepare(store, source)
    kinds = {}
    for c in result["created"]:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    assert kinds["class"] == 3 + len(source.classifications())
    assert kinds["relation"] == 5
    assert result["has_draft"]

    onto = OntologyService(store)
    onto.publish()
    again = maximo.prepare(store, source)
    assert again["created"] == [] and not again["has_draft"]  # nothing to do, no empty draft left behind


def test_classifications_become_a_class_tree_with_their_specifications(ready, source):
    onto = OntologyService(ready)
    classes = {c.label: c for c in onto.list_classes()}
    assert classes["Centrifugal pump"].parent == classes["Pump"].uri
    assert classes["Pump"].parent == classes["Asset"].uri
    names = {a.label for a in onto.list_attributes(classes["Centrifugal pump"].uri)}
    assert {"Rated flow (m3/h)", "Rated power (kW)", "Casing material", "Asset number", "Maximo ID"} <= names
    assert "Capacity (l/h)" not in names  # that one belongs to the dosing pump


def test_prepare_adds_only_new_classifications_later(ready, source):
    extra = _list_source(source)
    extra.classification_rows.append(
        {"classstructureid": "1099", "classificationid": "FAN", "description": "Fan", "parent": None,
         "hierarchypath": "FAN", "classspec": [{"assetattrid": "AIRFLOW", "description": "Airflow", "datatype": "NUMERIC", "measureunitid": "m3/h"}]}
    )
    result = maximo.prepare(ready, extra)
    assert [(c["kind"], c["label"]) for c in result["created"]] == [("class", "Fan"), ("attribute", "Airflow (m3/h)")]


def test_renaming_a_generated_class_does_not_break_the_import(ready, source):
    onto = OntologyService(ready)
    asset = next(c.uri for c in onto.list_classes() if c.label == "Asset")
    onto.update_class(asset, label="Equipment")
    onto.publish()
    assert maximo.missing_in_published(ready, source) == []
    report = _import(ready, source)
    assert report["objects"]["ASSET"]["created"] == 13


# -- import -----------------------------------------------------------------------------------


def test_import_refuses_until_the_ontology_is_published(store_factory, source):
    store = store_factory()
    with pytest.raises(OntologyError, match="Prepare ontology"):
        _import(store, source)
    maximo.prepare(store, source)  # prepared, but still only a draft
    with pytest.raises(OntologyError, match="not ready"):
        _import(store, source)


def test_import_creates_everything_with_no_errors(ready, source):
    report = _import(ready, source)
    assert report["problems"] == []
    assert {o: r["created"] for o, r in report["objects"].items()} == {"LOCATION": 7, "ASSET": 13, "WORKORDER": 8}
    assert all(r["errors"] == 0 for r in report["objects"].values())
    # parents (6 locations + 2 assets) + asset location (13) + wo asset (7) + wo location (8)
    assert report["links"]["added"] == 6 + 3 + 13 + 7 + 8
    assert report["missing_in_source"] == 0


def test_assets_get_their_classification_and_specification_values(ready, source):
    _import(ready, source)
    rows, _ = _instances(ready, "Centrifugal pump")
    assert len(rows) == 4  # P-101, P-102, P-099, P-301
    onto = OntologyService(ready)
    cls = next(c.uri for c in onto.list_classes() if c.label == "Centrifugal pump")
    attrs = {a.label: a.uri for a in onto.list_attributes(cls)}
    p101 = next(r for r in rows if r["values"][attrs["Asset number"]] == "P-101")
    assert p101["values"][attrs["Rated power (kW)"]] == 22
    assert p101["values"][attrs["Casing material"]] == "Stainless steel 316"  # inherited from "Pump"
    assert p101["values"][attrs["Install date"]] == "2018-03-14"
    assert p101["values"][attrs["Maximo ID"]] == "PLANT1/P-101"
    # unclassified assets stay plain assets
    plain, _ = _instances(ready, "Asset")
    assert {r["values"][a.uri] for r in plain for a in onto.list_attributes(r["class"]) if a.label == "Asset number"} >= {"R-100", "M-101"}


def test_links_follow_maximo_parents_locations_and_work_orders(ready, source):
    _import(ready, source)
    onto = OntologyService(ready)
    inst = InstanceService(ready)
    assets, _ = _instances(ready, "Asset")
    motor = next(r for r in assets if "M-101" in map(str, r["values"].values()))
    rels = {(r["label"], r["direction"]): r["other"] for r in inst.relations_of(SITE, motor["uri"])}
    assert ("part of", "out") in rels and ("located at", "out") in rels
    wos, _ = _instances(ready, "Work order")
    assert len(wos) == 8
    pump_room = next(r for r in inst.relations_of(SITE, motor["uri"]) if r["label"] == "located at")["other"]
    held = {r["label"] for r in inst.relations_of(SITE, pump_room)}
    assert {"contains asset", "part of", "has location work order"} <= held


def test_a_second_import_changes_nothing(ready, source):
    _import(ready, source)
    audit_before = len(ready.graph(audit_graph(SITE)))
    second = _import(ready, source)
    assert second["links"] == {"added": 0, "removed": 0, "errors": 0}
    assert all(r["created"] == r["updated"] == 0 for r in second["objects"].values())
    assert sum(r["unchanged"] for r in second["objects"].values()) == 28
    assert len(ready.graph(audit_graph(SITE))) == audit_before


def test_changes_in_maximo_are_picked_up(ready, source):
    _import(ready, source)
    changed = _list_source(source)
    asset = next(a for a in changed.asset_rows if a["assetnum"] == "P-101")
    asset["description"] = "Feed pump 1, rebuilt"
    asset["assetspec"] = [s if s["assetattrid"] != "POWER" else {"assetattrid": "POWER", "numvalue": 30} for s in asset["assetspec"]]
    next(a for a in changed.asset_rows if a["assetnum"] == "M-101")["parent"] = "P-102"  # moved
    next(w for w in changed.workorder_rows if w["wonum"] == "1006")["assetnum"] = "T-302"  # gained an asset
    changed.asset_rows = [a for a in changed.asset_rows if a["assetnum"] != "P-099"]  # vanished from the feed

    report = _import(ready, changed)
    assert report["objects"]["ASSET"]["updated"] == 1
    assert report["links"] == {"added": 2, "removed": 1, "errors": 0}
    assert report["missing_in_source"] == 1  # reported, never deleted
    rows, _ = _instances(ready, "Centrifugal pump")
    assert len(rows) == 4


def test_a_bad_record_is_reported_and_the_rest_still_imports(ready, source):
    bad = _list_source(source)
    next(a for a in bad.asset_rows if a["assetnum"] == "P-102")["priority"] = "urgent"
    report = _import(ready, bad)
    assert report["objects"]["ASSET"]["errors"] == 1
    assert report["objects"]["ASSET"]["created"] == 12
    assert any("P-102" in p for p in report["problems"])


def test_unknown_link_targets_are_reported(ready, source):
    bad = _list_source(source)
    next(a for a in bad.asset_rows if a["assetnum"] == "P-101")["location"] = "NOWHERE"
    report = _import(ready, bad)
    assert any("NOWHERE" in p for p in report["problems"])


def test_other_maximo_sites_are_ignored(ready, source):
    other = _list_source(source)
    other.asset_rows.append({**other.asset_rows[0], "assetnum": "X-1", "siteid": "OTHER"})
    report = _import(ready, other)
    assert report["objects"]["ASSET"]["created"] == 13


def test_import_is_recorded_in_the_audit_trail(ready, source):
    _import(ready, source)
    rows, _ = _instances(ready, "Location")
    events = InstanceService(ready).history(SITE, rows[0]["uri"])
    assert "create" in [e["action"] for e in events]


# -- API and permissions -------------------------------------------------------------------------


def test_api_flow_and_roles(monkeypatch, store_factory):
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
        status = c.get("/api/connectors/maximo/status", headers=hdr("viewer")).json()
        assert status["ready"] is False and status["counts"]["assets"] == 13

        assert c.post("/api/connectors/maximo/prepare", headers=hdr("data-editor")).status_code == 403
        prepared = c.post("/api/connectors/maximo/prepare", headers=hdr("ontology-admin")).json()
        assert prepared["created"]
        body = {"maximo_site": MAXIMO_SITE}
        # prepared but not published: the import explains what to do
        r = c.post(f"/api/sites/{SITE}/maximo/import", json=body, headers=hdr("data-editor"))
        assert r.status_code == 422 and "Prepare ontology" in r.json()["detail"]

        c.post("/api/ontology/publish", headers=hdr("ontology-admin"))
        assert c.post(f"/api/sites/{SITE}/maximo/import", json=body, headers=hdr("viewer")).status_code == 403
        done = c.post(f"/api/sites/{SITE}/maximo/import", json=body, headers=hdr("data-editor"))
        assert done.status_code == 200 and done.json()["objects"]["ASSET"]["created"] == 13
        assert c.get("/api/connectors/maximo/status", headers=hdr("viewer")).json()["ready"] is True
    finally:
        auth.configure(None)


# -- preview ---------------------------------------------------------------------------------------


def test_preview_reports_the_same_numbers_and_changes_nothing(ready, source):
    audit_size = len(ready.graph(audit_graph(SITE)))
    preview = maximo.import_site(ready, source, SITE, MAXIMO_SITE, commit=False)
    assert preview["committed"] is False
    assert {o: r["created"] for o, r in preview["objects"].items()} == {"LOCATION": 7, "ASSET": 13, "WORKORDER": 8}
    assert preview["links"]["added"] == 37
    assert _instances(ready, "Location")[0] == []  # nothing was kept
    assert len(ready.graph(audit_graph(SITE))) == audit_size

    real = _import(ready, source)
    assert real["committed"] is True
    assert {o: r["created"] for o, r in real["objects"].items()} == {o: r["created"] for o, r in preview["objects"].items()}
    assert real["links"] == preview["links"]


def test_preview_of_a_later_run_shows_only_what_changed(ready, source):
    _import(ready, source)
    changed = _list_source(source)
    next(a for a in changed.asset_rows if a["assetnum"] == "P-101")["description"] = "Rebuilt"
    preview = maximo.import_site(ready, changed, SITE, MAXIMO_SITE, commit=False)
    assert preview["objects"]["ASSET"]["updated"] == 1 and preview["objects"]["ASSET"]["unchanged"] == 12
    # still the old value, because it was only a preview
    rows, _ = _instances(ready, "Centrifugal pump")
    assert "Rebuilt" not in {str(v) for r in rows for v in r["values"].values()}


def test_api_preview_does_not_write(monkeypatch, store_factory):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(main, "store_factory", store_factory)
    c = TestClient(main.app)
    assert c.post("/api/connectors/maximo/prepare").status_code == 200
    c.post("/api/ontology/publish")
    body = {"maximo_site": MAXIMO_SITE}
    preview = c.post(f"/api/sites/{SITE}/maximo/import", params={"commit": "false"}, json=body).json()
    assert preview["committed"] is False and preview["objects"]["ASSET"]["created"] == 13
    again = c.post(f"/api/sites/{SITE}/maximo/import", params={"commit": "false"}, json=body).json()
    assert again["objects"]["ASSET"]["created"] == 13  # still nothing imported
    real = c.post(f"/api/sites/{SITE}/maximo/import", json=body).json()
    assert real["committed"] is True
    after = c.post(f"/api/sites/{SITE}/maximo/import", params={"commit": "false"}, json=body).json()
    assert after["objects"]["ASSET"]["created"] == 0 and after["objects"]["ASSET"]["unchanged"] == 13
