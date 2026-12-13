# 0001 - Apache Jena Fuseki as triple store

Status: accepted

## Context
We need an RDF store with SPARQL and SHACL, to be shipped on-premise inside a commercial product. GraphDB has no open source edition, and its Free licence reportedly restricts use in for-profit services.

## Decision
Use Apache Jena Fuseki (Apache 2.0). The backend uses only standard SPARQL 1.1 behind a data-access layer.

## Consequences
- No licence cost or restriction for redistribution.
- No OWL reasoner needed: class-hierarchy queries use `rdfs:subClassOf*`.
- No clustering: one node with backups is enough for the expected volume (10-30M triples per site).
- A large customer can still move to GraphDB Enterprise or Stardog without rewriting the app.
