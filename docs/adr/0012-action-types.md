# 0012 Action types

Inspired by Palantir Foundry's action types: a named, parameterised transaction that changes several instances and links at once, with conditions and permissions. (The Foundry overview page only gives the idea; rule types, criteria and the rest here are our own design, modelled on how actions work there.)

## Decision

- **An action type is part of the ontology.** It is an `easy:ActionType` node (label, description, required role, a JSON definition) in the ontology graph, so it goes through draft, impact analysis, publish and the version history like classes do. Only published, non-deprecated actions can run. The JSON definition is a departure from "everything is plain OWL/SHACL": actions have no OWL equivalent, and a structured literal is far simpler than a node tree.
- **Definition** = parameters + conditions + steps.
  - *Parameters*: a typed value (string, integer, decimal, boolean, date) or an existing instance of a class; required or optional.
  - *Conditions* (submission criteria): a parameter, or an attribute of an instance parameter, compared with a value (is, is not, greater/less, empty, not empty), each with a message shown when it fails.
  - *Steps* (rules), applied in order: create an instance, change an instance, delete an instance (and its links), create a link, delete a link, and copy or move the links of one instance to another. A step refers to instances by an instance parameter or by an instance created in an earlier step. Attribute values come from a parameter (type must match the attribute) or a fixed value.
- **One transaction.** Steps run through `InstanceService`, so each change is validated and audited like a manual edit; if any step fails, site data and audit trail go back as they were (a snapshot of the site and audit graphs is restored, which also works on the in-memory store). Failed requests still write nothing on Fuseki.
- **Preview is the real thing, rolled back.** `commit=false` executes the action and undoes it, so the effects shown are exactly what would happen. The request then discards any pending Fuseki changes.
- **Permissions.** Running needs `data-editor` at least (the normal write rule); an action can require `ontology-admin`. Defining actions is an ontology change (admin). Viewers cannot run actions.
- **Audit.** Besides the events of each step, one `action` event records which action ran, with its parameters and effects, on every instance it touched, so it shows in their history.
- **Impact analysis.** An attribute, relation or class used by an action cannot be deleted ("action type(s) use it"). Publishing re-validates every action against the draft and is blocked when a change broke one (for example an attribute datatype that no longer matches a parameter). Deprecating an element does not break existing actions, only forbids new use. Action changes appear in the version diff (`definition changed`).
- **Direct editing stays.** Forms, links and Excel/Maximo imports still work; actions are an addition, not the only way to write. Restricting direct edits per class is a possible later step.

## Limits

- No custom-code (function) rules, no webhooks or other side effects, no notifications. Maximo is read-only, so writing back is out of scope for now.
- Copy/move links works on ONE relation per step and one direction (links that start from the instance, or that point to it); "all relations" needs several steps. Links the destination already has are kept, not duplicated. Link attributes travel with the link. A step cannot copy attribute values from another instance, and no step loops over several instances.
- Conditions compare one parameter or one attribute with a constant; no combinations (and/or) and no conditions on the user or on links.
- The result of an action is not undoable as a unit; history shows each change.
- The snapshot used for rollback copies the site graph on every run, which is fine for pilot-sized sites and should become a targeted undo log for 10k-asset sites.
- Relation attributes cannot be set by `create link` (copy/move does carry them).
