"""Ontology service: one shared draft, publish creates a new version.

Classes are stored as `owl:Class` + `sh:NodeShape` (implicit class targeting).
Attributes are `owl:DatatypeProperty` plus an `sh:property` shape on the class.
Everything is plain OWL/SHACL; no internal vocabulary besides `easy:locked`.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from rdflib import OWL, RDF, RDFS, XSD, Literal, URIRef

from .auth import current_actor
from .namespaces import EASY, G_DRAFT, G_HISTORY, G_PUBLISHED, SH, SITE_PREFIX, new_uri, version_graph
from .store import TripleStore, copy_graph

DATATYPES = {
    "string": XSD.string,
    "integer": XSD.integer,
    "decimal": XSD.decimal,
    "boolean": XSD.boolean,
    "date": XSD.date,
}


class OntologyError(ValueError):
    pass


@dataclass(frozen=True)
class ClassInfo:
    uri: str
    label: str
    parent: str | None
    deprecated: bool = False


@dataclass(frozen=True)
class AttributeInfo:
    uri: str
    label: str
    datatype: str
    required: bool
    deprecated: bool = False
    identifier: bool = False  # the attribute that names an instance (Excel links, messages, lists)


@dataclass(frozen=True)
class RelationInfo:
    uri: str
    label: str
    range: str
    single: bool
    inverse_label: str | None
    attributes: tuple[AttributeInfo, ...] = ()
    deprecated: bool = False


_UNSET: Any = object()


def _flag(g, uri: URIRef) -> bool:
    return (uri, EASY.deprecated, Literal(True)) in g


def _label(g, uri: URIRef) -> str:
    return str(next(g.objects(uri, RDFS.label), ""))


def _set_label(g, uri: URIRef, text: str, lang: str = "en") -> None:
    for old in [o for o in g.objects(uri, RDFS.label) if getattr(o, "language", None) == lang]:
        g.remove((uri, RDFS.label, old))
    g.add((uri, RDFS.label, Literal(text, lang=lang)))


def _kind(g, uri: URIRef) -> str | None:
    """class | attribute | relation, or None (also for hidden link classes and inverse properties)."""
    if (uri, RDF.type, OWL.Class) in g and (uri, EASY.linkOf, None) not in g:
        return "class"
    if (uri, RDF.type, OWL.DatatypeProperty) in g:
        return "attribute"
    if (uri, RDF.type, OWL.ObjectProperty) in g and (None, SH.path, uri) in g:
        return "relation"
    return None


def _shapes_for(g, path: URIRef) -> list[tuple[URIRef, Any]]:
    """(class, shape) pairs for every property shape with this path."""
    return [(c, sh) for sh in g.subjects(SH.path, path) for c in g.subjects(SH.property, sh)]


def _next_position(g, cls: URIRef) -> Literal:
    """Creation order of members of a class, kept so the UI can show them stably."""
    used = [int(next(g.objects(sh, EASY.position), -1)) for sh in g.objects(cls, SH.property)]
    return Literal(max(used, default=-1) + 1)


def superclasses(g, cls: URIRef) -> set[URIRef]:
    """`cls` and all its ancestors in `g` (follows rdfs:subClassOf)."""
    seen: set[URIRef] = set()
    todo = [cls]
    while todo:
        c = todo.pop()
        if c in seen:
            continue
        seen.add(c)
        todo.extend(g.objects(c, RDFS.subClassOf))
    return seen


class OntologyService:
    def __init__(self, store: TripleStore) -> None:
        self.store = store

    # -- draft -----------------------------------------------------------

    def ensure_draft(self) -> None:
        """Start the draft as a copy of the published ontology if none exists."""
        draft = self.store.graph(G_DRAFT)
        if len(draft) == 0:
            self.store.replace_graph(G_DRAFT, self.store.graph(G_PUBLISHED))

    def discard_draft(self) -> None:
        self.store.clear_graph(G_DRAFT)

    def create_class(self, label: str, parent: str | None = None, lang: str = "en") -> str:
        self.ensure_draft()
        g = self.store.graph(G_DRAFT)
        if parent is not None and (URIRef(parent), RDF.type, OWL.Class) not in g:
            raise OntologyError(f"Unknown parent class: {parent}")
        if parent is not None and _flag(g, URIRef(parent)):
            raise OntologyError("The parent class is deprecated")
        cls = new_uri(str(uuid.uuid4()))
        g.add((cls, RDF.type, OWL.Class))
        g.add((cls, RDF.type, SH.NodeShape))
        g.add((cls, RDFS.label, Literal(label, lang=lang)))
        if parent is not None:
            g.add((cls, RDFS.subClassOf, URIRef(parent)))
        return str(cls)

    def add_attribute(
        self,
        class_uri: str,
        label: str,
        datatype: str,
        required: bool = False,
        lang: str = "en",
    ) -> str:
        if datatype not in DATATYPES:
            raise OntologyError(f"Unsupported datatype: {datatype}")
        self.ensure_draft()
        g = self.store.graph(G_DRAFT)
        cls = URIRef(class_uri)
        if (cls, RDF.type, OWL.Class) not in g:
            raise OntologyError(f"Unknown class: {class_uri}")
        if (cls, EASY.locked, Literal(True)) in g:
            raise OntologyError("Core classes are locked; extend them with a subclass")
        if _flag(g, cls):
            raise OntologyError("The class is deprecated and cannot get new attributes")

        prop = new_uri(str(uuid.uuid4()))
        g.add((prop, RDF.type, OWL.DatatypeProperty))
        g.add((prop, RDFS.label, Literal(label, lang=lang)))
        g.add((prop, RDFS.domain, cls))
        g.add((prop, RDFS.range, DATATYPES[datatype]))

        shape = new_uri(str(uuid.uuid4()))
        position = _next_position(g, cls)
        g.add((cls, SH.property, shape))
        g.add((shape, SH.path, prop))
        g.add((shape, SH.datatype, DATATYPES[datatype]))
        g.add((shape, SH.maxCount, Literal(1)))
        g.add((shape, EASY.position, position))
        if required:
            # Missing required values only warn. This lives in its own shape: a severity on the
            # datatype shape would also downgrade wrong-type values from blocking to a warning.
            required_shape = new_uri(str(uuid.uuid4()))
            g.add((cls, SH.property, required_shape))
            g.add((required_shape, SH.path, prop))
            g.add((required_shape, SH.minCount, Literal(1)))
            g.add((required_shape, SH.severity, SH.Warning))
        return str(prop)

    def add_relation(
        self,
        domain_uri: str,
        label: str,
        range_uri: str,
        single: bool = False,
        inverse_label: str | None = None,
        lang: str = "en",
    ) -> str:
        """Relation from instances of `domain` to instances of `range`.

        `single` limits each source to one target. An optional inverse is stored as a second
        property linked with owl:inverseOf and is only used when reading (never materialized).
        """
        self.ensure_draft()
        g = self.store.graph(G_DRAFT)
        domain, rng = URIRef(domain_uri), URIRef(range_uri)
        for c in (domain, rng):
            if (c, RDF.type, OWL.Class) not in g:
                raise OntologyError(f"Unknown class: {c}")
        if (domain, EASY.locked, Literal(True)) in g:
            raise OntologyError("Core classes are locked; extend them with a subclass")
        if _flag(g, domain) or _flag(g, rng):
            raise OntologyError("A deprecated class cannot be used in new relations")

        prop = new_uri(str(uuid.uuid4()))
        g.add((prop, RDF.type, OWL.ObjectProperty))
        g.add((prop, RDFS.label, Literal(label, lang=lang)))
        g.add((prop, RDFS.domain, domain))
        g.add((prop, RDFS.range, rng))

        shape = new_uri(str(uuid.uuid4()))
        position = _next_position(g, domain)
        g.add((domain, SH.property, shape))
        g.add((shape, SH.path, prop))
        g.add((shape, SH["class"], rng))
        g.add((shape, EASY.position, position))
        if single:
            g.add((shape, SH.maxCount, Literal(1)))

        if inverse_label:
            inv = new_uri(str(uuid.uuid4()))
            g.add((inv, RDF.type, OWL.ObjectProperty))
            g.add((inv, RDFS.label, Literal(inverse_label, lang=lang)))
            g.add((inv, RDFS.domain, rng))
            g.add((inv, RDFS.range, domain))
            g.add((inv, OWL.inverseOf, prop))
            g.add((prop, OWL.inverseOf, inv))
        return str(prop)

    def annotate(self, element_uri: str, predicate: URIRef, value: str) -> None:
        """Attach a plain annotation (e.g. which Maximo field an attribute comes from) in the draft."""
        self.ensure_draft()
        self.store.graph(G_DRAFT).add((URIRef(element_uri), predicate, Literal(value)))

    def add_relation_attribute(
        self,
        relation_uri: str,
        label: str,
        datatype: str,
        required: bool = False,
        lang: str = "en",
    ) -> str:
        """Attribute carried by each link of a relation (e.g. `since` on `installed at`).

        Stored on a generated, hidden "link class" (n-ary pattern): the first attribute creates
        it, later ones reuse it. Users never see or select the link class.
        """
        self.ensure_draft()
        g = self.store.graph(G_DRAFT)
        rel = URIRef(relation_uri)
        # Only a relation that has a shape on a class is a main relation (inverses have none).
        if (None, SH.path, rel) not in g:
            raise OntologyError(f"Unknown relation: {relation_uri}")
        link_class = next(g.objects(rel, EASY.linkClass), None)
        if link_class is None:
            name = next(g.objects(rel, RDFS.label), Literal("relation"))
            link_class = URIRef(self.create_class(f"{name} (link)"))
            g.add((rel, EASY.linkClass, link_class))
            g.add((link_class, EASY.linkOf, rel))
        return self.add_attribute(str(link_class), label, datatype, required, lang)

    def publish(self, note: str | None = None) -> int:
        """Promote the draft to the published ontology. Returns the new version number.

        Every version is kept: a full copy of the ontology plus a record of who published it,
        when, the optional `note` and what changed (see `versions` and `diff_versions`).
        """
        g = self.store.graph(G_DRAFT)
        if len(g) == 0:
            raise OntologyError("Nothing to publish: draft is empty")
        preview = self.preview_publish()
        if preview["blockers"]:
            raise OntologyError("Cannot publish: " + "; ".join(preview["blockers"]))
        restored = next(g.objects(URIRef("urn:ontology:version"), EASY.restoredFrom), None)
        if restored is not None and not (note and note.strip()):
            note = f"Restored from version {int(restored)}"
        self.store.replace_graph(G_PUBLISHED, g)
        self.store.clear_graph(G_DRAFT)
        published = self.store.graph(G_PUBLISHED)
        meta = URIRef("urn:ontology:version")
        current = next(published.objects(meta, EASY.version), None)
        version = int(current) + 1 if current is not None else 1
        published.remove((meta, EASY.version, None))
        published.remove((meta, EASY.restoredFrom, None))
        published.add((meta, EASY.version, Literal(version)))
        self._record_version(version, note, preview["changes"])
        return version

    # -- version history -----------------------------------------------------

    def _record_version(self, version: int, note: str | None, changes: list[dict]) -> None:
        self.store.replace_graph(version_graph(version), self.store.graph(G_PUBLISHED))
        summary = [
            {k: c[k] for k in ("uri", "kind", "label", "owner", "change", "details")} for c in changes
        ]
        history = self.store.graph(G_HISTORY)
        record = new_uri(str(uuid.uuid4()))
        when = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        history.add((record, EASY.versionNumber, Literal(version)))
        history.add((record, EASY.at, Literal(when, datatype=XSD.dateTime)))
        history.add((record, EASY.actor, Literal(current_actor())))
        if note and note.strip():
            history.add((record, EASY.note, Literal(note.strip())))
        history.add((record, EASY.detail, Literal(json.dumps(summary, sort_keys=True))))

    def restore_version(self, number: int) -> None:
        """Start a new draft whose content is that of an old version.

        Nothing is published: the usual review decides. Publishing records a NEW version with the
        old content, and is blocked, with the reasons, if data now uses something the old version
        did not have (the same impact analysis as for any change). History is never rewritten.
        """
        if len(self.store.graph(G_DRAFT)) > 0:
            raise OntologyError("A draft is in progress: publish or discard it before restoring an old version")
        current = self.current_version()
        if number == current:
            raise OntologyError("That is already the published version")
        old = copy_graph(self._graph_of_version(number))
        meta = URIRef("urn:ontology:version")
        old.remove((meta, EASY.version, None))
        old.add((meta, EASY.version, Literal(current)))  # publishing numbers from the latest, not from the old one
        old.add((meta, EASY.restoredFrom, Literal(number)))
        self.store.replace_graph(G_DRAFT, old)

    def current_version(self) -> int | None:
        value = next(self.store.graph(G_PUBLISHED).objects(URIRef("urn:ontology:version"), EASY.version), None)
        return int(value) if value is not None else None

    def versions(self) -> list[dict]:
        """Published versions, newest first, with who/when/why and a count of what changed."""
        history = self.store.graph(G_HISTORY)
        out = []
        for record in history.subjects(EASY.versionNumber, None):
            changes = json.loads(str(next(history.objects(record, EASY.detail), "[]")))
            count = lambda kind: sum(1 for c in changes if c["change"] == kind)
            out.append(
                {
                    "version": int(next(history.objects(record, EASY.versionNumber))),
                    "at": str(next(history.objects(record, EASY.at), "")),
                    "actor": str(next(history.objects(record, EASY.actor), "")),
                    "note": str(next(history.objects(record, EASY.note), "")),
                    "added": count("added"), "changed": count("changed"), "removed": count("removed"),
                    "changes": changes,
                }
            )
        current = self.current_version()
        if current is not None and current not in {v["version"] for v in out}:
            # Published before history was recorded: only the live copy is known.
            out.append({"version": current, "at": "", "actor": "", "note": "Published before history was recorded",
                        "added": 0, "changed": 0, "removed": 0, "changes": []})
        return sorted(out, key=lambda v: v["version"], reverse=True)

    def _graph_of_version(self, number: int):
        if number == self.current_version():
            return self.store.graph(G_PUBLISHED)  # always the real thing
        g = self.store.graph(version_graph(number))
        if len(g) == 0:
            raise OntologyError(f"Version {number} is not available")
        return g

    def diff_versions(self, older: int, newer: int) -> list[dict]:
        """What changed between two published versions (any pair, in either order)."""
        before = self._snapshot(self._graph_of_version(older))
        after = self._snapshot(self._graph_of_version(newer))
        changes = []
        for uri in sorted(set(before) | set(after), key=lambda u: (after.get(u) or before[u])["label"].lower()):
            b, a = before.get(uri), after.get(uri)
            if b is None:
                changes.append({"uri": uri, **a, "change": "added", "details": []})
            elif a is None:
                changes.append({"uri": uri, **b, "change": "removed", "details": ["deleted"]})
            else:
                details = self._describe_changes(b, a)
                if details:
                    changes.append({"uri": uri, **a, "change": "changed", "details": details})
        return changes

    # -- reads -----------------------------------------------------------

    def _read_graph(self, draft: bool):
        use_draft = draft and len(self.store.graph(G_DRAFT)) > 0
        return self.store.graph(G_DRAFT if use_draft else G_PUBLISHED), use_draft

    @staticmethod
    def _attributes(g, cls: URIRef, inherited: bool) -> list[AttributeInfo]:
        if inherited:
            # Ancestors first, so inherited attributes come before the class's own.
            order, queue = [], [cls]
            while queue:
                c = queue.pop(0)
                if c not in order:
                    order.append(c)
                    queue.extend(g.objects(c, RDFS.subClassOf))
            classes = list(reversed(order))
        else:
            classes = [cls]
        out = []
        for c in classes:
            shapes = list(g.objects(c, SH.property))
            required = {next(g.objects(sh, SH.path)) for sh in shapes if (sh, SH.minCount, None) in g}
            shapes.sort(key=lambda sh: int(next(g.objects(sh, EASY.position), 0)))
            for shape in shapes:
                dt = next(g.objects(shape, SH.datatype), None)
                if dt is None:  # relation shape, or the "required" shape of an attribute
                    continue
                path = next(g.objects(shape, SH.path))
                out.append(
                    AttributeInfo(
                        str(path),
                        str(next(g.objects(path, RDFS.label), "")),
                        next(k for k, v in DATATYPES.items() if v == dt),
                        path in required,
                        _flag(g, path),
                        (path, EASY.identifier, Literal(True)) in g,
                    )
                )
        return out

    @classmethod
    def _relations(cls, g, class_uri: URIRef, inherited: bool) -> list[RelationInfo]:
        classes = superclasses(g, class_uri) if inherited else {class_uri}
        out = []
        for c in classes:
            for shape in g.objects(c, SH.property):
                rng = next(g.objects(shape, SH["class"]), None)
                if rng is None:
                    continue
                path = next(g.objects(shape, SH.path))
                inv = next(g.objects(path, OWL.inverseOf), None)
                link_class = next(g.objects(path, EASY.linkClass), None)
                out.append(
                    RelationInfo(
                        str(path),
                        str(next(g.objects(path, RDFS.label), "")),
                        str(rng),
                        (shape, SH.maxCount, None) in g,
                        str(next(g.objects(inv, RDFS.label), "")) if inv else None,
                        tuple(cls._attributes(g, link_class, inherited=False)) if link_class else (),
                        _flag(g, path),
                    )
                )
        return sorted(out, key=lambda r: r.label)

    def list_classes(self, draft: bool = False) -> list[ClassInfo]:
        return self.list_classes_in(self._read_graph(draft)[0])

    def list_attributes(self, class_uri: str) -> list[AttributeInfo]:
        """Attributes of a class, including inherited ones, from the published ontology."""
        return self._attributes(self.store.graph(G_PUBLISHED), URIRef(class_uri), inherited=True)

    def list_relations(self, class_uri: str) -> list[RelationInfo]:
        """Relations a class can start, including inherited ones (published ontology)."""
        return self._relations(self.store.graph(G_PUBLISHED), URIRef(class_uri), inherited=True)

    def relation_attributes(self, relation_uri: str) -> list[AttributeInfo]:
        """Attributes carried by links of a relation (published ontology)."""
        g = self.store.graph(G_PUBLISHED)
        link_class = next(g.objects(URIRef(relation_uri), EASY.linkClass), None)
        return self._attributes(g, link_class, inherited=False) if link_class else []

    def describe(self, draft: bool = True) -> dict:
        """Classes with their own (not inherited) attributes and relations.

        Shows the draft when one exists, otherwise the published version (`draft: False`).
        """
        g, is_draft = self._read_graph(draft)
        classes = []
        for info in self.list_classes_in(g):
            cls = URIRef(info.uri)
            classes.append(
                {
                    **asdict(info),
                    "attributes": [asdict(a) for a in self._attributes(g, cls, inherited=False)],
                    "relations": [asdict(r) for r in self._relations(g, cls, inherited=False)],
                }
            )
        return {"draft": is_draft, "classes": classes}

    def list_classes_in(self, g) -> list[ClassInfo]:
        out = []
        for cls in g.subjects(RDF.type, OWL.Class):
            if (cls, EASY.linkOf, None) in g:
                continue
            label = next(g.objects(cls, RDFS.label), Literal(""))
            parent = next(g.objects(cls, RDFS.subClassOf), None)
            out.append(ClassInfo(str(cls), str(label), str(parent) if parent else None, _flag(g, cls)))
        return sorted(out, key=lambda c: c.label)

    # -- editing -----------------------------------------------------------

    def _draft_element(self, uri: str, *kinds: str) -> tuple[Any, URIRef, str]:
        """The draft graph, the element and its kind; starts a draft if there is none."""
        element = URIRef(uri)
        base, _ = self._read_graph(True)
        kind = _kind(base, element)
        if kind not in kinds:
            raise OntologyError(f"Unknown {' or '.join(kinds)}: {uri}")
        self.ensure_draft()
        return self.store.graph(G_DRAFT), element, kind

    @staticmethod
    def _check_not_locked(g, cls: URIRef) -> None:
        if (cls, EASY.locked, Literal(True)) in g:
            raise OntologyError("Core classes are locked; extend them with a subclass")

    @staticmethod
    def _owner(g, prop: URIRef) -> URIRef:
        owners = _shapes_for(g, prop)
        return owners[0][0] if owners else URIRef("")

    def update_class(self, class_uri: str, label: str | None = None, lang: str = "en") -> None:
        g, cls, _ = self._draft_element(class_uri, "class")
        self._check_not_locked(g, cls)
        if label is not None:
            _set_label(g, cls, label, lang)

    def update_attribute(
        self,
        attribute_uri: str,
        label: str | None = None,
        required: bool | None = None,
        datatype: str | None = None,
        lang: str = "en",
        identifier: bool | None = None,
    ) -> None:
        """Rename, toggle required, mark as identifier, or change the datatype (only while no value is stored)."""
        if datatype is not None and datatype not in DATATYPES:
            raise OntologyError(f"Unsupported datatype: {datatype}")
        g, attr, _ = self._draft_element(attribute_uri, "attribute")
        owners = _shapes_for(g, attr)
        owner = owners[0][0] if owners else None
        if owner is not None:
            self._check_not_locked(g, owner)

        if datatype is not None:
            values = self._usage(g, attr)["values"]
            if values:
                raise OntologyError(
                    f"Cannot change the datatype: {values} stored value(s). "
                    "Deprecate this attribute and create a new one."
                )
            for _, shape in owners:
                if (shape, SH.datatype, None) in g:
                    g.remove((shape, SH.datatype, None))
                    g.add((shape, SH.datatype, DATATYPES[datatype]))
            g.remove((attr, RDFS.range, None))
            g.add((attr, RDFS.range, DATATYPES[datatype]))

        if required is not None and owner is not None:
            required_shapes = [sh for _, sh in owners if (sh, SH.minCount, None) in g]
            if required and not required_shapes:
                shape = new_uri(str(uuid.uuid4()))
                g.add((owner, SH.property, shape))
                g.add((shape, SH.path, attr))
                g.add((shape, SH.minCount, Literal(1)))
                g.add((shape, SH.severity, SH.Warning))
            elif not required:
                for shape in required_shapes:
                    g.remove((owner, SH.property, shape))
                    g.remove((shape, None, None))

        if identifier is not None and owner is not None:
            if identifier:  # one identifier per class: the new one replaces the old
                for other in self._attributes(g, owner, inherited=False):
                    g.remove((URIRef(other.uri), EASY.identifier, None))
                g.add((attr, EASY.identifier, Literal(True)))
            else:
                g.remove((attr, EASY.identifier, None))

        if label is not None:
            _set_label(g, attr, label, lang)

    def identifier_attribute(self, class_uri: str) -> AttributeInfo | None:
        """The attribute that names an instance of this class (published ontology).

        The nearest class (itself, then its ancestors) with an attribute flagged as identifier
        wins; without any flag it is the first attribute, so classes work before anyone chooses.
        """
        g = self.store.graph(G_PUBLISHED)
        order, queue = [], [URIRef(class_uri)]
        while queue:
            c = queue.pop(0)
            if c not in order:
                order.append(c)
                queue.extend(g.objects(c, RDFS.subClassOf))
        for c in order:
            for a in self._attributes(g, c, inherited=False):
                if a.identifier and not a.deprecated:
                    return a
        return next((a for a in self._attributes(g, URIRef(class_uri), inherited=True) if not a.deprecated), None)

    def update_relation(
        self,
        relation_uri: str,
        label: str | None = None,
        single: bool | None = None,
        inverse_label: str | None = _UNSET,
        lang: str = "en",
    ) -> None:
        """Rename, change cardinality, or add/rename/remove the inverse label (None removes it)."""
        g, rel, _ = self._draft_element(relation_uri, "relation")
        owners = _shapes_for(g, rel)
        self._check_not_locked(g, owners[0][0])

        if single is not None:
            shape = next(sh for _, sh in owners if (sh, SH["class"], None) in g)
            if single and (shape, SH.maxCount, None) not in g:
                if self._fanout(g, rel) > 1:
                    raise OntologyError(
                        "Cannot limit to one target: some instances already have more than one"
                    )
                g.add((shape, SH.maxCount, Literal(1)))
            elif not single:
                g.remove((shape, SH.maxCount, None))

        if inverse_label is not _UNSET:
            inv = next(g.objects(rel, OWL.inverseOf), None)
            if inverse_label is None or not str(inverse_label).strip():
                if inv is not None:
                    g.remove((inv, None, None))
                    g.remove((rel, OWL.inverseOf, None))
            elif inv is not None:
                _set_label(g, inv, str(inverse_label), lang)
            else:
                domain = next(g.objects(rel, RDFS.domain))
                rng = next(g.objects(rel, RDFS.range))
                inv = new_uri(str(uuid.uuid4()))
                g.add((inv, RDF.type, OWL.ObjectProperty))
                g.add((inv, RDFS.label, Literal(str(inverse_label), lang=lang)))
                g.add((inv, RDFS.domain, rng))
                g.add((inv, RDFS.range, domain))
                g.add((inv, OWL.inverseOf, rel))
                g.add((rel, OWL.inverseOf, inv))

        if label is not None:
            _set_label(g, rel, label, lang)

    def deprecate(self, element_uri: str, deprecated: bool = True) -> None:
        """Forbid new uses of a class, attribute or relation. Existing data stays readable."""
        g, element, kind = self._draft_element(element_uri, "class", "attribute", "relation")
        if kind == "class":
            self._check_not_locked(g, element)
        if deprecated:
            g.add((element, EASY.deprecated, Literal(True)))
        else:
            g.remove((element, EASY.deprecated, None))

    # -- deletion ----------------------------------------------------------

    @staticmethod
    def _remove_property(g, prop: URIRef) -> None:
        for cls, shape in _shapes_for(g, prop):
            g.remove((cls, SH.property, shape))
            g.remove((shape, None, None))
        g.remove((prop, None, None))

    def _remove_relation(self, g, rel: URIRef) -> None:
        inv = next(g.objects(rel, OWL.inverseOf), None)
        link_class = next(g.objects(rel, EASY.linkClass), None)
        if link_class is not None:
            for attr in [a.uri for a in self._attributes(g, link_class, inherited=False)]:
                self._remove_property(g, URIRef(attr))
            g.remove((link_class, None, None))
        if inv is not None:
            g.remove((inv, None, None))
        self._remove_property(g, rel)

    def delete_element(self, element_uri: str) -> None:
        """Delete a class, attribute or relation that nothing uses. Otherwise deprecate it."""
        g, element, kind = self._draft_element(element_uri, "class", "attribute", "relation")
        owners = _shapes_for(g, element)
        if owners:
            self._check_not_locked(g, owners[0][0])
        report = self._usage(g, element)
        blockers = self._delete_blockers(report)
        if blockers:
            raise OntologyError(
                f"Cannot delete '{report['label']}': {'; '.join(blockers)}. Deprecate it instead."
            )
        if kind == "attribute":
            self._remove_property(g, element)
        elif kind == "relation":
            self._remove_relation(g, element)
        else:
            self._check_not_locked(g, element)
            for attr in self._attributes(g, element, inherited=False):
                self._remove_property(g, URIRef(attr.uri))
            for relation in self._relations(g, element, inherited=False):
                self._remove_relation(g, URIRef(relation.uri))
            g.remove((element, None, None))

    # -- impact ------------------------------------------------------------

    def _site_graphs(self) -> list:
        return [self.store.graph(n) for n in self.store.graph_names() if str(n).startswith(SITE_PREFIX)]

    def _fanout(self, g, rel: URIRef) -> int:
        """Largest number of targets any single source has for this relation."""
        best = 0
        for sg in self._site_graphs():
            counts: dict = {}
            for src, _, _ in sg.triples((None, rel, None)):
                counts[src] = counts.get(src, 0) + 1
            best = max([best, *counts.values()])
        return best

    def _usage(self, g, uri: URIRef) -> dict:
        """What stored data and structure depend on an element (data counted in all sites)."""
        if (uri, RDF.type, EASY.ActionType) in g:  # an action type owns no data
            return {"uri": str(uri), "kind": "action", "label": _label(g, uri),
                    "instances": 0, "values": 0, "links": 0}
        kind = _kind(g, uri)
        if kind is None:
            raise OntologyError(f"Unknown element: {uri}")
        sites = self._site_graphs()
        from .action_defs import referencing  # circular at import time

        out: dict = {"uri": str(uri), "kind": kind, "label": _label(g, uri),
                     "instances": 0, "values": 0, "links": 0, "actions": referencing(g, uri)}
        if kind == "class":
            family = {c for c in g.subjects(RDF.type, OWL.Class) if uri in superclasses(g, c)}
            out["instances"] = len({s for sg in sites for c in family for s in sg.subjects(RDF.type, c)})
            out["subclasses"] = sorted(_label(g, c) for c in g.subjects(RDFS.subClassOf, uri))
            out["referenced_by"] = sorted(
                f"{_label(g, next(g.objects(shape, SH.path)))} ({_label(g, owner)})"
                for shape in g.subjects(SH["class"], uri)
                for owner in g.subjects(SH.property, shape)
                if owner != uri
            )
        elif kind == "attribute":
            out["values"] = sum(1 for sg in sites for _ in sg.triples((None, uri, None)))
        else:
            out["links"] = sum(1 for sg in sites for _ in sg.triples((None, uri, None)))
        return out

    @staticmethod
    def _delete_blockers(u: dict) -> list[str]:
        blockers = []
        if u["instances"]:
            blockers.append(f"{u['instances']} instance(s) use it")
        if u["values"]:
            blockers.append(f"{u['values']} stored value(s)")
        if u["links"]:
            blockers.append(f"{u['links']} link(s) exist")
        if u.get("subclasses"):
            blockers.append("it has subclasses: " + ", ".join(u["subclasses"]))
        if u.get("referenced_by"):
            blockers.append("it is the target of " + ", ".join(u["referenced_by"]))
        if u.get("actions"):
            blockers.append("action type(s) use it: " + ", ".join(u["actions"]))
        return blockers

    def usage(self, element_uri: str) -> dict:
        """Impact of changing or removing an element, plus whether it can be deleted."""
        g, _ = self._read_graph(True)
        report = self._usage(g, URIRef(element_uri))
        report["blockers"] = self._delete_blockers(report)
        report["can_delete"] = not report["blockers"]
        return report

    # -- publish preview ---------------------------------------------------

    @classmethod
    def _snapshot(cls, g) -> dict[str, dict]:
        """Every user-visible element of a graph, keyed by URI, for diffing versions."""
        snap: dict[str, dict] = {}
        for c in g.subjects(RDF.type, OWL.Class):
            link_of = next(g.objects(c, EASY.linkOf), None)
            if link_of is None:
                parent = next(g.objects(c, RDFS.subClassOf), None)
                snap[str(c)] = {
                    "kind": "class", "label": _label(g, c), "owner": None,
                    "deprecated": _flag(g, c), "parent": str(parent) if parent else None,
                }
                owner = _label(g, c)
                attr_kind = "attribute"
            else:
                owner, attr_kind = f"{_label(g, link_of)} (relation)", "relation attribute"
            for a in cls._attributes(g, c, inherited=False):
                snap[a.uri] = {
                    "kind": attr_kind, "label": a.label, "owner": owner,
                    "deprecated": a.deprecated, "datatype": a.datatype, "required": a.required,
                    "identifier": a.identifier,
                }
            if link_of is None:
                for r in cls._relations(g, c, inherited=False):
                    snap[r.uri] = {
                        "kind": "relation", "label": r.label, "owner": owner,
                        "deprecated": r.deprecated, "range": r.range, "single": r.single,
                        "inverse_label": r.inverse_label,
                    }
        for action in g.subjects(RDF.type, EASY.ActionType):
            definition = str(next(g.objects(action, EASY.definition), ""))
            snap[str(action)] = {
                "kind": "action", "label": _label(g, action), "owner": None,
                "deprecated": _flag(g, action),
                "role": str(next(g.objects(action, EASY.requiredRole), "")),
                "definition": hashlib.sha1(definition.encode()).hexdigest(),
            }
        return snap

    @staticmethod
    def _describe_changes(before: dict, after: dict) -> list[str]:
        details = []
        if before["label"] != after["label"]:
            details.append(f"renamed '{before['label']}' to '{after['label']}'")
        if before["deprecated"] != after["deprecated"]:
            details.append("deprecated" if after["deprecated"] else "restored")
        for key, text in (("datatype", "datatype"), ("required", "required"), ("single", "single target"),
                          ("inverse_label", "inverse label"), ("range", "target class"), ("parent", "parent class"),
                          ("role", "required role"), ("identifier", "identifier")):
            if before.get(key) != after.get(key):
                details.append(f"{text}: {before.get(key)} -> {after.get(key)}")
        if before.get("definition") != after.get("definition"):
            details.append("definition changed")
        return details

    def preview_publish(self) -> dict:
        """Changes between published and draft, the data each one touches, and what blocks publishing."""
        draft = self.store.graph(G_DRAFT)
        if len(draft) == 0:
            return {"has_draft": False, "changes": [], "blockers": []}
        published = self.store.graph(G_PUBLISHED)
        before, after = self._snapshot(published), self._snapshot(draft)
        changes, blockers = [], []
        for uri in sorted(set(before) | set(after), key=lambda u: (after.get(u) or before[u])["label"]):
            b, a = before.get(uri), after.get(uri)
            element = URIRef(uri)
            if a is not None and b is None:
                changes.append({"uri": uri, **a, "change": "added", "details": [], "usage": {}})
                continue
            if b is not None and a is None:
                u = self._usage(published, element)
                changes.append({"uri": uri, **b, "change": "removed", "details": ["deleted"],
                                "usage": {k: u[k] for k in ("instances", "values", "links")}})
                if u["instances"] or u["values"] or u["links"]:
                    blockers.append(
                        f"'{b['label']}' was deleted but is now used by "
                        f"{u['instances']} instance(s), {u['values']} value(s), {u['links']} link(s)"
                    )
                continue
            details = self._describe_changes(b, a)
            if not details:
                continue
            u = self._usage(draft, element)
            changes.append({"uri": uri, **a, "change": "changed", "details": details,
                            "usage": {k: u[k] for k in ("instances", "values", "links")}})
            if b.get("datatype") != a.get("datatype") and u["values"]:
                blockers.append(
                    f"'{a['label']}': the datatype changed but {u['values']} value(s) are stored"
                )
            if a.get("single") and not b.get("single") and self._fanout(draft, element) > 1:
                blockers.append(
                    f"'{a['label']}': limited to one target but some instances have more than one"
                )
        from .action_defs import actions_in, validate  # circular at import time

        for action in actions_in(draft):
            problems = validate(draft, json.loads(str(next(draft.objects(action, EASY.definition), "{}"))), strict=False)
            if problems:
                blockers.append(f"Action '{_label(draft, action)}' is no longer valid: " + "; ".join(problems))
        return {"has_draft": True, "changes": changes, "blockers": blockers}
