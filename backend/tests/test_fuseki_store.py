"""FusekiStore behaviour that the shared service tests do not cover."""

import httpx
import pytest
from fastapi.testclient import TestClient
from rdflib import Graph, Literal, URIRef, XSD

from app import main
from app.fuseki_store import FusekiError, FusekiStore
from fake_fuseki import FakeFuseki

G1, G2 = URIRef("urn:graph:one"), URIRef("urn:graph:two")
A, B, C = URIRef("urn:a"), URIRef("urn:b"), URIRef("urn:c")
P = URIRef("urn:p")


@pytest.fixture
def fake():
    return FakeFuseki()


def store(fake):
    return FusekiStore("http://fuseki.invalid/easy", fake.client())


def contents(fake, name):
    return set(fake.ds.graph(name))


def test_changes_reach_fuseki_only_on_flush(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    assert contents(fake, G1) == set()
    s.flush()
    assert contents(fake, G1) == {(A, P, B)}


def test_each_flush_is_a_single_atomic_update_across_graphs(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.graph(G2).add((B, P, C))
    s.flush()
    assert len(fake.updates) == 1
    assert contents(fake, G1) == {(A, P, B)} and contents(fake, G2) == {(B, P, C)}


def test_flush_without_changes_sends_nothing(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.flush()
    s.flush()
    s2 = store(fake)
    _ = len(s2.graph(G1))  # read only
    s2.flush()
    assert len(fake.updates) == 1


def test_updates_are_deltas_not_full_rewrites(fake):
    s = store(fake)
    for i in range(50):
        s.graph(G1).add((URIRef(f"urn:n{i}"), P, B))
    s.flush()

    s2 = store(fake)
    s2.graph(G1).add((A, P, C))
    s2.graph(G1).remove((URIRef("urn:n0"), P, B))
    s2.flush()

    last = fake.updates[-1]
    assert "DROP" not in last
    assert last.count("urn:n") == 1 and "urn:a" in last  # only the two changed triples
    assert (A, P, C) in contents(fake, G1) and (URIRef("urn:n0"), P, B) not in contents(fake, G1)
    assert len(contents(fake, G1)) == 50


def test_writing_to_a_graph_never_downloads_it(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.flush()
    seen = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: (seen.append(r.method), fake._handle(r))[1]))
    s2 = FusekiStore("http://fuseki.invalid/easy", client)
    s2.graph(G1).add((B, P, C))
    s2.flush()
    assert seen == ["POST"]  # no GET of the graph


def test_reads_see_stored_content_plus_pending_changes(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.flush()

    s2 = store(fake)
    g = s2.graph(G1)
    g.add((B, P, C))  # pending, before the first read
    assert set(g) == {(A, P, B), (B, P, C)}
    g.remove((A, P, None))
    assert set(g) == {(B, P, C)}
    assert (A, P, B) in contents(fake, G1)  # not flushed yet


def test_discard_drops_pending_changes(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.discard()
    s.flush()
    assert contents(fake, G1) == set() and fake.updates == []


def test_replace_graph_swaps_the_whole_content(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.graph(G1).add((A, P, C))
    s.flush()

    new = Graph()
    new.add((C, P, A))
    s2 = store(fake)
    s2.replace_graph(G1, new)
    s2.flush()
    assert contents(fake, G1) == {(C, P, A)}


def test_replace_graph_can_copy_from_another_graph_of_the_store(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.flush()

    s2 = store(fake)
    s2.replace_graph(G2, s2.graph(G1))
    s2.clear_graph(G1)
    s2.flush()
    assert contents(fake, G1) == set() and contents(fake, G2) == {(A, P, B)}


def test_clear_graph(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.flush()
    s2 = store(fake)
    s2.clear_graph(G1)
    assert len(s2.graph(G1)) == 0
    s2.flush()
    assert contents(fake, G1) == set()


def test_graph_names_combine_stored_and_pending(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.flush()

    s2 = store(fake)
    s2.graph(G2).add((A, P, B))  # pending only
    assert s2.graph_names() == [G1, G2]
    assert len(fake.updates) == 1  # listing graphs did not commit the pending change
    s2.flush()

    s3 = store(fake)
    s3.clear_graph(G1)
    assert s3.graph_names() == [G2]


def test_values_survive_the_round_trip_exactly(fake):
    tricky = [
        Literal('say "hi"\nnew line \\ slash'),
        Literal("accènti ü 日本語"),
        Literal("5", datatype=XSD.integer),
        Literal("12.50", datatype=XSD.decimal),
        Literal("2024-03-01", datatype=XSD.date),
        Literal("true", datatype=XSD.boolean),
        Literal("hello", lang="en"),
    ]
    s = store(fake)
    for i, lit in enumerate(tricky):
        s.graph(G1).add((A, URIRef(f"urn:p{i}"), lit))
    s.flush()

    back = store(fake).graph(G1)
    for i, lit in enumerate(tricky):
        (got,) = list(back.objects(A, URIRef(f"urn:p{i}")))
        assert (got, got.datatype, got.language) == (lit, lit.datatype, lit.language)
        assert str(got) == str(lit)  # same lexical form, not just an equal value


def test_query_runs_against_stored_data(fake):
    s = store(fake)
    s.graph(G1).add((A, P, B))
    s.flush()
    rows = store(fake).query("SELECT ?o WHERE { GRAPH ?g { ?s <urn:p> ?o } }")
    assert rows == [{"o": B}]


def test_server_errors_are_reported(fake):
    s = FusekiStore("http://fuseki.invalid/easy", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom"))))
    s.graph(G1).add((A, P, B))
    with pytest.raises(FusekiError, match="500"):
        s.flush()


# -- the API: a failed request must leave the store untouched -----------------


def test_failed_requests_write_nothing_and_successful_ones_write_once(fake, monkeypatch):
    monkeypatch.setattr(main, "store_factory", lambda: store(fake))
    c = TestClient(main.app)

    ok = c.post("/api/ontology/classes", json={"label": "Pump"})
    assert ok.status_code == 201 and len(fake.updates) == 1

    bad = c.post("/api/ontology/classes/attributes", params={"class_uri": ok.json()["uri"]},
                 json={"label": "X", "datatype": "blob"})
    assert bad.status_code == 422
    assert len(fake.updates) == 1  # the failed request wrote nothing

    c.get("/api/ontology/describe")
    assert len(fake.updates) == 1  # reads never write
