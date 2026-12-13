# 0013 Identifier attribute

## Decision

- A class can flag ONE of its own attributes as its **identifier**: the attribute that names its instances. It is a plain annotation (`easy:identifier`) on the attribute, set in the editor (Edit attribute -> "Identifier"), versioned with the ontology and shown in the version diff. Flagging another attribute of the same class replaces the first.
- The identifier of a class is the flagged attribute of the nearest class that has one (the class itself, then its ancestors). **Without any flag it is the first attribute**, so every class already works and nothing breaks for existing ontologies.
- It is used in three places: the **label** of an instance in lists and selectors (the server returns it as `label`, instead of the UI guessing a value), the **targets of relation columns in Excel** (and what an export writes there), and the **names in action effects** ("Updated P-1").
- It is not a uniqueness constraint. Two instances with the same identifier value are allowed; Excel rows that point at them are reported as ambiguous and must use the Instance ID.

## Why

Before this, "first attribute" was a hidden convention, and the UI showed an arbitrary value because values come back unordered. Making it a choice fixes the display and removes the surprise in Excel and actions, without a new meta-model concept beyond one annotation.

## Limits

- No uniqueness check (a candidate: warn in the editor or on import when values repeat).
- One identifier per class; composite identifiers are not supported.
