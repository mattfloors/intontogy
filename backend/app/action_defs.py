"""Action type definitions: structure, validation and the ontology elements they use.

An action type is a named transaction an authorised user can run from a form:

    {
      "parameters": [ {"id", "label", "kind": "value"|"instance", "datatype" | "class", "required"} ],
      "criteria":   [ {"param", "operator", "value"?, "attribute"?, "message"} ],
      "rules":      [ {"type": "create_instance" | "update_instance" | "delete_instance"
                              | "create_link" | "delete_link" | "copy_links", ...} ]
    }

Parameters are what the user fills in. Criteria must hold before anything runs. Rules are the
changes, applied in order as ONE transaction: if any fails, nothing is kept. A rule refers to
instances by `{"param": id}` (an instance parameter) or `{"rule": id}` (an instance created by an
earlier `create_instance` rule). Attribute values come from `{"param": id}` or `{"value": constant}`.

This module only knows the structure; running is in `actions.py`.
"""

from __future__ import annotations

import re
from typing import Any

from rdflib import RDF, RDFS, URIRef

from .namespaces import EASY

ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")
ROLES = ("data-editor", "ontology-admin")
OPERATORS = ("eq", "ne", "gt", "ge", "lt", "le", "empty", "not_empty")
ORDERED = {"integer", "decimal", "date"}  # datatypes that gt/ge/lt/le make sense for
RULE_TYPES = ("create_instance", "update_instance", "delete_instance", "create_link", "delete_link", "copy_links")


def _ontology():
    from .ontology import DATATYPES, OntologyService, _kind, superclasses  # circular at import time

    return DATATYPES, OntologyService, _kind, superclasses


def references(definition: dict) -> set[str]:
    """Every ontology element (class, attribute, relation) the definition uses."""
    used: set[str] = set()
    for p in definition.get("parameters", []):
        if p.get("class"):
            used.add(p["class"])
    for c in definition.get("criteria", []):
        if c.get("attribute"):
            used.add(c["attribute"])
    for r in definition.get("rules", []):
        for key in ("class", "relation"):
            if r.get(key):
                used.add(r[key])
        used.update((r.get("set") or {}).keys())
    return used


def actions_in(g) -> list[URIRef]:
    return sorted(g.subjects(RDF.type, EASY.ActionType), key=str)


def referencing(g, element: URIRef) -> list[str]:
    """Labels of the action types that use an element."""
    import json

    from rdflib import RDFS

    out = []
    for action in actions_in(g):
        raw = next(g.objects(action, EASY.definition), None)
        if raw is not None and str(element) in references(json.loads(str(raw))):
            out.append(str(next(g.objects(action, RDFS.label), action)))
    return sorted(out)


