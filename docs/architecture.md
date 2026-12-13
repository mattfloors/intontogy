# Architecture

Web application to model an industrial ontology (assets, documents, processes) and manage its instances.
Target sectors: pharma/chemical, oil & gas, energy. Everything in this repo is in English.

## Scope and phases

| Phase | Content |
|---|---|
| 1 | Ontology editor + manual instance management (forms generated from SHACL), Excel import/export, audit trail |
| 2 | Maximo connector (read-only), documents (MinIO, OpenSearch), LLM-assisted document-asset linking, Maximo classifications imported as ontology draft |
| 3 | AI: GraphRAG chat with tool-calling agent, per-asset/per-document summaries (Mistral on vLLM, separate GPU server) |
| 4 | SAP connector (read-only), IFC import and viewer |
| 5 | Revit / ACC integration, external interoperability API |

Out of scope for now: interoperability API design (requirement recorded only).

## Deployment model

- One on-premise installation per customer, multiple sites per installation.
- Each site is a named graph in Fuseki, plus one shared graph (organizations, generic documents, manufacturer models).
- No direct relations between instances of two different sites.

## Components

```
frontend/   React + Vite + IBM Carbon + Cytoscape.js (static SPA served by nginx)
backend/    FastAPI (Python): ontology service, instance service, SHACL validation, audit
ontology/   Core ontology (Turtle) + SHACL shapes, versioned in git
connectors/ Maximo (phase 2), SAP and IFC (phase 4)
deploy/     docker-compose: Fuseki, PostgreSQL, Keycloak (MinIO/OpenSearch from phase 2)
```

- **Apache Jena Fuseki**: ontology (published + draft as named graphs) and instances. jena-text for search.
- **PostgreSQL**: audit log, ontology version/draft metadata, import jobs, connector mappings, user preferences.
- **Keycloak**: authentication. Roles: `ontology-admin`, `data-editor`, `viewer`. Data permissions per site.

Backend talks to the triple store through standard SPARQL 1.1 only, behind a data-access layer, so the store can be swapped.

## Ontology

- Core ontology (locked, shipped by us) + customer extensions (editable). One ontology per installation, shared by all sites.
- Core v0.1 classes: Site, Area, Unit, System, FunctionalLocation, PhysicalAsset, Document, DocumentRevision, WorkOrder, MaintenancePlan, FailureEvent, Building, Space, Organization.
- Core relations: partOf/hasPart, installedAt (from/to), connectedTo/feeds/fedBy, describedBy/describes, hasWorkOrder, locatedIn, manufacturedBy.
- Common attributes: tag, name, description, status, external identifiers (system + code).
- Optional ISO 14224 equipment-type package, importable as an editable extension.
- Aligned to ISA-95, IEC 81346, CFIHOS, ISO 14224 through `skos:exactMatch` / `skos:closeMatch`.

### Editor meta-model (what users see)

- **Classes**: hierarchy, multiple inheritance allowed.
- **Relation types**: domain, range, cardinality, optional inverse, optional attributes (stored as hidden link nodes, see ADR 0004).
- **Attributes**: datatype, QUDT unit and quantity kind, enumerations, required flag.
- Labels and descriptions multilingual (`en` default, `it`).

Stored directly as OWL + SHACL in Fuseki, restricted to this profile. Export/import is plain Turtle; unsupported constructs on import are reported and dropped.

### Lifecycle of changes

1. One shared draft per installation.
2. Impact analysis before publishing (affected instances).
3. Publish creates a new immutable version with diff.
4. Used elements are deprecated, never deleted. Unused elements can be deleted (ADR 0005).
5. Publishing shows a preview with the impact on data and is refused while blockers remain.
6. A datatype of an attribute in use cannot change; a migration tool is future work.

### Identifiers

All entities have opaque UUID-based URIs. Tags and external codes (Maximo, SAP, IFC GlobalId) are attributes.

## Data

- Master data: Maximo/SAP (assets, functional locations, work orders, maintenance plans) and IFC (spatial model) are read-only sources. The app is master for documents, document-asset links, process topology and app-created relations.
- Validation: structural violations (datatype, max cardinality, relation range) block saving; missing required fields are warnings and feed a completeness score.
- Audit trail for every instance/relation change: who, when, before/after, source (user, connector, AI).
- Excel templates generated per class for import/export, validated with SHACL.

## UI

- Ontology: class tree + forms; read-only Cytoscape graph view.
- Instances: per-class tables with filters and saved views; instance card (attributes, in/out relations, neighbour graph, history); admin read-only SPARQL console.
- Query builder: later.

## Testing

- pytest, including competency questions written as SPARQL against sample data.
- Playwright end-to-end tests on main flows.

## First milestone (vertical slice)

Create a class with one attribute → publish → create an instance via generated form → see it in the class table. Then widen in this order: relations, hierarchy/inheritance, impact analysis + versions, Excel, audit + views.

## Open items

- Does the pilot (Maximo) use classifications? Needed before phase 2.
- 5-10 real competency questions from maintenance/engineering users.
- Anonymized sample data (Maximo export, documents, IFC file).
- Mistral model licence for on-premise commercial use (verify per model).

## Persistence

Apache Fuseki, one unit of work per request, see ADR 0006. `EASY_STORE=fuseki` selects it; the default in-memory store needs no Docker.
