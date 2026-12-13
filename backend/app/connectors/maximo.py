"""IBM Maximo connector (read-only): prepares the ontology and imports data.

Maximo stays the master for locations, assets and work orders; the app only reads from it.

Two steps, both safe to repeat:

1. `prepare` adds to the DRAFT ontology what the import needs: base classes (Location, Asset,
   Work order) with their attributes and relations, and one class per Maximo classification
   (a subclass of Asset, with the classification's specifications as attributes). A person
   reviews and publishes it like any other ontology change.
2. `import_site` reads the source and creates or updates instances, then synchronises the links.
   Records are matched by a stable key (`<siteid>/<number>`), so a second run changes nothing
   unless Maximo changed. Everything goes through the normal services, so it is validated and
   audited like manual edits.

The mapping lives in the ontology itself, as annotations on the generated elements
(`easy:maximoObject`, `easy:maximoField`, ...). Renaming a class or attribute in the editor
does not break the import, and the mapping is versioned with the ontology.

The source is a `MaximoSource`; today it reads JSON files shaped like Maximo's REST responses.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from rdflib import OWL, RDF, RDFS, Literal, URIRef

from ..instances import InstanceService, ValidationFailed, _literal
from ..namespaces import EASY, G_DRAFT, G_PUBLISHED, audit_graph, site_graph
from ..ontology import DATATYPES, OntologyError, OntologyService, superclasses
from ..store import TripleStore, copy_graph

# -- source ------------------------------------------------------------------------------


class MaximoSource(Protocol):
    description: str

    def locations(self) -> list[dict]: ...
    def classifications(self) -> list[dict]: ...
    def assets(self) -> list[dict]: ...
    def workorders(self) -> list[dict]: ...


class FileSource:
    """Reads `locations.json`, `classifications.json`, `assets.json`, `workorders.json`."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.description = f"JSON files in {self.folder}"

    def _read(self, name: str) -> list[dict]:
        path = self.folder / f"{name}.json"
        if not path.exists():
            raise OntologyError(f"Maximo source file not found: {path}")
        return json.loads(path.read_text(encoding="utf-8")).get("member", [])

    def locations(self): return self._read("locations")
    def classifications(self): return self._read("classifications")
    def assets(self): return self._read("assets")
    def workorders(self): return self._read("workorders")


@dataclass
class ListSource:
    """In-memory source (tests)."""

    location_rows: list[dict]
    classification_rows: list[dict]
    asset_rows: list[dict]
    workorder_rows: list[dict]
    description: str = "in-memory data"

    def locations(self): return self.location_rows
    def classifications(self): return self.classification_rows
    def assets(self): return self.asset_rows
    def workorders(self): return self.workorder_rows


def default_source() -> MaximoSource:
    folder = os.environ.get("EASY_MAXIMO_DIR")
    if folder:
        return FileSource(Path(folder))
    return FileSource(Path(__file__).resolve().parents[3] / "connectors" / "maximo" / "sample")


# -- mapping definition --------------------------------------------------------------------

ID_FIELD = "_id"  # the stable key `<siteid>/<number>`
KEY_FIELD = {"LOCATION": "location", "ASSET": "assetnum", "WORKORDER": "wonum"}
BASE_CLASS = {"LOCATION": "Location", "ASSET": "Asset", "WORKORDER": "Work order"}

# field, label, datatype, required
BASE_ATTRIBUTES: dict[str, list[tuple[str, str, str, bool]]] = {
    "LOCATION": [
        (ID_FIELD, "Maximo ID", "string", True),
        ("location", "Location code", "string", False),
        ("description", "Description", "string", False),
        ("type", "Type", "string", False),
        ("status", "Status", "string", False),
    ],
    "ASSET": [
        (ID_FIELD, "Maximo ID", "string", True),
        ("assetnum", "Asset number", "string", False),
        ("description", "Description", "string", False),
        ("status", "Status", "string", False),
        ("serialnum", "Serial number", "string", False),
        ("manufacturer", "Manufacturer", "string", False),
        ("installdate", "Install date", "date", False),
        ("priority", "Priority", "integer", False),
        ("assettype", "Asset type", "string", False),
    ],
    "WORKORDER": [
        (ID_FIELD, "Maximo ID", "string", True),
        ("wonum", "Work order number", "string", False),
        ("description", "Description", "string", False),
        ("status", "Status", "string", False),
        ("worktype", "Work type", "string", False),
        ("wopriority", "Priority", "integer", False),
        ("targstartdate", "Target start", "date", False),
    ],
}

