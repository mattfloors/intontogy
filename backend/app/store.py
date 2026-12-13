"""Triple store access layer.

The rest of the backend only uses this interface (standard SPARQL 1.1 semantics),
so Fuseki can be swapped in for the in-memory store without touching the services.
"""

from __future__ import annotations

from typing import Protocol

from rdflib import Dataset, Graph, URIRef


class TripleStore(Protocol):
    def graph(self, name: URIRef) -> Graph:
        """Return a mutable view of the named graph (created on demand)."""

    def replace_graph(self, name: URIRef, source: Graph) -> None:
        """Replace the whole content of a named graph."""

    def clear_graph(self, name: URIRef) -> None: ...

    def graph_names(self) -> list[URIRef]:
        """Names of all non-empty named graphs."""

    def flush(self) -> None:
        """Persist pending changes (a no-op for stores that write through)."""

    def discard(self) -> None:
        """Drop pending changes after a failed unit of work."""

    def query(self, sparql: str, graphs: list[URIRef] | None = None) -> list[dict]:
        """Run a SELECT over the union of the given graphs (all if None)."""


class MemoryStore:
    """In-memory store for tests and local development without Docker."""

    def __init__(self) -> None:
        self._ds = Dataset()

    def graph(self, name: URIRef) -> Graph:
        return self._ds.graph(name)

    def replace_graph(self, name: URIRef, source: Graph) -> None:
        target = self._ds.graph(name)
        target.remove((None, None, None))
        for triple in source:
            target.add(triple)

    def clear_graph(self, name: URIRef) -> None:
        self._ds.graph(name).remove((None, None, None))

    def graph_names(self) -> list[URIRef]:
        return [g.identifier for g in self._ds.graphs() if len(g) > 0]

    def flush(self) -> None:
        """Writes go straight to memory, so there is nothing to persist."""

    def discard(self) -> None:
        """Memory writes cannot be rolled back; services validate before they mutate."""

    def query(self, sparql: str, graphs: list[URIRef] | None = None) -> list[dict]:
        if graphs is None:
            source: Graph = Graph()
            for g in self._ds.graphs():
                for triple in g:
                    source.add(triple)
        else:
            source = Graph()
            for name in graphs:
                for triple in self._ds.graph(name):
                    source.add(triple)
        return [
            {str(k): v for k, v in row.asdict().items()}
            for row in source.query(sparql)
        ]


def copy_graph(g):
    """A plain in-memory copy of a graph (to restore it later)."""
    from rdflib import Graph

    out = Graph()
    for triple in g:
        out.add(triple)
    return out
