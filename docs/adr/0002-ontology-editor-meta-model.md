# 0002 - Ontology editor with a simplified meta-model

Status: accepted

## Context
The app must let users define the ontology themselves, but the users are plant engineers, not ontologists.

## Decision
- Users edit a restricted meta-model: classes, relation types (domain, range, cardinality, inverse, attributes), attributes (datatype, QUDT unit, enum, required).
- It is persisted directly as OWL + SHACL in Fuseki, with no internal vocabulary, so import/export is plain Turtle.
- Core ontology is locked; customers add extensions. One ontology per installation.
- Single shared draft, impact analysis, immutable published versions, deprecation instead of deletion.
- Opaque UUID URIs; tags and external codes are attributes.

## Consequences
- Connectors and AI can rely on the locked core.
- Relations with attributes are stored as hidden intermediate nodes (not RDF-star).
- Importing arbitrary OWL is restricted to the profile; the rest is reported and dropped.
