"""Excel import and export of the instances of one class.

Export writes a workbook with one row per instance and one column per attribute (the class's
own and inherited ones, deprecated ones left out), plus a read-only `Instance ID` column and a
`Help` sheet. An empty export is the template for new data.

Import reads the same layout:
  * a row with an `Instance ID` of this class updates that instance;
  * a row without one creates a new instance;
  * an empty cell means "no value" (it clears the value on an update).

Relations are columns too, titled `→ <relation> (<target class>)`. A cell lists the targets by
their IDENTIFIER, the value of the target class's identifier attribute (flagged in the editor;
without a flag the first attribute, which for Maximo data is the `Maximo ID`), separated by `;`; an Instance ID is accepted as well. The cell is the whole
set of targets: links missing from it are removed, new ones are added, and an empty cell removes
them all. Targets must already exist (load the target class first).

Every row is validated with the same rules as the forms (SHACL). The import is ALL OR NOTHING:
if any row has an error, nothing is written and every error is reported with its row number,
so a fixed file can simply be uploaded again. (A file whose rows have no `Instance ID` creates
new instances each time it is imported: export first if you want to update.)

`apply=False` only checks the file.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date, datetime

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from rdflib import RDF, URIRef

from .instances import InstanceService, ValidationFailed
from .namespaces import site_graph
from .ontology import AttributeInfo, OntologyError, OntologyService, RelationInfo
from .store import TripleStore

ID_HEADER = "Instance ID"
ARROW = "→ "
SEPARATOR = ";"
DATA_SHEET = "Data"
MAX_ROWS = 5000  # each row is validated twice (check, then write)
MAX_BYTES = 10 * 1024 * 1024
_TRUE = {"true", "yes", "y", "1", "si", "sì", "vero"}
_FALSE = {"false", "no", "n", "0", "falso"}


def _headers(attrs: list[AttributeInfo]) -> list[str]:
    """Column titles: the labels, made unique when two attributes share one."""
    seen: dict[str, int] = {}
    for a in attrs:
        seen[a.label.strip().lower()] = seen.get(a.label.strip().lower(), 0) + 1
    return [
        a.label if seen[a.label.strip().lower()] == 1 else f"{a.label} [{a.uri[-6:]}]" for a in attrs
    ]


def _relation_headers(relations: list[RelationInfo], class_labels: dict[str, str]) -> list[str]:
    titles = [f"{ARROW}{r.label} ({class_labels.get(r.range, '?')})" for r in relations]
    return [
        t if titles.count(t) == 1 else f"{t} [{r.uri[-6:]}]" for t, r in zip(titles, relations)
    ]


def _tokens(cell: object) -> list[str]:
    """Identifiers in a relation cell, in order, without blanks or repeats."""
    if cell is None:
        return []
    out: list[str] = []
    for part in str(cell).split(SEPARATOR):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def _text_cell(cell, value: str) -> None:
    cell.value = value
    if value[:1] in ("=", "+", "-", "@"):
        cell.data_type = "s"  # stored as text, never evaluated as a formula


def _convert(value: object, datatype: str) -> object | None:
    """Cell content -> a value the instance service understands (None means empty)."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None
    if datatype == "date":
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        return str(value)
    if datatype == "boolean":
        if isinstance(value, bool):
            return value
        word = str(value).strip().lower()
        return True if word in _TRUE else False if word in _FALSE else str(value)
    if datatype == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (datetime, date)):
        return str(value)  # a date where none belongs: left as text so validation rejects it
    return value


@dataclass
class _Row:
    number: int
    instance_id: str | None
    values: dict[str, object | None]
    targets: dict[str, list[str]]  # relation URI -> identifiers, only for columns in the file


class _Targets:
    """Instances of a relation's target class, found by identifier or by Instance ID."""

    def __init__(self, by_ident: dict[str, list[str]], ident_of: dict[str, str]) -> None:
        self.by_ident, self.ident_of = by_ident, ident_of

    def resolve(self, token: str) -> str:
        if token in self.ident_of:  # an Instance ID
            return token
        found = self.by_ident.get(token, [])
        if not found:
            raise ValidationFailed([f"'{token}' was not found"])
        if len(found) > 1:
            raise ValidationFailed([f"'{token}' matches {len(found)} instances: use the Instance ID"])
        return found[0]

    def name(self, uri: str) -> str:
        ident = self.ident_of.get(uri, "")
        return ident if ident and len(self.by_ident.get(ident, [])) == 1 and SEPARATOR not in ident else uri