# key, domain object, label, range object, source field, inverse label. All are single-target.
RELATIONS: list[tuple[str, str, str, str, str, str]] = [
    ("location.parent", "LOCATION", "part of", "LOCATION", "parent", "has part"),
    ("asset.parent", "ASSET", "part of", "ASSET", "parent", "has part"),
    ("asset.location", "ASSET", "located at", "LOCATION", "location", "contains asset"),
    ("wo.asset", "WORKORDER", "concerns", "ASSET", "assetnum", "has work order"),
    ("wo.location", "WORKORDER", "at location", "LOCATION", "location", "has location work order"),
]
RELATION_KEY = {key: (domain, rng, field) for key, domain, _, rng, field, _ in RELATIONS}


def spec_label(spec: dict) -> str:
    unit = spec.get("measureunitid")
    return f"{spec['description']} ({unit})" if unit else spec["description"]


def spec_datatype(spec: dict) -> str:
    return "decimal" if str(spec.get("datatype", "ALN")).upper() == "NUMERIC" else "string"


def _depth(c: dict) -> int:
    return len(str(c.get("hierarchypath") or c.get("classificationid") or "").split("/"))


# -- step 1: prepare the ontology -----------------------------------------------------------


class _Preparer:
    """Finds the generated elements by annotation and creates the missing ones.

    With `dry=True` nothing is written; it only records what would be created.
    """

    def __init__(self, onto: OntologyService, source: MaximoSource, graph, dry: bool) -> None:
        self.onto, self.source, self.g, self.dry = onto, source, graph, dry
        self.created: list[dict] = []
        self.base: dict[str, str] = {}
        self.classifications: dict[str, str] = {}

    def _note(self, kind: str, label: str, owner: str | None = None) -> None:
        self.created.append({"kind": kind, "label": label, "owner": owner})

    def _class(self, pred: URIRef, key: str, label: str, parent: str | None) -> str:
        for s in self.g.subjects(pred, Literal(key)):
            if (s, RDF.type, OWL.Class) in self.g:
                return str(s)
        self._note("class", label)
        if self.dry:
            return f"dry:{key}"
        uri = self.onto.create_class(label, None if parent is None or parent.startswith("dry:") else parent)
        self.onto.annotate(uri, pred, key)
        return uri

    def _attribute(self, cls: str, pred: URIRef, key: str, label: str, datatype: str, required: bool = False) -> None:
        if not cls.startswith("dry:"):
            chain = superclasses(self.g, URIRef(cls))
            for p in self.g.subjects(pred, Literal(key)):
                if next(self.g.objects(p, RDFS.domain), None) in chain:
                    return
        self._note("attribute", label, owner=cls)
        if not self.dry:
            uri = self.onto.add_attribute(cls, label, datatype, required)
            self.onto.annotate(uri, pred, key)

    def _relation(self, key: str, domain: str, label: str, rng: str, inverse: str) -> None:
        for p in self.g.subjects(EASY.maximoRelation, Literal(key)):
            return
        self._note("relation", label, owner=domain)
        if not self.dry:
            uri = self.onto.add_relation(domain, label, rng, single=True, inverse_label=inverse)
            self.onto.annotate(uri, EASY.maximoRelation, key)

    def run(self) -> list[dict]:
        for obj, label in BASE_CLASS.items():
            self.base[obj] = self._class(EASY.maximoObject, obj, label, None)
        for obj, attrs in BASE_ATTRIBUTES.items():
            for field, label, datatype, required in attrs:
                self._attribute(self.base[obj], EASY.maximoField, field, label, datatype, required)
        for key, domain, label, rng, _, inverse in RELATIONS:
            self._relation(key, self.base[domain], label, self.base[rng], inverse)

        for c in sorted(self.source.classifications(), key=_depth):  # parents before children
            parent = self.classifications.get(str(c.get("parent") or ""), self.base["ASSET"])
            cid = str(c["classstructureid"])
            self.classifications[cid] = self._class(EASY.maximoClassification, cid, c["description"], parent)
            for spec in c.get("classspec") or []:
                self._attribute(self.classifications[cid], EASY.maximoSpec, spec["assetattrid"],
                                spec_label(spec), spec_datatype(spec))
        return self.created


def prepare(store: TripleStore, source: MaximoSource) -> dict:
    """Add what the import needs to the draft ontology. Does nothing when it is all there."""
    onto = OntologyService(store)
    draft = store.graph(G_DRAFT)
    working = draft if len(draft) else store.graph(G_PUBLISHED)
    if not _Preparer(onto, source, working, dry=True).run():
        return {"created": [], "has_draft": len(draft) > 0}
    onto.ensure_draft()
    created = _Preparer(onto, source, store.graph(G_DRAFT), dry=False).run()
    return {"created": created, "has_draft": True}


