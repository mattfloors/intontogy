"""An in-process stand-in for Fuseki, backed by rdflib's SPARQL engine.

It speaks the three endpoints FusekiStore uses (Graph Store GET, SPARQL Update, SPARQL Query)
so the SPARQL we generate is parsed and executed for real, without a server. It is not a
replacement for running against Fuseki itself (see conftest `fuseki` parameter).
"""

from urllib.parse import parse_qs

import httpx
from rdflib import Dataset, URIRef


class FakeFuseki:
    def __init__(self) -> None:
        self.ds = Dataset()
        self.updates: list[str] = []  # every update request, to assert on atomicity

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/data"):
            graph = self.ds.graph(URIRef(request.url.params["graph"]))
            if len(graph) == 0:  # like Fuseki: no empty graphs
                return httpx.Response(404, text="Not found")
            return httpx.Response(200, text=graph.serialize(format="nt"))
        if request.method == "POST" and path.endswith("/update"):
            text = request.content.decode("utf-8")
            self.updates.append(text)
            try:
                self.ds.update(text)
            except Exception as e:  # a syntax error here is a bug in the generated SPARQL
                return httpx.Response(400, text=str(e))
            return httpx.Response(204)
        if request.method == "POST" and path.endswith("/sparql"):
            query = parse_qs(request.content.decode("utf-8"))["query"][0]
            result = self.ds.query(query)
            return httpx.Response(200, content=result.serialize(format="json"),
                                  headers={"Content-Type": "application/sparql-results+json"})
        return httpx.Response(404, text=f"unexpected {request.method} {path}")