class ExcelService:
    def __init__(self, store: TripleStore) -> None:
        self.store = store
        self.onto = OntologyService(store)
        self.instances = InstanceService(store)

    def _columns(self, class_uri: str):
        classes = {c.uri: c.label for c in self.onto.list_classes()}
        if class_uri not in classes:
            raise OntologyError(f"Unknown class: {class_uri}")
        attrs = [a for a in self.onto.list_attributes(class_uri) if not a.deprecated]
        relations = [r for r in self.onto.list_relations(class_uri) if not r.deprecated]
        return attrs, _headers(attrs), relations, _relation_headers(relations, classes)

    def _targets(self, site_id: str, class_uri: str) -> _Targets:
        """Index of the instances of `class_uri` (and its subclasses) by identifier."""
        ident = self.onto.identifier_attribute(class_uri)
        by_ident: dict[str, list[str]] = {}
        ident_of: dict[str, str] = {}
        for row in self.instances.list_by_class(site_id, class_uri):
            value = row["values"].get(ident.uri) if ident else None
            ident_of[row["uri"]] = "" if value is None else str(value)
            if value is not None:
                by_ident.setdefault(str(value), []).append(row["uri"])
        return _Targets(by_ident, ident_of)

    # -- export ---------------------------------------------------------------------------

    def export(self, site_id: str, class_uri: str, with_data: bool) -> bytes:
        attrs, headers, relations, rel_headers = self._columns(class_uri)
        wb = Workbook()
        ws = wb.active
        ws.title = DATA_SHEET
        ws.append([ID_HEADER, *headers, *rel_headers])
        grey, bold = PatternFill("solid", fgColor="E0E0E0"), Font(bold=True)
        ws.cell(1, 1).fill = grey
        for col, a in enumerate(attrs, start=2):
            ws.cell(1, col).font = Font(bold=True, color="A2191F" if a.required else "161616")
        ws.cell(1, 1).font = bold
        for col in range(len(attrs) + 2, len(attrs) + len(relations) + 2):
            ws.cell(1, col).font = Font(bold=True, color="0043CE")  # relation columns are blue
        ws.freeze_panes = "B2"
        ws.column_dimensions["A"].width = 14

        if with_data:
            rows = [r for r in self.instances.list_by_class(site_id, class_uri) if r["class"] == class_uri]
            g = self.store.graph(site_graph(site_id))
            targets = {r.uri: self._targets(site_id, r.range) for r in relations}
            for r in sorted(rows, key=lambda r: str(sorted(r["values"].items()))):
                ws.append([None] * (len(attrs) + len(relations) + 1))
                row = ws.max_row
                _text_cell(ws.cell(row, 1), r["uri"])
                for col, a in enumerate(attrs, start=2):
                    value = r["values"].get(a.uri)
                    if value is None:
                        continue
                    if isinstance(value, str):
                        _text_cell(ws.cell(row, col), value)
                    else:
                        ws.cell(row, col).value = value
                for offset, rel in enumerate(relations):
                    names = sorted(
                        targets[rel.uri].name(str(t))
                        for t in g.objects(URIRef(r["uri"]), URIRef(rel.uri))
                        if isinstance(t, URIRef)
                    )
                    if names:
                        _text_cell(ws.cell(row, len(attrs) + 2 + offset), f"{SEPARATOR} ".join(names))

        help_ = wb.create_sheet("Help")
        help_.append(["Column", "Type", "Required", "Notes"])
        for a, h in zip(attrs, headers):
            note = {"date": "YYYY-MM-DD", "boolean": "true / false", "decimal": "a number",
                    "integer": "a whole number"}.get(a.datatype, "")
            help_.append([h, a.datatype, "yes (red header)" if a.required else "", note])
        for rel, h in zip(relations, rel_headers):
            help_.append([h, "relation", "", "Targets by their first attribute (or Instance ID), separated by ';'. "
                          + ("One target at most." if rel.single else "")])
        help_.append([])
        help_.append([ID_HEADER, "", "", "Leave empty to create a new instance; keep it to update that one."])
        help_.append(["Empty cell", "", "", "Means no value (on an update it clears the value)."])
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    # -- import ---------------------------------------------------------------------------

    def _read(self, data: bytes, attrs, headers, relations, rel_headers) -> tuple[list[_Row], list[str], list[str]]:
        if len(data) > MAX_BYTES:
            raise ValidationFailed([f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB"])
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:  # noqa: BLE001  any parsing failure means "not a workbook"
            raise ValidationFailed(["The file is not a valid .xlsx workbook"]) from e
        ws = wb[DATA_SHEET] if DATA_SHEET in wb.sheetnames else wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if header is None:
            raise ValidationFailed(["The sheet is empty: the first row must hold the column titles"])

        by_title = {h.strip().lower(): a for a, h in zip(attrs, headers)}
        by_title.update({h.strip().lower(): r for r, h in zip(relations, rel_headers)})
        columns: list[AttributeInfo | RelationInfo | str | None] = []
        problems = []
        for i, title in enumerate(header, start=1):
            t = "" if title is None else str(title).strip()
            if t == "":
                columns.append(None)
            elif t.lower() == ID_HEADER.lower():
                columns.append(ID_HEADER)
            elif t.lower() in by_title:
                columns.append(by_title[t.lower()])
            else:
                problems.append(f"Unknown column '{t}' (column {i})")
                columns.append(None)
        if problems:
            raise ValidationFailed(problems)
        used = [c.uri for c in columns if isinstance(c, (AttributeInfo, RelationInfo))]
        if len(used) != len(set(used)):
            raise ValidationFailed(["The same column appears twice"])

        out: list[_Row] = []
        for number, cells in enumerate(rows, start=2):
            if all(c is None or (isinstance(c, str) and not c.strip()) for c in cells):
                continue  # blank line
            if len(out) >= MAX_ROWS:
                raise ValidationFailed([f"More than {MAX_ROWS} rows: split the file"])
            instance_id, values, targets = None, {}, {}
            for col, cell in zip(columns, cells):
                if col == ID_HEADER:
                    instance_id = str(cell).strip() if cell not in (None, "") else None
                elif isinstance(col, AttributeInfo):
                    values[col.uri] = _convert(cell, col.datatype)
                elif isinstance(col, RelationInfo):
                    targets[col.uri] = _tokens(cell)
            out.append(_Row(number, instance_id, values, targets))
        wb.close()
        return (
            out,
            [c.uri for c in columns if isinstance(c, AttributeInfo)],
            [c.uri for c in columns if isinstance(c, RelationInfo)],
        )

    def import_file(self, site_id: str, class_uri: str, data: bytes, apply: bool) -> dict:
        attrs, headers, relations, rel_headers = self._columns(class_uri)
        rows, present, present_relations = self._read(data, attrs, headers, relations, rel_headers)
        by_uri = {r.uri: r for r in relations if r.uri in present_relations}
        g = self.store.graph(site_graph(site_id))
        targets = {r.range: self._targets(site_id, r.range) for r in by_uri.values()}  # one index per class

        def resolve(row: _Row) -> dict[str, list[str]]:
            """Targets of each relation column, as instance URIs, or the row's problems."""
            wanted: dict[str, list[str]] = {}
            problems: list[str] = []
            for rel_uri, tokens in row.targets.items():
                rel = by_uri[rel_uri]
                if rel.single and len(tokens) > 1:
                    problems.append(f"{rel.label}: only one target is allowed")
                    continue
                found: list[str] = []
                for token in tokens:
                    try:
                        uri = targets[rel.range].resolve(token)
                    except ValidationFailed as e:
                        problems.extend(f"{rel.label}: {m}" for m in e.violations)
                        continue
                    if uri not in found:
                        found.append(uri)
                wanted[rel_uri] = found
            if problems:
                raise ValidationFailed(problems)
            return wanted

        def plan(write: bool) -> dict:
            report = {"rows": len(rows), "created": 0, "updated": 0, "unchanged": 0,
                      "errors": [], "warnings": []}
            for row in rows:
                values = {u: v for u, v in row.values.items() if u in present}  # only columns in the file
                messages: list[str] = []
                warnings: list[str] = []
                existing = bool(row.instance_id)
                wanted: dict[str, list[str]] = {}
                try:
                    wanted = resolve(row)
                except ValidationFailed as e:
                    messages.extend(e.violations)
                uri = row.instance_id or ""
                changed = False
                try:
                    if existing:
                        if (URIRef(row.instance_id), RDF.type, URIRef(class_uri)) not in g:
                            raise ValidationFailed(
                                [f"Instance ID {row.instance_id} is not an instance of this class in this site"]
                            )
                        warnings, changed = self.instances.update_checked(
                            site_id, row.instance_id, values, dry_run=not write
                        )
                    else:
                        result = self.instances.create(
                            site_id, class_uri, {u: v for u, v in values.items() if v is not None},
                            dry_run=not write,
                        )
                        warnings, changed, uri = result.warnings, True, result.uri
                except ValidationFailed as e:
                    messages.extend(e.violations)
                if messages:
                    report["errors"].append({"row": row.number, "messages": messages})
                    continue

                # Links: the cell is the whole set of targets.
                for rel_uri, want in wanted.items():
                    have = {str(t) for t in g.objects(URIRef(uri), URIRef(rel_uri))} if existing else set()
                    add, remove = [t for t in want if t not in have], sorted(have - set(want))
                    changed = changed or bool(add or remove)
                    if write:
                        try:
                            for t in remove:
                                self.instances.unlink(site_id, uri, rel_uri, t)
                            for t in add:
                                warnings += self.instances.link(site_id, uri, rel_uri, t)
                        except ValidationFailed as e:  # the check pass makes this unexpected
                            report["errors"].append({"row": row.number, "messages": e.violations})
                            continue
                if not existing:
                    report["created"] += 1
                else:
                    report["updated" if changed else "unchanged"] += 1
                if warnings:
                    report["warnings"].append({"row": row.number, "messages": warnings})
            return report

        checked = plan(write=False)
        if checked["errors"] or not apply:
            return {**checked, "applied": False}
        applied = plan(write=True)
        return {**applied, "applied": not applied["errors"]}
