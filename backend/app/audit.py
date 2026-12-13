"""Audit trail: an append-only log of what changed on instance data, per site.

Events live in their own named graph (`urn:graph:audit:<site>`), so the unit of work writes
the change and its audit event in the same atomic update: there is never one without the
other. The functions here are the only code that knows that layout, so the log can move to
PostgreSQL later without touching the services.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from rdflib import XSD, Literal, URIRef

from .auth import current_actor
from .namespaces import EASY, audit_graph, new_uri
from .store import TripleStore



def record(
    store: TripleStore,
    site_id: str,
    action: str,
    subjects: list[str],
    detail: dict,
) -> None:
    g = store.graph(audit_graph(site_id))
    event = new_uri(str(uuid.uuid4()))
    when = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    g.add((event, EASY.action, Literal(action)))
    g.add((event, EASY.at, Literal(when, datatype=XSD.dateTime)))
    g.add((event, EASY.actor, Literal(current_actor())))
    g.add((event, EASY.detail, Literal(json.dumps(detail, default=str, sort_keys=True))))
    for s in subjects:
        g.add((event, EASY.subject, URIRef(s)))


def history(store: TripleStore, site_id: str, subject: str) -> list[dict]:
    """Events that involve `subject`, newest first."""
    g = store.graph(audit_graph(site_id))
    out = []
    for event in g.subjects(EASY.subject, URIRef(subject)):
        out.append(
            {
                "action": str(next(g.objects(event, EASY.action), "")),
                "at": str(next(g.objects(event, EASY.at), "")),
                "actor": str(next(g.objects(event, EASY.actor), "")),
                "detail": json.loads(str(next(g.objects(event, EASY.detail), "{}"))),
            }
        )
    return sorted(out, key=lambda e: e["at"], reverse=True)
