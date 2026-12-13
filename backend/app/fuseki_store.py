"""Apache Jena Fuseki implementation of the TripleStore interface.

One FusekiStore is one unit of work (the API creates one per request):

* `graph(name)` returns a graph that loads the remote content lazily, on first read.
* Writes are kept locally; adding triples to a graph that was never read costs no download.
* `flush()` sends every change in ONE SPARQL Update request, which Fuseki applies atomically.
* `discard()` drops the pending changes (used when a request fails).

Only standard SPARQL 1.1 Update, SPARQL Query and the Graph Store Protocol are used, so the
store can be swapped for another SPARQL server. All identifiers are URIs (no blank nodes),
because blank nodes cannot be deleted with DELETE DATA and do not survive across requests.

Scalability: reading a graph loads all of it. That is fine for the ontology graphs and for
pilot-sized sites, but instance lookups must move to SPARQL queries before 10k+ asset sites.
"""

from __future__ import annotations

import httpx
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.term import Node

_NT = "application/n-triples"


class FusekiError(RuntimeError):
    pass


def _line(triple: tuple[Node, Node, Node]) -> str:
    return " ".join(t.n3() for t in triple) + " ."


def _data_block(op: str, name: URIRef, triples) -> str:
    body = "\n".join(_line(t) for t in triples)
    return f"{op} DATA {{ GRAPH <{name}> {{\n{body}\n}} }}"


class _TrackedGraph(Graph):
    """A graph that remembers what changed since it was loaded."""

    def __init__(self, owner: "FusekiStore", name: URIRef) -> None:
        super().__init__(identifier=name)
        self._owner = owner
        self._name = name
        self._loaded = False
        self._replaced = False  # content was replaced wholesale: flush with DROP + INSERT
        self._added: set = set()
        self._removed: set = set()

    # -- loading -----------------------------------------------------------

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True  # set first: the calls below must not recurse
        text = self._owner._fetch(self._name)
        if text.strip():
            remote = Graph()
            remote.parse(data=text, format="nt")
            for triple in remote:
                Graph.add(self, triple)
        for triple in self._added:  # changes made before the first read
            Graph.add(self, triple)

    # -- reads (all go through triples) -----------------------------------

    def triples(self, triple):  # type: ignore[override]
        self._load()
        return Graph.triples(self, triple)

    def __len__(self) -> int:
        self._load()
        return Graph.__len__(self)

    # -- writes ------------------------------------------------------------

    def add(self, triple):  # type: ignore[override]
        triple = tuple(triple)
        if self._loaded and Graph.__contains__(self, triple):
            return self
        self._removed.discard(triple)
        self._added.add(triple)
        if self._loaded:
            Graph.add(self, triple)
        return self

    def remove(self, triple):  # type: ignore[override]
        self._load()
        for found in list(Graph.triples(self, triple)):
            self._added.discard(found)
            self._removed.add(found)
        Graph.remove(self, triple)
        return self

    def _replace_with(self, source: Graph | None) -> None:
        """Make this graph hold exactly `source` (or nothing)."""
        triples = list(source) if source is not None else []
        self._loaded = True
        self._replaced = True
        self._added.clear()
        self._removed.clear()
        Graph.remove(self, (None, None, None))
        for triple in triples:
            Graph.add(self, triple)

    def _reset_tracking(self) -> None:
        self._added.clear()
        self._removed.clear()
        self._replaced = False


class FusekiStore:
    def __init__(self, dataset_url: str, client: httpx.Client | None = None) -> None:
        """`dataset_url` is the dataset root, e.g. http://localhost:3030/easy."""
        self._base = dataset_url.rstrip("/")
        self._http = client or httpx.Client(timeout=30.0)
        self._graphs: dict[URIRef, _TrackedGraph] = {}

    # -- TripleStore interface ---------------------------------------------

    def graph(self, name: URIRef) -> Graph:
        name = URIRef(name)
        if name not in self._graphs:
            self._graphs[name] = _TrackedGraph(self, name)
        return self._graphs[name]

    def replace_graph(self, name: URIRef, source: Graph) -> None:
        target = self.graph(name)
        # Copy first: `source` may be another tracked graph of this store.
        snapshot = Graph()
        for triple in source:
            snapshot.add(triple)
        target._replace_with(snapshot)  # type: ignore[attr-defined]

    def clear_graph(self, name: URIRef) -> None:
        self.graph(name)._replace_with(None)  # type: ignore[attr-defined]

    def graph_names(self) -> list[URIRef]:
        # No flush: listing must not commit changes the request has not finished validating.
        rows = self._select("SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } }", flush=False)
        names = {row["g"] for row in rows if isinstance(row["g"], URIRef)}
        for name, g in self._graphs.items():  # local state wins over what is stored
            if g._loaded:
                (names.add if Graph.__len__(g) else names.discard)(name)
            elif g._added:
                names.add(name)
        return sorted(names)

    def query(self, sparql: str, graphs: list[URIRef] | None = None) -> list[dict]:
        """Run a SELECT. Pending changes are flushed first, so call it only when they are final."""
        self.flush()
        if graphs:
            # Restrict to the given graphs by moving them into the default graph.
            clauses = "\n".join(f"FROM <{g}>" for g in graphs)
            head, _, rest = sparql.partition("WHERE")
            sparql = f"{head}\n{clauses}\nWHERE{rest}"
        return [{k: v for k, v in row.items()} for row in self._select(sparql, flush=False)]

    def flush(self) -> None:
        """Send all pending changes to Fuseki in a single atomic SPARQL Update."""
        operations: list[str] = []
        for name, g in self._graphs.items():
            if g._replaced:
                operations.append(f"DROP SILENT GRAPH <{name}>")
                triples = list(Graph.triples(g, (None, None, None)))
                if triples:
                    operations.append(_data_block("INSERT", name, triples))
            else:
                if g._removed:
                    operations.append(_data_block("DELETE", name, sorted(g._removed, key=str)))
                if g._added:
                    operations.append(_data_block("INSERT", name, sorted(g._added, key=str)))
        if operations:
            response = self._http.post(
                f"{self._base}/update",
                content=";\n".join(operations).encode("utf-8"),
                headers={"Content-Type": "application/sparql-update"},
            )
            self._check(response)
        for g in self._graphs.values():
            g._reset_tracking()

    def discard(self) -> None:
        """Forget pending changes and cached content."""
        self._graphs.clear()

    # -- HTTP helpers --------------------------------------------------------

    def _fetch(self, name: URIRef) -> str:
        response = self._http.get(
            f"{self._base}/data", params={"graph": str(name)}, headers={"Accept": _NT}
        )
        if response.status_code == 404:  # Fuseki has no empty graphs
            return ""
        self._check(response)
        return response.text

    def _select(self, sparql: str, flush: bool = True) -> list[dict]:
        if flush:
            self.flush()
        response = self._http.post(
            f"{self._base}/sparql",
            data={"query": sparql},
            headers={"Accept": "application/sparql-results+json"},
        )
        self._check(response)
        rows = []
        for binding in response.json()["results"]["bindings"]:
            rows.append({var: _term(cell) for var, cell in binding.items()})
        return rows

    @staticmethod
    def _check(response: httpx.Response) -> None:
        if response.status_code >= 400:
            raise FusekiError(f"Fuseki returned {response.status_code}: {response.text[:300]}")


def _term(cell: dict) -> Node:
    kind, value = cell["type"], cell["value"]
    if kind == "uri":
        return URIRef(value)
    if kind == "bnode":
        return BNode(value)
    return Literal(value, lang=cell.get("xml:lang"), datatype=cell.get("datatype") and URIRef(cell["datatype"]))
