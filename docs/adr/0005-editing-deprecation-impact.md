# 0005 - Editing, deprecation, deletion and impact analysis

Status: accepted

## Decision
All edits happen in the single shared draft and reach users only on publish.

| Action | Rule |
|---|---|
| Rename (class, attribute, relation, inverse label) | Always allowed |
| Required flag | Always allowed (a missing value only warns) |
| Attribute datatype | Only while no value is stored |
| Relation "at most one target" | Only if no source already has more than one target |
| Deprecate / restore | Always allowed. Deprecated elements take no new instances, values or links; existing data stays readable. A deprecated class cannot be extended or used in new relations |
| Delete | Only if nothing depends on it: no instances/values/links, no subclasses, not the target of another class's relation. Deleting a class or relation also removes its own attributes, inverse and hidden link class |

Impact analysis (`usage`) counts instances, stored values and links across all sites, and reports structural blockers. The UI shows it before every edit, deprecation and deletion.

Publishing always runs a preview: the diff between published and draft (added / changed / removed, with the data each change touches) plus blockers. Blockers exist because data can change between drafting and publishing: a deletion of an element that has since been used, a datatype change on an attribute that now has values, or a new single-target limit on a relation that now has several. Publishing is refused while any blocker remains.

## Consequences
- A used element can only be retired through deprecation, which is reversible.
- Editing a deprecated or in-use element's datatype requires creating a new attribute (a migration tool is future work).
- `usage` scans the site graphs in memory; against Fuseki it becomes a SPARQL `COUNT` per element.
