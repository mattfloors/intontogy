"""Instance service: create instances validated against the published ontology.

Structural violations (datatype, max cardinality) block saving.
Missing required values come back as warnings.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from rdflib import OWL, RDF, RDFS, XSD, Graph, Literal, URIRef
from pyshacl import validate

from . import audit
from .namespaces import EASY, G_PUBLISHED, SH, new_uri, site_graph
from .ontology import DATATYPES, OntologyError, OntologyService, superclasses
from .store import TripleStore


_MESSAGES = {
    SH.MinCountConstraintComponent: "a value is required",
    SH.MaxCountConstraintComponent: "only one value is allowed",
    SH.DatatypeConstraintComponent: "the value has the wrong type",
    SH.ClassConstraintComponent: "the target is of the wrong class",
}


def _plain(lit: Literal) -> object:
    """Python value for JSON. Dates stay ISO text so they round-trip exactly as entered."""
    return str(lit) if lit.datatype == XSD.date else lit.toPython()


def _literal(value: object, datatype: URIRef) -> Literal:
    """Build a typed literal from its lexical form, so bad input stays ill-typed.

    SHACL then reports it as a datatype violation instead of rdflib raising or coercing.
    """
    if isinstance(value, bool):
        lexical = "true" if value else "false"
    else:
        lexical = str(value)
    return Literal(lexical, datatype=datatype)


class ValidationFailed(ValueError):
    def __init__(self, violations: list[str]) -> None:
        super().__init__("; ".join(violations))
        self.violations = violations


@dataclass
class CreateResult:
    uri: str
    warnings: list[str] = field(default_factory=list)


class InstanceService:
    def __init__(self, store: TripleStore) -> None:
        self.store = store
        self.ontology = OntologyService(store)

    def create(
        self, site_id: str, class_uri: str, values: dict[str, object], dry_run: bool = False
    ) -> CreateResult:
        """`values` maps attribute URI -> python value. With `dry_run`, validate but write nothing."""
        shapes = self.store.graph(G_PUBLISHED)
        cls = URIRef(class_uri)
        if (cls, RDF.type, SH.NodeShape) not in shapes:
            raise OntologyError(f"Unknown class: {class_uri}")
        if (cls, EASY.deprecated, Literal(True)) in shapes:
            raise OntologyError("This class is deprecated and cannot get new instances")

        known = {a.uri: a for a in self.ontology.list_attributes(class_uri)}
        unknown = set(values) - set(known)
        if unknown:
            raise ValidationFailed([f"Unknown attribute: {u}" for u in sorted(unknown)])
        retired = [known[u].label for u in values if known[u].deprecated]
        if retired:
            raise ValidationFailed([f"Attribute '{label}' is deprecated" for label in retired])

        uri = new_uri(str(uuid.uuid4()))
        data = Graph()
        data.add((uri, RDF.type, cls))
        for attr_uri, value in values.items():
            dt = DATATYPES[known[attr_uri].datatype]
            data.add((uri, URIRef(attr_uri), _literal(value, dt)))

        violations, warnings = self._validate(data, shapes)
        if violations:
            raise ValidationFailed(violations)

        if dry_run:
            return CreateResult("", warnings)
        target = self.store.graph(site_graph(site_id))
        for triple in data:
            target.add(triple)
        audit.record(
            self.store, site_id, "create", [str(uri)],
            {"class": class_uri, "values": {a: v for a, v in values.items()}},
        )
        return CreateResult(str(uri), warnings)

    @staticmethod
    def _results(data: Graph, shapes: Graph) -> list[tuple[bool, object, object, str]]:
        """SHACL results as (is_warning, focus_node, path, text).

        An instance of a subclass must also match the shapes of its superclasses. RDFS inference
        would do that but re-closes the whole ontology on every call (hundreds of ms), so the
        implied rdf:type triples are added here instead: same result, a fraction of the cost.
        """
        expanded = Graph()
        for triple in data:
            expanded.add(triple)
        for node, cls in list(data.subject_objects(RDF.type)):
            for sup in superclasses(shapes, cls):
                expanded.add((node, RDF.type, sup))
        _, report, _ = validate(expanded, shacl_graph=shapes, inference="none")
        out = []
        for res in report.subjects(RDF.type, SH.ValidationResult):
            severity = next(report.objects(res, SH.resultSeverity), SH.Violation)
            focus = next(report.objects(res, SH.focusNode), None)
            path = next(report.objects(res, SH.resultPath), None)
            component = next(report.objects(res, SH.sourceConstraintComponent), None)
            message = _MESSAGES.get(component, "the value is not valid")
            name = str(next(shapes.objects(path, RDFS.label), path)) if path else None
            text = f"{name}: {message}" if name else message
            out.append((severity == SH.Warning, focus, path, text))
        return out

    @classmethod
    def _validate(cls, data: Graph, shapes: Graph) -> tuple[list[str], list[str]]:
        results = cls._results(data, shapes)
        return (
            [t for warn, _, _, t in results if not warn],
            [t for warn, _, _, t in results if warn],
        )

    def link(
        self,
        site_id: str,
        source: str,
        relation: str,
        target: str,
        values: dict[str, object] | None = None,
    ) -> list[str]:
        """Create `source --relation--> target`, enforcing domain, range and cardinality.

        `values` fills the relation's own attributes (stored on a hidden link node).
        Returns warnings (missing required relation attributes).
        """
        values = values or {}
        g = self.store.graph(site_graph(site_id))
        shapes = self.store.graph(G_PUBLISHED)
        src, rel, tgt = URIRef(source), URIRef(relation), URIRef(target)

        src_types = set(g.objects(src, RDF.type))
        tgt_types = set(g.objects(tgt, RDF.type))
        if not src_types:
            raise ValidationFailed([f"Unknown instance in this site: {source}"])
        if not tgt_types:
            raise ValidationFailed([f"Unknown instance in this site: {target}"])

        allowed = {r.uri: r for c in src_types for r in self.ontology.list_relations(str(c))}
        if relation not in allowed:
            raise ValidationFailed([f"Relation {relation} cannot start from this instance's class"])
        if URIRef(allowed[relation].range) not in {a for t in tgt_types for a in superclasses(shapes, t)}:
            raise ValidationFailed([f"Target is not an instance of {allowed[relation].range}"])
        if allowed[relation].deprecated:
            raise ValidationFailed([f"Relation '{allowed[relation].label}' is deprecated"])
        if (src, rel, tgt) in g:
            raise ValidationFailed(["These instances are already linked by this relation"])

        # Everything is validated on copies first, so a rejected link never touches the store.
        # Only the source node is judged (its own values and the new link), plus the target's
        # types for the class check: validating the whole site per link would be quadratic.
        candidate = Graph()
        candidate.add((src, rel, tgt))
        for triple in g.triples((src, None, None)):
            candidate.add(triple)
        for _, _, other in list(candidate.triples((src, None, None))):
            if isinstance(other, URIRef):  # every link target is class-checked, not just the new one
                for triple in g.triples((other, RDF.type, None)):
                    candidate.add(triple)
        for triple in g.triples((tgt, RDF.type, None)):
            candidate.add(triple)
        problems = [
            text
            for warn, focus, path, text in self._results(candidate, shapes)
            if not warn and focus == src and path == rel
        ]
        if problems:
            raise ValidationFailed(problems)

        link_node, warnings = self._link_node(shapes, rel, src, tgt, values)
        g.add((src, rel, tgt))
        if link_node is not None:
            for triple in link_node:
                g.add(triple)
        audit.record(
            self.store, site_id, "link", [source, target],
            {"relation": relation, "source": source, "target": target, "values": values},
        )
        return warnings

    # -- editing and deleting ---------------------------------------------------------

    def update(self, site_id: str, instance: str, values: dict[str, object | None]) -> list[str]:
        """Change attribute values. A value of None clears the attribute. Returns warnings."""
        return self.update_checked(site_id, instance, values)[0]

    def update_checked(
        self, site_id: str, instance: str, values: dict[str, object | None], dry_run: bool = False
    ) -> tuple[list[str], bool]:
        """Like `update`, also telling whether anything changed. `dry_run` validates only."""
        g = self.store.graph(site_graph(site_id))
        shapes = self.store.graph(G_PUBLISHED)
        inst = URIRef(instance)
        types = set(g.objects(inst, RDF.type))
        if not types:
            raise ValidationFailed([f"Unknown instance in this site: {instance}"])

        known = {a.uri: a for t in types for a in self.ontology.list_attributes(str(t))}
        unknown = set(values) - set(known)
        if unknown:
            raise ValidationFailed([f"Unknown attribute: {u}" for u in sorted(unknown)])
        retired = [known[u].label for u, v in values.items() if v is not None and known[u].deprecated]
        if retired:
            raise ValidationFailed([f"Attribute '{label}' is deprecated" for label in retired])

        # The values the instance would have after the change, validated on a copy first.
        after: dict[URIRef, list[Literal]] = {}
        for p, o in g.predicate_objects(inst):
            if isinstance(o, Literal):
                after.setdefault(p, []).append(o)
        changes: dict[str, list[object]] = {}
        for attr_uri, value in values.items():
            attr = URIRef(attr_uri)
            old = [_plain(o) for o in after.get(attr, [])]
            if value is None:
                after.pop(attr, None)
                new: list[object] = []
            else:
                lit = _literal(value, DATATYPES[known[attr_uri].datatype])
                after[attr] = [lit]
                new = [_plain(lit)]
            if old != new:
                changes[attr_uri] = [old[0] if old else None, new[0] if new else None]

        candidate = Graph()
        for t in types:
            candidate.add((inst, RDF.type, t))
        for p, lits in after.items():
            for lit in lits:
                candidate.add((inst, p, lit))
        violations, warnings = self._validate(candidate, shapes)
        if violations:
            raise ValidationFailed(violations)
        if not changes:
            return warnings, False
        if dry_run:
            return warnings, True

        for attr_uri in changes:
            g.remove((inst, URIRef(attr_uri), None))
            for lit in after.get(URIRef(attr_uri), []):
                g.add((inst, URIRef(attr_uri), lit))
        audit.record(self.store, site_id, "update", [instance], {"changes": changes})
        return warnings, True

    def _link_nodes(self, g: Graph, inst: URIRef) -> set:
        return set(g.subjects(EASY.source, inst)) | set(g.subjects(EASY.target, inst))

    def impact(self, site_id: str, instance: str) -> dict:
        """What deleting an instance would take with it."""
        g = self.store.graph(site_graph(site_id))
        inst = URIRef(instance)
        hidden = {EASY.source, EASY.target}
        outgoing = sum(1 for p, o in g.predicate_objects(inst) if isinstance(o, URIRef) and p != RDF.type)
        incoming = sum(1 for _, p in g.subject_predicates(inst) if p not in hidden)
        return {"outgoing": outgoing, "incoming": incoming}

    def delete(self, site_id: str, instance: str) -> dict:
        """Delete an instance together with every link that touches it."""
        g = self.store.graph(site_graph(site_id))
        inst = URIRef(instance)
        types = set(g.objects(inst, RDF.type))
        if not types:
            raise ValidationFailed([f"Unknown instance in this site: {instance}"])
        impact = self.impact(site_id, instance)
        others = {
            str(o) for p, o in g.predicate_objects(inst) if isinstance(o, URIRef) and p != RDF.type
        } | {str(s) for s, p in g.subject_predicates(inst) if p not in {EASY.source, EASY.target}}
        snapshot = {
            str(p): _plain(o) for p, o in g.predicate_objects(inst) if isinstance(o, Literal)
        }
        for node in self._link_nodes(g, inst):
            g.remove((node, None, None))
        g.remove((inst, None, None))
        g.remove((None, None, inst))
        audit.record(
            self.store, site_id, "delete", [instance, *sorted(others)],
            {"class": [str(t) for t in types], "values": snapshot, "links_removed": impact},
        )
        return impact

    def unlink(self, site_id: str, source: str, relation: str, target: str) -> None:
        g = self.store.graph(site_graph(site_id))
        src, rel, tgt = URIRef(source), URIRef(relation), URIRef(target)
        if (src, rel, tgt) not in g:
            raise ValidationFailed(["These instances are not linked by this relation"])
        g.remove((src, rel, tgt))
        for node in list(g.subjects(EASY.source, src)):
            if (node, EASY.relation, rel) in g and (node, EASY.target, tgt) in g:
                g.remove((node, None, None))
        audit.record(
            self.store, site_id, "unlink", [source, target],
            {"relation": relation, "source": source, "target": target},
        )

    def history(self, site_id: str, instance: str) -> list[dict]:
        return audit.history(self.store, site_id, instance)

    def _link_node(
        self, shapes: Graph, rel: URIRef, src: URIRef, tgt: URIRef, values: dict[str, object]
    ) -> tuple[Graph | None, list[str]]:
        link_class = next(shapes.objects(rel, EASY.linkClass), None)
        if link_class is None:
            if values:
                raise ValidationFailed(["This relation has no attributes"])
            return None, []
        known = {a.uri: a for a in self.ontology.relation_attributes(str(rel))}
        unknown = set(values) - set(known)
        if unknown:
            raise ValidationFailed([f"Unknown relation attribute: {u}" for u in sorted(unknown)])
        retired = [known[u].label for u in values if known[u].deprecated]
        if retired:
            raise ValidationFailed([f"Attribute '{label}' is deprecated" for label in retired])

        node = Graph()
        n = new_uri(str(uuid.uuid4()))
        node.add((n, RDF.type, link_class))
        node.add((n, EASY.relation, rel))
        node.add((n, EASY.source, src))
        node.add((n, EASY.target, tgt))
        for attr_uri, value in values.items():
            node.add((n, URIRef(attr_uri), _literal(value, DATATYPES[known[attr_uri].datatype])))
        violations, warnings = self._validate(node, shapes)
        if violations:
            raise ValidationFailed(violations)
        return node, warnings

    def link_attribute_values(self, site_id: str, source: str, relation: str, target: str) -> dict[str, object]:
        """The values a link carries on its own (relation attributes), by attribute URI."""
        g = self.store.graph(site_graph(site_id))
        src, rel, tgt = URIRef(source), URIRef(relation), URIRef(target)
        wanted = {a.uri for a in self.ontology.relation_attributes(relation)}
        for node in g.subjects(EASY.source, src):
            if (node, EASY.relation, rel) in g and (node, EASY.target, tgt) in g:
                return {
                    str(p): _plain(o) for p, o in g.predicate_objects(node)
                    if str(p) in wanted and isinstance(o, Literal)
                }
        return {}

    def relations_of(self, site_id: str, instance: str) -> list[dict]:
        """Relations of an instance, with their own attribute values.

        Outgoing ones always; incoming ones when the relation declares an inverse label.
        """
        g = self.store.graph(site_graph(site_id))
        shapes = self.store.graph(G_PUBLISHED)
        node = URIRef(instance)

        def link_values(src: URIRef, rel: URIRef, tgt: URIRef) -> dict[str, object]:
            labels = {a.uri: a.label for a in self.ontology.relation_attributes(str(rel))}
            for n in g.subjects(EASY.source, src):
                if (n, EASY.relation, rel) in g and (n, EASY.target, tgt) in g:
                    return {
                        labels[str(p)]: _plain(o)
                        for p, o in g.predicate_objects(n)
                        if str(p) in labels
                    }
            return {}

        out = []
        for p, o in g.predicate_objects(node):
            if isinstance(o, URIRef) and (p, RDF.type, OWL.ObjectProperty) in shapes:
                label = str(next(shapes.objects(p, RDFS.label), ""))
                out.append(
                    {
                        "relation": str(p),
                        "label": label,
                        "direction": "out",
                        "other": str(o),
                        "link": {"source": instance, "relation": str(p), "target": str(o)},
                        "values": link_values(node, p, o),
                    }
                )
        for s_, p in g.subject_predicates(node):
            inv = next(shapes.objects(p, OWL.inverseOf), None)
            if inv is not None and (p, RDF.type, OWL.ObjectProperty) in shapes:
                label = str(next(shapes.objects(inv, RDFS.label), ""))
                out.append(
                    {
                        "relation": str(inv),
                        "label": label,
                        "direction": "in",
                        "other": str(s_),
                        "link": {"source": str(s_), "relation": str(p), "target": instance},
                        "values": link_values(s_, p, node),
                    }
                )
        return sorted(out, key=lambda r: (r["direction"], r["label"], r["other"]))

    def list_by_class(self, site_id: str, class_uri: str) -> list[dict]:
        """Instances of a class, including instances of its subclasses."""
        g = self.store.graph(site_graph(site_id))
        shapes = self.store.graph(G_PUBLISHED)
        wanted = {URIRef(class_uri)}
        changed = True
        while changed:
            changed = False
            for sub, _, sup in shapes.triples((None, URIRef("http://www.w3.org/2000/01/rdf-schema#subClassOf"), None)):
                if sup in wanted and sub not in wanted:
                    wanted.add(sub)
                    changed = True
        rows = []
        for cls in wanted:
            ident = self.ontology.identifier_attribute(str(cls))
            for inst in g.subjects(RDF.type, cls):
                props = {
                    str(p): _plain(o)
                    for p, o in g.predicate_objects(inst)
                    if isinstance(o, Literal)
                }
                shown = props.get(ident.uri) if ident else None
                label = str(shown) if shown not in (None, "") else str(inst)[-8:]
                rows.append({"uri": str(inst), "class": str(cls), "label": label, "values": props})
        return rows
