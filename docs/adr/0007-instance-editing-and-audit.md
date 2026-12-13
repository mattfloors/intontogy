# 0007 Instance editing, deletion and audit trail

## Decision

- **Update** sets or clears attribute values (`null` clears). It is validated on a copy first, like creation: a wrong type blocks, a cleared required value only warns. Deprecated attributes cannot get new values but can be cleared.
- **Delete** removes the instance and every link touching it (both directions, plus hidden link nodes). The UI shows the link counts first (`impact`). Instance data has no "unused only" rule, unlike ontology elements (ADR 0005): the user owns the data and the history keeps what was removed.
- **Unlink** removes one link and its hidden node.
- **Audit trail**: every create, update, delete, link and unlink writes an event (action, time, actor, JSON detail, subjects). A link event has both ends as subjects, so it appears in the history of both instances. Deleted instances keep their history, including the values they held.
- Events live in a named graph `urn:graph:audit:<site>` (not under the site prefix, so they never count as data usage). Because they go through the same unit of work as the change, the change and its event are written in one atomic update, or neither is.
- `audit.py` is the only code that knows the layout. The plan was PostgreSQL for the log; this keeps it in step with the data until that is needed. Moving it later is a change to `audit.py` only.

## Limits

- The actor is always `anonymous` until Keycloak login exists.
- Reading history loads the whole site audit graph (same limit as ADR 0006); fine for pilot size, needs a SPARQL query before large sites.
- Not done yet: as-of-date views, restoring a deleted instance from history, bulk edits.
