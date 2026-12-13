"""Action types: define them in the ontology, run them as one transaction.

Definitions live in the ontology graph (draft -> publish -> version history, like classes), as an
`easy:ActionType` node with a label, description, required role and a JSON definition (see
`action_defs`). Only PUBLISHED, non-deprecated actions can run.

Running validates the parameters, checks the criteria, then applies the rules in order through
`InstanceService`, so each change is validated and audited exactly like a manual edit. The whole
action is atomic: if a rule fails, the site data and its audit trail go back to how they were.
`commit=False` runs the same way and then rolls back, which gives a faithful preview.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from rdflib import RDF, RDFS, Graph, Literal, URIRef

from . import audit
from .action_defs import ROLES, actions_in, validate
from .auth import User
from .instances import InstanceService, ValidationFailed
from .namespaces import EASY, G_DRAFT, G_PUBLISHED, audit_graph, new_uri, site_graph
from .ontology import OntologyError, OntologyService, _flag, _label, superclasses
from .store import TripleStore, copy_graph


class ActionForbidden(Exception):
    """The user lacks the role this action requires."""


def _parse(value: Any, datatype: str) -> Any:
    """A parameter or criterion value in its Python type. Raises ValueError when it does not fit."""
    if datatype == "string":
        return str(value)
    if datatype == "integer":
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, float) and not value.is_integer():
            raise ValueError
        return int(value)
    if datatype == "decimal":
        try:
            return Decimal(str(value))
        except InvalidOperation as e:
            raise ValueError from e
    if datatype == "boolean":
        if isinstance(value, bool):
            return value
        word = str(value).strip().lower()
        if word in ("true", "1", "yes"):
            return True
        if word in ("false", "0", "no"):
            return False
        raise ValueError
    if datatype == "date":
        return date.fromisoformat(str(value)[:10])
    raise ValueError


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _compare(op: str, left: Any, right: Any) -> bool:
    if op == "empty":
        return _empty(left)
    if op == "not_empty":
        return not _empty(left)
    if _empty(left):
        return op == "ne"
    return {"eq": left == right, "ne": left != right, "gt": left > right, "ge": left >= right,
            "lt": left < right, "le": left <= right}[op]


class ActionService:
    def __init__(self, store: TripleStore) -> None:
        self.store = store
        self.onto = OntologyService(store)
        self.instances = InstanceService(store)

    # -- definitions ---------------------------------------------------------------------

    @staticmethod
    def _info(g, action: URIRef) -> dict:
        return {
            "uri": str(action),
            "label": _label(g, action),
            "description": str(next(g.objects(action, EASY.description), "")),
            "required_role": str(next(g.objects(action, EASY.requiredRole), ROLES[0])),
            "deprecated": _flag(g, action),
            "definition": json.loads(str(next(g.objects(action, EASY.definition), "{}"))),
        }

    def list(self, draft: bool = True) -> list[dict]:
        g, _ = self.onto._read_graph(draft)
        return sorted((self._info(g, a) for a in actions_in(g)), key=lambda a: a["label"].lower())

    def get(self, action_uri: str, draft: bool = False) -> dict | None:
        g, _ = self.onto._read_graph(draft)
        node = URIRef(action_uri)
        return self._info(g, node) if (node, RDF.type, EASY.ActionType) in g else None

    def _check(self, g, definition: Any, role: str, label: str) -> None:
        if not label.strip():
            raise OntologyError("An action needs a name")
        if role not in ROLES:
            raise OntologyError(f"The required role must be one of: {', '.join(ROLES)}")
        problems = validate(g, definition)
        if problems:
            raise OntologyError("Invalid action: " + "; ".join(problems))

    def create(self, label: str, definition: dict, description: str = "", required_role: str = ROLES[0]) -> str:
        self.onto.ensure_draft()
        g = self.store.graph(G_DRAFT)
        self._check(g, definition, required_role, label)
        node = new_uri(str(uuid.uuid4()))
        g.add((node, RDF.type, EASY.ActionType))
        g.add((node, RDFS.label, Literal(label.strip(), lang="en")))
        if description.strip():
            g.add((node, EASY.description, Literal(description.strip())))
        g.add((node, EASY.requiredRole, Literal(required_role)))
        g.add((node, EASY.definition, Literal(json.dumps(definition, sort_keys=True))))
        return str(node)

    def _draft_action(self, action_uri: str):
        self.onto.ensure_draft()
        g = self.store.graph(G_DRAFT)
        node = URIRef(action_uri)
        if (node, RDF.type, EASY.ActionType) not in g:
            raise OntologyError(f"Unknown action: {action_uri}")
        return g, node

    def update(
        self,
        action_uri: str,
        label: str | None = None,
        description: str | None = None,
        required_role: str | None = None,
        definition: dict | None = None,
        deprecated: bool | None = None,
    ) -> None:
        g, node = self._draft_action(action_uri)
        current = self._info(g, node)
        new_label = current["label"] if label is None else label
        new_role = current["required_role"] if required_role is None else required_role
        if definition is not None or label is not None or required_role is not None:
            self._check(g, current["definition"] if definition is None else definition, new_role, new_label)
        if label is not None:
            g.remove((node, RDFS.label, None))
            g.add((node, RDFS.label, Literal(label.strip(), lang="en")))
        if description is not None:
            g.remove((node, EASY.description, None))
            if description.strip():
                g.add((node, EASY.description, Literal(description.strip())))
        if required_role is not None:
            g.remove((node, EASY.requiredRole, None))
            g.add((node, EASY.requiredRole, Literal(required_role)))
        if definition is not None:
            g.remove((node, EASY.definition, None))
            g.add((node, EASY.definition, Literal(json.dumps(definition, sort_keys=True))))
        if deprecated is not None:
            g.remove((node, EASY.deprecated, None))
            if deprecated:
                g.add((node, EASY.deprecated, Literal(True)))

    def delete(self, action_uri: str) -> None:
        g, node = self._draft_action(action_uri)
        g.remove((node, None, None))

    # -- running -------------------------------------------------------------------------

    def run(
        self, site_id: str, action_uri: str, params: dict[str, Any], user: User | None, commit: bool = True
    ) -> dict:
        action = self.get(action_uri, draft=False)
        if action is None or action["deprecated"]:
            raise ValidationFailed(["Unknown or deprecated action"])
        if user is not None and not user.has(action["required_role"]):
            raise ActionForbidden(f"This action needs the '{action['required_role']}' role")
        definition = action["definition"]
        shapes = self.store.graph(G_PUBLISHED)
        g = self.store.graph(site_graph(site_id))

        values, problems = self._read_parameters(definition, params, g, shapes)
        problems += self._criteria(definition, values, g, shapes)
        if problems:
            raise ValidationFailed(problems)

        # Everything below may change data. Remember how it was, to undo on failure or preview.
        site_before, audit_before = copy_graph(g), copy_graph(self.store.graph(audit_graph(site_id)))
        try:
            effects, warnings, touched = self._apply(site_id, definition, values, g)
            audit.record(
                self.store, site_id, "action", sorted(touched),
                {"action": action_uri, "label": action["label"], "parameters": params, "effects": effects},
            )
        except (ValidationFailed, OntologyError) as e:
            self._restore(site_id, site_before, audit_before)
            raise ValidationFailed(e.violations if isinstance(e, ValidationFailed) else [str(e)]) from e
        except Exception:
            self._restore(site_id, site_before, audit_before)
            raise
        if not commit:
            self._restore(site_id, site_before, audit_before)
        return {"committed": commit, "effects": effects, "warnings": warnings}

    def _restore(self, site_id: str, site: Graph, audit_graph_copy: Graph) -> None:
        self.store.replace_graph(site_graph(site_id), site)
        self.store.replace_graph(audit_graph(site_id), audit_graph_copy)

    def _read_parameters(self, definition: dict, params: dict, g, shapes) -> tuple[dict[str, Any], list[str]]:
        values: dict[str, Any] = {}
        problems: list[str] = []
        unknown = set(params) - {p["id"] for p in definition.get("parameters", [])}
        problems += [f"Unknown parameter '{u}'" for u in sorted(unknown)]
        for p in definition.get("parameters", []):
            raw = params.get(p["id"])
            if _empty(raw):
                if p.get("required"):
                    problems.append(f"{p['label']}: a value is required")
                values[p["id"]] = None
                continue
            if p["kind"] == "instance":
                node = URIRef(str(raw))
                types = set(g.objects(node, RDF.type))
                if not types or URIRef(p["class"]) not in {a for t in types for a in superclasses(shapes, t)}:
                    problems.append(f"{p['label']}: choose an existing {_label(shapes, URIRef(p['class']))}")
                    continue
                values[p["id"]] = str(node)
            else:
                try:
                    values[p["id"]] = _parse(raw, p["datatype"])
                except (ValueError, TypeError):
                    problems.append(f"{p['label']}: not a valid {p['datatype']}")
        return values, problems

    def _criteria(self, definition: dict, values: dict, g, shapes) -> list[str]:
        params = {p["id"]: p for p in definition.get("parameters", [])}
        failed = []
        for c in definition.get("criteria", []):
            p, current = params[c["param"]], values.get(c["param"])
            datatype = p.get("datatype")
            if p["kind"] == "instance":
                if current is None and c["operator"] not in ("empty", "not_empty"):
                    continue  # an optional instance that was left out: nothing to check
                attr = next(a for a in self.onto.list_attributes(p["class"]) if a.uri == c["attribute"])
                datatype = attr.datatype
                stored = next(g.objects(URIRef(current), URIRef(c["attribute"])), None) if current else None
                current = None if stored is None else _parse(str(stored), datatype)
            try:
                expected = None if _empty(c.get("value")) else _parse(c["value"], datatype)
                if not _compare(c["operator"], current, expected):
                    failed.append(c["message"])
            except (ValueError, TypeError):
                failed.append(c["message"])
        return failed

    def _name(self, g, uri: str) -> str:
        """A short readable name for an instance: its identifier attribute, else the id tail."""
        node = URIRef(uri)
        for t in g.objects(node, RDF.type):
            ident = self.onto.identifier_attribute(str(t))
            value = next(g.objects(node, URIRef(ident.uri)), None) if ident else None
            if value is not None and str(value) != "":
                return str(value)
        return uri[-8:]

    def _apply(self, site_id: str, definition: dict, values: dict, g) -> tuple[list[str], list[str], set[str]]:
        shapes = self.store.graph(G_PUBLISHED)
        created: dict[str, str] = {}
        effects: list[str] = []
        warnings: list[str] = []
        touched: set[str] = set()

        def ref(r: dict) -> str:
            return values[r["param"]] if "param" in r else created[r["rule"]]

        def assignments(spec: dict) -> dict[str, Any]:
            out = {}
            for attr_uri, source in spec.items():
                out[attr_uri] = values.get(source["param"]) if "param" in source else source["value"]
            return out

        def label(uri: str) -> str:
            return f"{self._name(g, uri)}"

        for number, rule in enumerate(definition["rules"], start=1):
            kind = rule["type"]
            try:
                if kind == "create_instance":
                    data = {a: v for a, v in assignments(rule["set"]).items() if v is not None}
                    result = self.instances.create(site_id, rule["class"], data)
                    created[rule["id"]] = result.uri
                    warnings += result.warnings
                    touched.add(result.uri)
                    effects.append(f"Created {_label(shapes, URIRef(rule['class']))} {label(result.uri)}")
                elif kind == "update_instance":
                    uri = ref(rule["target"])
                    warnings += self.instances.update(site_id, uri, assignments(rule["set"]))
                    touched.add(uri)
                    effects.append(f"Updated {label(uri)}")
                elif kind == "delete_instance":
                    uri = ref(rule["target"])
                    name = label(uri)
                    self.instances.delete(site_id, uri)
                    touched.add(uri)
                    effects.append(f"Deleted {name} and its links")
                elif kind == "copy_links":
                    done = self._copy_links(site_id, rule, ref(rule["from"]), ref(rule["to"]), g, touched)
                    effects.append(done.replace("{from}", label(ref(rule["from"]))).replace("{to}", label(ref(rule["to"]))))
                else:
                    src, tgt = ref(rule["source"]), ref(rule["target"])
                    rel = _label(shapes, URIRef(rule["relation"]))
                    if kind == "create_link":
                        warnings += self.instances.link(site_id, src, rule["relation"], tgt)
                        effects.append(f"Linked {label(src)} — {rel} → {label(tgt)}")
                    else:
                        self.instances.unlink(site_id, src, rule["relation"], tgt)
                        effects.append(f"Unlinked {label(src)} — {rel} → {label(tgt)}")
                    touched.update((src, tgt))
            except ValidationFailed as e:
                raise ValidationFailed([f"Rule {number}: {m}" for m in e.violations]) from e
            except OntologyError as e:
                raise ValidationFailed([f"Rule {number}: {e}"]) from e
        return effects, warnings, touched


    def _copy_links(self, site_id: str, rule: dict, a: str, b: str, g, touched: set[str]) -> str:
        """Give instance `b` the links of instance `a` for one relation (copy), or take them over (move).

        Links already on `b` are left alone. Link attributes travel with the link.
        """
        if a == b:
            raise ValidationFailed(["'From' and 'To' are the same instance"])
        rel, outgoing, move = URIRef(rule["relation"]), rule["direction"] == "out", rule["mode"] == "move"
        others = (
            sorted(str(o) for o in g.objects(URIRef(a), rel) if isinstance(o, URIRef))
            if outgoing else sorted(str(s) for s in g.subjects(rel, URIRef(a)))
        )
        for other in others:
            old = (a, other) if outgoing else (other, a)
            new = (b, other) if outgoing else (other, b)
            if (URIRef(new[0]), rel, URIRef(new[1])) not in g:
                values = self.instances.link_attribute_values(site_id, old[0], rule["relation"], old[1])
                self.instances.link(site_id, new[0], rule["relation"], new[1], values)
            if move:
                self.instances.unlink(site_id, old[0], rule["relation"], old[1])
            touched.add(other)
        touched.update((a, b))
        name = _label(self.store.graph(G_PUBLISHED), rel)
        verb = "Moved" if move else "Copied"
        return f"{verb} {len(others)} '{name}' link(s) from {{from}} to {{to}}"
