# 0006 - Fuseki store: one unit of work per request

Status: accepted

## Decision
- `FusekiStore` implements the `TripleStore` interface. Each API request gets its own store. Graphs load lazily on first read, writes are tracked locally, and `flush()` sends them in one SPARQL Update request (atomic in Fuseki). A request that fails (status >= 400) is discarded and writes nothing.
- Writes are serialized with a process-wide lock, so read-modify-write checks (single-target limits, impact analysis, stale-delete blockers) cannot interleave.
- Only SPARQL 1.1 Query/Update and the Graph Store Protocol are used.
- All identifiers are URIs. SHACL shapes got stable URIs instead of blank nodes, because `DELETE DATA` cannot name blank nodes and their labels change between requests.
- Fuseki config: persistent TDB2 dataset `easy` and an in-memory dataset `test` that the automated tests may wipe.
- Docker runs on Colima (a light VM) on the development Mac. Ports are bound to localhost because the update endpoint is unauthenticated.

## Testing
Service and API tests run against: in-memory store, FusekiStore on an in-process fake (executed by rdflib's SPARQL engine), and a real Fuseki when one is reachable.

## Consequences / limits
- Reading a graph loads all of it. Fine for the ontology and pilot-sized sites; before 10k-asset sites, instance lookups, `link()` and impact counts must become SPARQL queries (focus-node SHACL validation, `COUNT`).
- The write lock allows a single backend process. Several workers would need a lock in the database.
- The in-memory store cannot roll back a failed request; services validate before they mutate.
