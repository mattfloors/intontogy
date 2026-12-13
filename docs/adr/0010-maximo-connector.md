# 0010 Maximo connector

## Decision

- **Read-only, Maximo is master** for locations, assets and work orders (and their classifications). The app never writes back.
- **Two repeatable steps.** `Prepare ontology` adds to the DRAFT what the import needs (base classes Location, Asset, Work order with attributes and relations, and one class per Maximo classification, as a subclass of Asset with the classification's specifications as attributes). A person reviews and publishes it like any change. `Import` then creates and updates instances and synchronises links. The import refuses to run until the published ontology is ready, and says what to do.
- **The mapping lives in the ontology**, as annotations on generated elements (`easy:maximoObject`, `maximoField`, `maximoClassification`, `maximoSpec`, `maximoRelation`). Renaming a class or attribute in the editor does not break the import, and the mapping is versioned with the ontology.
- **Idempotent.** Instances are matched on `Maximo ID` = `<siteid>/<number>`. A second run with unchanged data changes nothing and writes no audit events. Changes in Maximo update values, replace moved links (parent, location, asset of a work order) and clear values Maximo emptied.
- **Never deletes.** Records that disappear from the feed are only counted (`missing_in_source`); a reclassified asset keeps its old class and a problem is reported.
- **Per-record errors do not stop the run.** A record that fails validation (for example a text where a number belongs) is skipped and reported; the others are imported.
- Everything goes through `InstanceService`, so imports are validated and audited like manual edits; the actor is whoever ran it.
- **Source**: `MaximoSource` protocol. Today `FileSource` reads four JSON files shaped like Maximo's REST responses (`{"member": [...]}`). Fictitious data for a made-up plant is in `connectors/maximo/sample/`; `EASY_MAXIMO_DIR` points at another folder. A REST source is a new class behind the same protocol.
- **Permissions**: preparing changes the ontology (ontology-admin); importing writes data (data-editor, and the user must have access to the site); status is readable by any role.

## Performance finding

The first run took 26 s for 28 records and 37 links. Cause: every link validated a copy of the WHOLE site graph, with RDFS inference re-closing the ontology on each call. Now only the source node and its link targets are validated, and the superclass `rdf:type` triples are added directly instead of using inference: 1.3 s for the same import, same results (the whole suite passes unchanged). That is roughly 15 ms per validation, so 10,000 assets is in the order of ten minutes: acceptable for a first load, to be revisited (bulk validation, SPARQL lookups for the key index) before regular large syncs.

## Limits and open points

- The real export's shape is unknown. The importer reads only the fields listed in `connectors/maximo/README.md`; if the pilot's data differs (for example nested hierarchies), only the reader changes.
- Whether the pilot uses classifications is still to be confirmed; without them everything imports as plain Asset.
- Units of measure are put in attribute labels ("Rated power (kW)") until QUDT support exists.
- **Preview**: `commit=false` runs the import and puts the site data and audit trail back (the same technique as action previews), so the numbers are exactly what the real run would do. Shown by the Preview button on the Maximo page.
- No scheduled sync, no REST source, no SAP.