def validate(g, definition: Any, strict: bool = True) -> list[str]:
    """Problems with a definition against the ontology graph `g` (empty list = valid).

    `strict` also refuses deprecated elements: right when authoring, too harsh when re-checking
    an existing action after something was deprecated (deprecation only forbids NEW uses).
    """
    DATATYPES, Onto, _kind, superclasses = _ontology()
    problems: list[str] = []
    if not isinstance(definition, dict):
        return ["The definition must be an object"]

    def flag(uri: str) -> bool:
        from .ontology import _flag

        return _flag(g, URIRef(uri))

    def klass(uri: Any, where: str) -> bool:
        if not isinstance(uri, str) or _kind(g, URIRef(uri)) != "class":
            problems.append(f"{where}: unknown class")
            return False
        if strict and flag(uri):
            problems.append(f"{where}: the class is deprecated")
        return True

    params: dict[str, dict] = {}
    for i, p in enumerate(definition.get("parameters") or [], start=1):
        where = f"Parameter {i}"
        if not isinstance(p, dict) or not ID_RE.match(str(p.get("id", ""))):
            problems.append(f"{where}: the id must be letters, digits and underscores, starting with a letter")
            continue
        if p["id"] in params:
            problems.append(f"{where}: the id '{p['id']}' is used twice")
            continue
        if not str(p.get("label", "")).strip():
            problems.append(f"{where}: a label is required")
        if p.get("kind") == "value":
            if p.get("datatype") not in DATATYPES:
                problems.append(f"{where}: unsupported datatype")
        elif p.get("kind") == "instance":
            klass(p.get("class"), where)
        else:
            problems.append(f"{where}: kind must be 'value' or 'instance'")
        params[p["id"]] = p

    def class_of(ref: Any, created: dict[str, str], where: str) -> str | None:
        if not isinstance(ref, dict):
            problems.append(f"{where}: missing instance reference")
            return None
        if "param" in ref:
            p = params.get(ref["param"])
            if p is None or p.get("kind") != "instance":
                problems.append(f"{where}: '{ref['param']}' is not an instance parameter")
                return None
            return p.get("class")
        if "rule" in ref:
            if ref["rule"] not in created:
                problems.append(f"{where}: '{ref['rule']}' is not created by an earlier rule")
                return None
            return created[ref["rule"]]
        problems.append(f"{where}: an instance reference needs a 'param' or a 'rule'")
        return None

    def attributes_of(cls: str) -> dict[str, Any]:
        if _kind(g, URIRef(cls)) != "class":
            return {}
        return {a.uri: a for a in Onto._attributes(g, URIRef(cls), inherited=True)}

    def check_set(assignments: Any, cls: str | None, where: str) -> None:
        if not isinstance(assignments, dict) or not assignments:
            problems.append(f"{where}: no values to set")
            return
        known = attributes_of(cls) if cls else {}
        for attr_uri, source in assignments.items():
            attr = known.get(attr_uri)
            if cls and attr is None:
                problems.append(f"{where}: an attribute does not belong to the class")
                continue
            if attr is not None and strict and attr.deprecated:
                problems.append(f"{where}: attribute '{attr.label}' is deprecated")
            if not isinstance(source, dict) or ("param" in source) == ("value" in source):
                problems.append(f"{where}: each value comes from a 'param' or a constant 'value'")
            elif "param" in source:
                p = params.get(source["param"])
                if p is None or p.get("kind") != "value":
                    problems.append(f"{where}: '{source['param']}' is not a value parameter")
                elif attr is not None and p.get("datatype") != attr.datatype:
                    problems.append(
                        f"{where}: parameter '{p['label']}' is {p.get('datatype')} but '{attr.label}' is {attr.datatype}"
                    )

    created: dict[str, str] = {}
    rules = definition.get("rules") or []
    if not rules:
        problems.append("An action needs at least one rule")
    for i, r in enumerate(rules, start=1):
        where = f"Rule {i}"
        t = r.get("type") if isinstance(r, dict) else None
        if t not in RULE_TYPES:
            problems.append(f"{where}: unknown rule type")
            continue
        if t == "create_instance":
            rid = r.get("id")
            if not ID_RE.match(str(rid or "")) or rid in created or rid in params:
                problems.append(f"{where}: the id must be unique, letters/digits/underscores")
            if klass(r.get("class"), where):
                check_set(r.get("set"), r["class"], where)
                if rid and ID_RE.match(str(rid)):
                    created[rid] = r["class"]
        elif t == "update_instance":
            check_set(r.get("set"), class_of(r.get("target"), created, where), where)
        elif t == "delete_instance":
            class_of(r.get("target"), created, where)
        elif t == "copy_links":
            src = class_of(r.get("from"), created, where)
            dst = class_of(r.get("to"), created, where)
            rel_uri = r.get("relation")
            if r.get("direction") not in ("out", "in"):
                problems.append(f"{where}: direction must be 'out' or 'in'")
            if r.get("mode") not in ("copy", "move"):
                problems.append(f"{where}: mode must be 'copy' or 'move'")
            if not isinstance(rel_uri, str) or _kind(g, URIRef(rel_uri)) != "relation":
                problems.append(f"{where}: unknown relation")
            else:
                if strict and flag(rel_uri):
                    problems.append(f"{where}: the relation is deprecated")
                for side, cls in (("From", src), ("To", dst)):
                    if not cls or _kind(g, URIRef(cls)) != "class":
                        continue
                    if r.get("direction") == "out":
                        if not any(x.uri == rel_uri for x in Onto._relations(g, URIRef(cls), inherited=True)):
                            problems.append(f"{where}: the relation cannot start from the '{side}' instance's class")
                    elif r.get("direction") == "in":
                        if g.value(URIRef(rel_uri), RDFS.range) not in superclasses(g, URIRef(cls)):
                            problems.append(f"{where}: the '{side}' instance is not of the relation's target class")
        else:  # create_link / delete_link
            src = class_of(r.get("source"), created, where)
            tgt = class_of(r.get("target"), created, where)
            rel_uri = r.get("relation")
            if not isinstance(rel_uri, str) or _kind(g, URIRef(rel_uri)) != "relation":
                problems.append(f"{where}: unknown relation")
            elif src and _kind(g, URIRef(src)) == "class":
                rel = next((x for x in Onto._relations(g, URIRef(src), inherited=True) if x.uri == rel_uri), None)
                if rel is None:
                    problems.append(f"{where}: the relation cannot start from the source's class")
                else:
                    if strict and rel.deprecated and t == "create_link":
                        problems.append(f"{where}: relation '{rel.label}' is deprecated")
                    if tgt and URIRef(rel.range) not in superclasses(g, URIRef(tgt)):
                        problems.append(f"{where}: the target is not an instance of the relation's target class")

    for i, c in enumerate(definition.get("criteria") or [], start=1):
        where = f"Criterion {i}"
        p = params.get(c.get("param")) if isinstance(c, dict) else None
        if p is None:
            problems.append(f"{where}: unknown parameter")
            continue
        if c.get("operator") not in OPERATORS:
            problems.append(f"{where}: unknown operator")
            continue
        if not str(c.get("message", "")).strip():
            problems.append(f"{where}: a message is required")
        datatype = p.get("datatype")
        if p.get("kind") == "instance":
            attr = attributes_of(p.get("class", "")).get(c.get("attribute"))
            if attr is None:
                problems.append(f"{where}: choose an attribute of the parameter's class")
                continue
            datatype = attr.datatype
        elif c.get("attribute"):
            problems.append(f"{where}: a value parameter has no attribute")
        if c["operator"] in ("gt", "ge", "lt", "le") and datatype not in ORDERED:
            problems.append(f"{where}: '{c['operator']}' needs a number or a date")
        if c["operator"] not in ("empty", "not_empty") and c.get("value") in (None, ""):
            problems.append(f"{where}: a value to compare with is required")
    return problems
