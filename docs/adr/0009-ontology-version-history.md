# 0009 Ontology version history

## Decision

- Every publish keeps a **full copy** of the published ontology in its own named graph (`urn:graph:ontology:version:<n>`) and adds a **record** to `urn:graph:ontology:history`: version number, time, publisher, optional note, and the list of changes made. The copy and the record are written in the same atomic update as the publish itself, so a version never exists without its history, and a blocked or failed publish records nothing.
- A **diff** compares any two versions (either order) by taking a snapshot of each (the same user-visible elements the publish preview uses) and reporting added, removed and changed elements with what changed (renamed, datatype, required, target class and so on). Changes cancel out across versions: something added in 2 and removed in 3 does not appear in 1 to 3.
- The current version is always read from the live published graph, never from its copy.
- Full copies are cheap here: an ontology is hundreds to a few thousand triples.
- UI: a History page lists versions (who, when, note, counts) and compares any two; the publish dialog takes an optional note.

## Limits

- Versions published before this feature have no copy: the current one is listed and comparable, older ones are not.
- **Restore** (History page, ontology admin): loads an old version as the DRAFT (only when no draft is in progress). Nothing is published; reviewing it shows what would change, and publishing records a NEW version with the old content (numbered from the latest, note "Restored from version N"). It reuses the publish impact analysis, so it is blocked, with the reasons, when data or actions use something the old version lacks. History is never rewritten.
- The diff shows structure, not the data affected at the time.