def missing_in_published(store: TripleStore, source: MaximoSource) -> list[dict]:
    """What the published ontology lacks for the import (empty means ready)."""
    return _Preparer(OntologyService(store), source, store.graph(G_PUBLISHED), dry=True).run()


# -- step 2: import ----------------------------------------------------------------------------


def _date(value: object) -> str | None:
    return str(value)[:10] if value not in (None, "") else None  # Maximo sends date-times


class _Mapping:
    """Resolves annotated ontology elements (published) to URIs."""

    def __init__(self, g) -> None:
        self.g = g
        self.base = {o: self._one(EASY.maximoObject, o) for o in BASE_CLASS}
        self.relation = {k: self._one(EASY.maximoRelation, k) for k in RELATION_KEY}

    def _one(self, pred: URIRef, key: str) -> URIRef:
        found = next(self.g.subjects(pred, Literal(key)), None)
        if found is None:
            raise OntologyError(f"The ontology is missing the element for {key}; run 'Prepare ontology' and publish")
        return found

    def attribute(self, cls: URIRef, pred: URIRef, key: str) -> URIRef | None:
        chain = superclasses(self.g, cls)
        for p in self.g.subjects(pred, Literal(key)):
            if next(self.g.objects(p, RDFS.domain), None) in chain:
                return p
        return None

    def classification(self, classstructureid: str) -> URIRef | None:
        return next(self.g.subjects(EASY.maximoClassification, Literal(str(classstructureid))), None)


def import_site(
    store: TripleStore,
    source: MaximoSource,
    site_id: str,
    maximo_site: str,
    commit: bool = True,
    limit_problems: int = 100,
) -> dict:
    """Import for real, or with `commit=False` run it and undo it: a faithful preview.

    The numbers of a preview are exactly what the import would do, because it is the same run;
    the site data and its audit trail are put back afterwards.
    """
    before = None
    if not commit:
        before = (copy_graph(store.graph(site_graph(site_id))), copy_graph(store.graph(audit_graph(site_id))))
    try:
        report = _import(store, source, site_id, maximo_site, limit_problems)
    except Exception:
        if before:
            _restore(store, site_id, before)
        raise
    if before:
        _restore(store, site_id, before)
    return {**report, "committed": commit}


def _restore(store: TripleStore, site_id: str, before: tuple) -> None:
    store.replace_graph(site_graph(site_id), before[0])
    store.replace_graph(audit_graph(site_id), before[1])


