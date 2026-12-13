# 0004 - Relations with attributes

Status: accepted

## Context
Some data belongs to the link between two instances, not to either one (for example the date a pump was installed at a location). RDF-star has immature SHACL support.

## Decision
- The plain triple `source --relation--> target` is always stored, so inverse labels, cardinality and traversal work for every relation.
- A relation that has attributes also gets a hidden **link node** per link, typed with a generated **link class** and carrying `easy:relation`, `easy:source`, `easy:target` and the attribute values.
- The link class is created by the first attribute added to the relation, is marked `easy:linkOf`, and is hidden from class lists and the instance UI.
- Attributes of a relation reuse the normal attribute machinery (datatype, required, units later) because they are ordinary attribute shapes on the link class.
- Linking validates everything on copies first; a rejected link leaves no trace. Linking the same pair twice is rejected.
- Required is a separate SHACL shape with severity Warning, so that "missing" only warns while a wrong datatype always blocks.

## Consequences
- Each link with attributes costs a few extra triples.
- Link attributes cannot be edited after creation yet (re-link requires removing the link, which does not exist yet).
- Deleting a relation or instance must also remove its link nodes (to do when deletion is added).
