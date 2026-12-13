"""Excel import and export per class."""

import io

import pytest
from openpyxl import Workbook, load_workbook

from app.excel import ID_HEADER, ExcelService
from app.instances import InstanceService, ValidationFailed
from app.namespaces import audit_graph
from app.ontology import OntologyService

SITE = "site-a"


@pytest.fixture
def world(store_factory):
    store = store_factory()
    onto, inst = OntologyService(store), InstanceService(store)
    pump = onto.create_class("Pump")
    tag = onto.add_attribute(pump, "Tag", "string", required=True)
    power = onto.add_attribute(pump, "Power", "decimal")
    stages = onto.add_attribute(pump, "Stages", "integer")
    active = onto.add_attribute(pump, "Active", "boolean")
    installed = onto.add_attribute(pump, "Installed", "date")
    big = onto.create_class("Big pump", parent=pump)
    onto.add_attribute(big, "Bore", "decimal")
    onto.publish()
    return store, ExcelService(store), inst, dict(
        pump=pump, big=big, tag=tag, power=power, stages=stages, active=active, installed=installed
    )


def book(rows, sheet="Data"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def rows_of(inst, w, cls=None):
    return inst.list_by_class(SITE, w["pump"] if cls is None else cls)


HEAD = ["Tag", "Power", "Stages", "Active", "Installed"]


def test_template_has_the_columns_and_a_help_sheet(world):
    _, xl, _, w = world
    wb = load_workbook(io.BytesIO(xl.export(SITE, w["pump"], with_data=False)))
    assert [c.value for c in wb["Data"][1]] == [ID_HEADER, *HEAD]
    assert wb["Data"].max_row == 1
    assert "Help" in wb.sheetnames


def test_subclass_template_includes_inherited_columns(world):
    _, xl, _, w = world
    wb = load_workbook(io.BytesIO(xl.export(SITE, w["big"], with_data=False)))
    assert [c.value for c in wb["Data"][1]] == [ID_HEADER, *HEAD, "Bore"]


def test_create_rows_with_all_datatypes(world):
    _, xl, inst, w = world
    report = xl.import_file(SITE, w["pump"], book([
        HEAD, ["P-1", 12.5, 3, True, "2020-05-01"], ["P-2", None, None, "no", None],
    ]), apply=True)
    assert report["applied"] and report["created"] == 2 and report["errors"] == []
    by_tag = {r["values"][w["tag"]]: r["values"] for r in rows_of(inst, w)}
    assert by_tag["P-1"][w["stages"]] == 3 and by_tag["P-1"][w["active"]] is True
    assert str(by_tag["P-1"][w["installed"]]) == "2020-05-01"
    assert by_tag["P-2"][w["active"]] is False and w["power"] not in by_tag["P-2"]


def test_export_then_import_is_a_no_op_and_edits_update(world):
    _, xl, inst, w = world
    xl.import_file(SITE, w["pump"], book([HEAD, ["P-1", 12.5, 3, True, "2020-05-01"]]), apply=True)
    exported = xl.export(SITE, w["pump"], with_data=True)
    assert xl.import_file(SITE, w["pump"], exported, apply=True)["unchanged"] == 1

    ws = load_workbook(io.BytesIO(exported))
    sheet = ws["Data"]
    assert sheet.max_row == 2
    sheet.cell(2, 3).value = 15  # Power
    sheet.cell(2, 4).value = None  # Stages cleared
    out = io.BytesIO()
    ws.save(out)
    report = xl.import_file(SITE, w["pump"], out.getvalue(), apply=True)
    assert (report["updated"], report["created"]) == (1, 0)
    row = rows_of(inst, w)[0]["values"]
    assert row[w["power"]] == 15 and w["stages"] not in row


def test_a_single_bad_row_blocks_everything_and_names_the_row(world):
    _, xl, inst, w = world
    data = book([HEAD, ["P-1", 1, 1, True, "2020-01-01"], ["P-2", "lots", 1, True, "2020-01-01"],
                 ["P-3", 1, 1.5, True, "2020-01-01"], ["P-4", 1, 1, "maybe", "tomorrow"]])
    report = xl.import_file(SITE, w["pump"], data, apply=True)
    assert report["applied"] is False
    assert [e["row"] for e in report["errors"]] == [3, 4, 5]
    assert rows_of(inst, w) == []  # nothing, not even the valid first row


def test_check_mode_writes_nothing_and_leaves_no_audit(world):
    store, xl, inst, w = world
    data = book([HEAD, ["P-1", 1, 1, True, "2020-01-01"]])
    report = xl.import_file(SITE, w["pump"], data, apply=False)
    assert report["applied"] is False and report["created"] == 1 and report["errors"] == []
    assert rows_of(inst, w) == []
    assert len(store.graph(audit_graph(SITE))) == 0


def test_missing_required_value_is_a_warning_not_an_error(world):
    _, xl, inst, w = world
    report = xl.import_file(SITE, w["pump"], book([HEAD, [None, 1, 1, True, None]]), apply=True)
    assert report["applied"] and report["created"] == 1
    assert report["warnings"][0]["row"] == 2


def test_unknown_column_and_bad_files_are_rejected(world):
    _, xl, _, w = world
    with pytest.raises(ValidationFailed, match="Unknown column 'Colour'"):
        xl.import_file(SITE, w["pump"], book([["Tag", "Colour"], ["P-1", "red"]]), apply=True)
    with pytest.raises(ValidationFailed, match="not a valid .xlsx"):
        xl.import_file(SITE, w["pump"], b"this is not a workbook", apply=True)
    with pytest.raises(ValidationFailed, match="empty"):
        xl.import_file(SITE, w["pump"], book([]), apply=True)


def test_ids_of_other_classes_or_unknown_ids_are_errors(world):
    _, xl, inst, w = world
    big = inst.create(SITE, w["big"], {w["tag"]: "B-1"}).uri
    report = xl.import_file(SITE, w["pump"], book([[ID_HEADER, "Tag"], [big, "X"], ["urn:nothing", "Y"]]), apply=True)
    assert report["applied"] is False and [e["row"] for e in report["errors"]] == [2, 3]


def test_only_columns_in_the_file_are_touched_on_update(world):
    _, xl, inst, w = world
    uri = inst.create(SITE, w["pump"], {w["tag"]: "P-1", w["power"]: 5}).uri
    xl.import_file(SITE, w["pump"], book([[ID_HEADER, "Tag"], [uri, "P-9"]]), apply=True)
    row = rows_of(inst, w)[0]["values"]
    assert row[w["tag"]] == "P-9" and row[w["power"]] == 5  # Power was not in the file


def test_import_is_audited_with_the_normal_events(world):
    _, xl, inst, w = world
    xl.import_file(SITE, w["pump"], book([HEAD, ["P-1", 1, 1, True, None]]), apply=True)
    uri = rows_of(inst, w)[0]["uri"]
    assert [e["action"] for e in inst.history(SITE, uri)] == ["create"]


def test_formulas_in_values_are_exported_as_text_and_ignored_on_import(world):
    _, xl, inst, w = world
    inst.create(SITE, w["pump"], {w["tag"]: "=1+1"})
    sheet = load_workbook(io.BytesIO(xl.export(SITE, w["pump"], with_data=True)))["Data"]
    cell = sheet.cell(2, 2)
    assert cell.data_type == "s" and cell.value == "=1+1"  # text, not a formula

    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Tag"])
    ws["A2"] = "=1+1"  # a real formula with no cached value
    out = io.BytesIO()
    wb.save(out)
    report = xl.import_file(SITE, w["pump"], out.getvalue(), apply=True)
    assert report["rows"] == 0  # a formula has no cached value in this file: it reads as empty, never evaluated


def test_row_limit(world, monkeypatch):
    from app import excel

    _, xl, _, w = world
    monkeypatch.setattr(excel, "MAX_ROWS", 2)
    with pytest.raises(ValidationFailed, match="split the file"):
        xl.import_file(SITE, w["pump"], book([["Tag"], ["a"], ["b"], ["c"]]), apply=False)


def test_api_roles_and_flow(monkeypatch, store_factory):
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
        admin = hdr("ontology-admin")
        pump = c.post("/api/ontology/classes", json={"label": "Pump"}, headers=admin).json()["uri"]
        c.post("/api/ontology/classes/attributes", params={"class_uri": pump},
               json={"label": "Tag", "datatype": "string"}, headers=admin)
        c.post("/api/ontology/publish", headers=admin)

        template = c.get(f"/api/sites/{SITE}/excel/export", params={"class_uri": pump, "template": "true"},
                         headers=hdr("viewer"))
        assert template.status_code == 200 and template.headers["content-type"].startswith("application/vnd.openxml")
        file = book([["Tag"], ["P-1"]])
        path = f"/api/sites/{SITE}/excel/import"
        assert c.post(path, params={"class_uri": pump, "apply": "true"}, content=file, headers=hdr("viewer")).status_code == 403
        checked = c.post(path, params={"class_uri": pump}, content=file, headers=hdr("data-editor")).json()
        assert checked["applied"] is False and checked["created"] == 1
        done = c.post(path, params={"class_uri": pump, "apply": "true"}, content=file, headers=hdr("data-editor")).json()
        assert done["applied"] is True
        assert c.post(path, params={"class_uri": pump}, content=b"junk", headers=hdr("data-editor")).status_code == 422
        exported = c.get(f"/api/sites/{SITE}/excel/export", params={"class_uri": pump}, headers=hdr("viewer"))
        assert load_workbook(io.BytesIO(exported.content))["Data"].max_row == 2
    finally:
        auth.configure(None)


# -- relations ---------------------------------------------------------------------------------


@pytest.fixture
def plant(store_factory):
    store = store_factory()
    onto, inst = OntologyService(store), InstanceService(store)
    area = onto.create_class("Area")
    code = onto.add_attribute(area, "Code", "string")
    tank = onto.create_class("Tank")
    name = onto.add_attribute(tank, "Name", "string")
    big = onto.create_class("Big tank", parent=tank)
    pump = onto.create_class("Pump")
    tag = onto.add_attribute(pump, "Tag", "string")
    feeds = onto.add_relation(pump, "feeds", tank)
    located = onto.add_relation(pump, "located in", area, single=True)
    old = onto.add_relation(pump, "old link", tank)
    onto.deprecate(old)
    onto.publish()
    for c in ("A-1", "A-2"):
        inst.create(SITE, area, {code: c})
    t = {n: inst.create(SITE, tank, {name: n}).uri for n in ("T-1", "T-2", "T-3")}
    t["B-1"] = inst.create(SITE, big, {name: "B-1"}).uri
    return store, ExcelService(store), inst, dict(pump=pump, tag=tag, feeds=feeds, located=located, t=t,
                                                 area=area, code=code, tank=tank, name=name)


FEEDS, LOCATED = "→ feeds (Tank)", "→ located in (Area)"


def links_of(inst, p, pump_tag):
    pump = next(r for r in inst.list_by_class(SITE, p["pump"]) if r["values"][p["tag"]] == pump_tag)
    out = {}
    for rel in inst.relations_of(SITE, pump["uri"]):
        out.setdefault(rel["label"], set()).add(rel["other"])
    return out, pump["uri"]


def test_template_has_a_column_per_active_relation(plant):
    _, xl, _, p = plant
    sheet = load_workbook(io.BytesIO(xl.export(SITE, p["pump"], with_data=False)))["Data"]
    assert [c.value for c in sheet[1]] == [ID_HEADER, "Tag", FEEDS, LOCATED]  # the deprecated one is gone


def test_create_with_links_by_identifier_including_subclass_instances(plant):
    _, xl, inst, p = plant
    report = xl.import_file(SITE, p["pump"], book([
        ["Tag", FEEDS, LOCATED], ["P-1", "T-1; B-1", "A-1"], ["P-2", "T-1", None],
    ]), apply=True)
    assert report["applied"] and report["created"] == 2
    links, _ = links_of(inst, p, "P-1")
    assert links["feeds"] == {p["t"]["T-1"], p["t"]["B-1"]} and len(links["located in"]) == 1
    assert links_of(inst, p, "P-2")[0]["feeds"] == {p["t"]["T-1"]}  # two pumps may share a target


def test_export_import_round_trip_and_editing_the_cell(plant):
    _, xl, inst, p = plant
    xl.import_file(SITE, p["pump"], book([["Tag", FEEDS, LOCATED], ["P-1", "T-1;T-2", "A-1"]]), apply=True)
    exported = xl.export(SITE, p["pump"], with_data=True)
    sheet = load_workbook(io.BytesIO(exported))["Data"]
    assert sheet.cell(2, 3).value == "T-1; T-2" and sheet.cell(2, 4).value == "A-1"
    assert xl.import_file(SITE, p["pump"], exported, apply=True)["unchanged"] == 1

    wb = load_workbook(io.BytesIO(exported))
    wb["Data"].cell(2, 3).value = "T-2; T-3"  # T-1 out, T-3 in
    wb["Data"].cell(2, 4).value = None  # location cleared
    out = io.BytesIO()
    wb.save(out)
    report = xl.import_file(SITE, p["pump"], out.getvalue(), apply=True)
    assert report["updated"] == 1
    links, _ = links_of(inst, p, "P-1")
    assert links["feeds"] == {p["t"]["T-2"], p["t"]["T-3"]} and "located in" not in links


def test_a_missing_column_leaves_the_links_alone(plant):
    _, xl, inst, p = plant
    xl.import_file(SITE, p["pump"], book([["Tag", FEEDS], ["P-1", "T-1"]]), apply=True)
    _, uri = links_of(inst, p, "P-1")
    report = xl.import_file(SITE, p["pump"], book([[ID_HEADER, "Tag"], [uri, "P-1b"]]), apply=True)
    assert report["updated"] == 1
    assert links_of(inst, p, "P-1b")[0]["feeds"] == {p["t"]["T-1"]}


def test_target_by_instance_id(plant):
    _, xl, inst, p = plant
    xl.import_file(SITE, p["pump"], book([["Tag", FEEDS], ["P-1", p["t"]["T-3"]]]), apply=True)
    assert links_of(inst, p, "P-1")[0]["feeds"] == {p["t"]["T-3"]}


def test_relation_errors_name_the_row_and_block_everything(plant):
    _, xl, inst, p = plant
    inst.create(SITE, p["tank"], {p["name"]: "T-1"})  # now "T-1" matches two tanks
    data = book([["Tag", FEEDS, LOCATED],
                 ["P-1", "T-2", "A-1"],  # fine
                 ["P-2", "T-9", None],  # unknown target
                 ["P-3", "T-1", None],  # ambiguous
                 ["P-4", None, "A-1; A-2"]])  # single relation with two targets
    report = xl.import_file(SITE, p["pump"], data, apply=True)
    assert report["applied"] is False
    assert [e["row"] for e in report["errors"]] == [3, 4, 5]
    assert "was not found" in report["errors"][0]["messages"][0]
    assert "2 instances" in report["errors"][1]["messages"][0]
    assert "only one" in report["errors"][2]["messages"][0]
    assert inst.list_by_class(SITE, p["pump"]) == []


def test_check_mode_creates_no_links(plant):
    store, xl, inst, p = plant
    report = xl.import_file(SITE, p["pump"], book([["Tag", FEEDS], ["P-1", "T-1"]]), apply=False)
    assert report["created"] == 1 and report["applied"] is False
    assert inst.list_by_class(SITE, p["pump"]) == []


def test_a_target_without_an_identifier_is_exported_by_instance_id(plant):
    _, xl, inst, p = plant
    nameless = inst.create(SITE, p["tank"], {}).uri
    xl.import_file(SITE, p["pump"], book([["Tag", FEEDS], ["P-1", nameless]]), apply=True)
    exported = xl.export(SITE, p["pump"], with_data=True)
    assert load_workbook(io.BytesIO(exported))["Data"].cell(2, 3).value == nameless
    assert xl.import_file(SITE, p["pump"], exported, apply=True)["unchanged"] == 1


def test_inherited_relations_appear_in_a_subclass_template(plant):
    store, xl, inst, p = plant
    onto = OntologyService(store)
    sub = onto.create_class("Dosing pump", parent=p["pump"])
    onto.publish()
    sheet = load_workbook(io.BytesIO(xl.export(SITE, sub, with_data=False)))["Data"]
    assert FEEDS in [c.value for c in sheet[1]]