def _import(store: TripleStore, source: MaximoSource, site_id: str, maximo_site: str, limit_problems: int) -> dict:
    missing = missing_in_published(store, source)
    if missing:
        names = ", ".join(sorted({m["label"] for m in missing})[:8])
        raise OntologyError(
            f"The published ontology is not ready for the Maximo import (missing: {names}). "
            "Run 'Prepare ontology', review and publish the draft, then import again."
        )

    onto, inst = OntologyService(store), InstanceService(store)
    shapes = store.graph(G_PUBLISHED)
    g = store.graph(site_graph(site_id))
    m = _Mapping(shapes)

    problems: list[str] = []
    report = {obj: {"created": 0, "updated": 0, "unchanged": 0, "errors": 0} for obj in BASE_CLASS}
    links = {"added": 0, "removed": 0, "errors": 0}

    def problem(text: str) -> None:
        if len(problems) < limit_problems:
            problems.append(text)

    id_attr = {obj: m.attribute(m.base[obj], EASY.maximoField, ID_FIELD) for obj in BASE_CLASS}
    index: dict[str, dict[str, URIRef]] = {obj: {} for obj in BASE_CLASS}
    for obj, pred in id_attr.items():
        for s, o in g.subject_objects(pred):
            index[obj][str(o)] = s

    # Specification definitions per classification, including inherited ones, by assetattrid.
    classifications = {str(c["classstructureid"]): c for c in source.classifications()}

    def spec_ids(classstructureid: str) -> dict[str, dict]:
        out: dict[str, dict] = {}
        node = classifications.get(classstructureid)
        while node is not None:
            for spec in node.get("classspec") or []:
                out.setdefault(spec["assetattrid"], spec)
            node = classifications.get(str(node.get("parent") or ""))
        return out

    records: dict[str, list[dict]] = {
        "LOCATION": source.locations(), "ASSET": source.assets(), "WORKORDER": source.workorders(),
    }
    for obj in records:
        records[obj] = [r for r in records[obj] if r.get("siteid") == maximo_site]

    def converted(obj: str, cls: URIRef, rec: dict, datatypes: dict[str, str]) -> dict[URIRef, object]:
        desired: dict[URIRef, object] = {}
        for field, _, _, _ in BASE_ATTRIBUTES[obj]:
            attr = m.attribute(cls, EASY.maximoField, field)
            if attr is None:
                continue
            value = f"{maximo_site}/{rec[KEY_FIELD[obj]]}" if field == ID_FIELD else rec.get(field)
            if datatypes.get(str(attr)) == "date":
                value = _date(value)
            desired[attr] = None if value in (None, "") else value
        if obj == "ASSET" and rec.get("classstructureid"):
            values = {v["assetattrid"]: v for v in rec.get("assetspec") or []}
            for attrid in spec_ids(str(rec["classstructureid"])):
                attr = m.attribute(cls, EASY.maximoSpec, attrid)
                if attr is None:
                    continue
                v = values.get(attrid)
                raw = None if v is None else (v.get("numvalue") if v.get("numvalue") is not None else v.get("alnvalue"))
                desired[attr] = raw
        return desired

    managed: dict[str, dict[str, URIRef]] = {obj: {} for obj in BASE_CLASS}  # present in this feed
    by_id: dict[str, dict[str, dict]] = {obj: {} for obj in BASE_CLASS}
    for obj in ("LOCATION", "ASSET", "WORKORDER"):
        for rec in records[obj]:
            key = str(rec[KEY_FIELD[obj]])
            mid = f"{maximo_site}/{key}"
            cls = m.base[obj]
            if obj == "ASSET" and rec.get("classstructureid"):
                cls = m.classification(str(rec["classstructureid"])) or cls
            datatypes = {a.uri: a.datatype for a in onto.list_attributes(str(cls))}
            desired = converted(obj, cls, rec, datatypes)
            try:
                if mid in index[obj]:
                    uri = index[obj][mid]
                    if cls not in set(g.objects(uri, RDF.type)):
                        problem(f"{obj} {key}: its classification changed in Maximo; the instance keeps its old class")
                    current = {p: str(o) for p, o in g.predicate_objects(uri) if isinstance(o, Literal)}
                    changed: dict[str, object | None] = {}
                    for attr, value in desired.items():
                        new = None if value is None else str(_literal(value, DATATYPES[datatypes[str(attr)]]))
                        if current.get(attr) != new:
                            changed[str(attr)] = value
                    if changed:
                        inst.update(site_id, str(uri), changed)
                        report[obj]["updated"] += 1
                    else:
                        report[obj]["unchanged"] += 1
                else:
                    values = {str(a): v for a, v in desired.items() if v is not None}
                    result = inst.create(site_id, str(cls), values)
                    uri = URIRef(result.uri)
                    index[obj][mid] = uri
                    report[obj]["created"] += 1
                managed[obj][mid] = uri
                by_id[obj][mid] = rec
            except ValidationFailed as e:
                report[obj]["errors"] += 1
                problem(f"{obj} {key}: {'; '.join(e.violations)}")

    # Links: make them match Maximo for every record seen in this feed.
    for key, (domain, rng, field) in RELATION_KEY.items():
        rel = m.relation[key]
        for mid, src in managed[domain].items():
            rec = by_id[domain][mid]
            rec_key = str(rec[KEY_FIELD[domain]])
            target_key = rec.get(field)
            want = None
            if target_key not in (None, ""):
                want = index[rng].get(f"{maximo_site}/{target_key}")
                if want is None:
                    problem(f"{domain} {rec_key}: {field} '{target_key}' was not found")
            have = set(g.objects(src, rel))
            try:
                for old in have - ({want} if want else set()):
                    inst.unlink(site_id, str(src), str(rel), str(old))
                    links["removed"] += 1
                if want is not None and want not in have:
                    inst.link(site_id, str(src), str(rel), str(want))
                    links["added"] += 1
            except ValidationFailed as e:
                links["errors"] += 1
                problem(f"{domain} {rec_key} ({key}): {'; '.join(e.violations)}")

    gone = sum(
        1 for obj in BASE_CLASS for mid in index[obj] if mid.startswith(f"{maximo_site}/") and mid not in managed[obj]
    )
    return {
        "site": site_id,
        "maximo_site": maximo_site,
        "objects": report,
        "links": links,
        "missing_in_source": gone,
        "problems": problems,
    }


def status(store: TripleStore, source: MaximoSource) -> dict:
    missing = missing_in_published(store, source)
    return {
        "source": source.description,
        "counts": {
            "locations": len(source.locations()),
            "classifications": len(source.classifications()),
            "assets": len(source.assets()),
            "workorders": len(source.workorders()),
        },
        "maximo_sites": sorted({r.get("siteid") for r in source.assets() + source.locations() if r.get("siteid")}),
        "ready": not missing,
        "missing": [f"{m['kind']}: {m['label']}" for m in missing],
    }

