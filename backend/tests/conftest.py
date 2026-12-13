"""Shared fixtures.

`store_factory` runs a test against every store implementation:
  memory       MemoryStore
  fuseki-sim   FusekiStore against an in-process fake (always runs; checks the SPARQL we send)
  fuseki       FusekiStore against a real server at FUSEKI_TEST_URL, skipped when none is running

The real-server dataset is wiped before each test, so the URL must end in /test (the in-memory
dataset defined in deploy/fuseki/config.ttl). Never point it at the persistent dataset.
"""

import os

os.environ.setdefault("EASY_AUTH", "off")  # before app.main is imported; auth has its own tests

import httpx
import pytest

from app.fuseki_store import FusekiStore
from app.store import MemoryStore
from fake_fuseki import FakeFuseki

FUSEKI_TEST_URL = os.environ.get("FUSEKI_TEST_URL", "http://localhost:3030/test")


def real_fuseki_problem() -> str | None:
    """Why the real-server tests cannot run, or None when they can."""
    if not FUSEKI_TEST_URL.rstrip("/").endswith("/test"):
        return "FUSEKI_TEST_URL must end with /test: these tests wipe that dataset"
    root = FUSEKI_TEST_URL.rstrip("/").rsplit("/", 1)[0]
    try:
        httpx.get(f"{root}/$/ping", timeout=1.0).raise_for_status()
    except Exception:
        return f"no Fuseki running at {root} (docker compose -f deploy/docker-compose.yml up fuseki)"
    return None


@pytest.fixture(params=["memory", "fuseki-sim", "fuseki"])
def store_factory(request):
    if request.param == "memory":
        store = MemoryStore()
        yield lambda: store
    elif request.param == "fuseki-sim":
        client = FakeFuseki().client()
        yield lambda: FusekiStore("http://fuseki.invalid/test", client)
    else:
        problem = real_fuseki_problem()
        if problem:
            pytest.skip(problem)
        client = httpx.Client(timeout=30.0)
        client.post(
            f"{FUSEKI_TEST_URL.rstrip('/')}/update",
            content=b"DROP ALL",
            headers={"Content-Type": "application/sparql-update"},
        ).raise_for_status()
        yield lambda: FusekiStore(FUSEKI_TEST_URL, client)
        client.close()
