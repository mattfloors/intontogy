# 0011 Excel import and export per class

## Decision

- **One class at a time.** The workbook has a `Data` sheet (an `Instance ID` column, then one column per attribute of the class, inherited ones included, deprecated ones left out) and a `Help` sheet. Required columns have a red header. An empty export is the template. Export lists only instances whose class is exactly the chosen one, so rows are homogeneous; subclass instances come out of their own class.
- **Update or create by `Instance ID`.** A row with the ID of an instance of this class updates it; a row without one creates a new instance. An empty cell means "no value" (it clears the value on an update). Columns absent from the file are left alone. Columns are matched by title, and an unknown title rejects the whole file instead of being ignored silently.
- **Same rules as the forms.** Rows go through `InstanceService` (SHACL), so wrong types block and missing required values only warn, and every change is audited like a manual edit.
- **All or nothing.** A "check" pass validates every row without writing (`dry_run` on create and update); only if no row has an error does a second pass write. Errors carry the Excel row number. This also keeps a fixed file safe to upload again.
- **Check, then import** in the UI; the Import button is enabled only after a clean check.
- **Safety.** Uploaded workbooks are read with `data_only` (formulas are never evaluated; a formula without a stored result reads as empty) and with `defusedxml` installed so openpyxl refuses malicious XML. Text starting with `=`, `+`, `-` or `@` is exported as a text cell, never a formula. Limits: 10 MB and 5,000 rows per file (each row is validated twice).
- **Relations are columns** titled `→ <relation> (<target class>)`, one per active relation the class can start (inherited ones included). A cell lists the targets by their **identifier**, which is the value of the target class's IDENTIFIER attribute (see ADR 0013; without a flag, the first attribute, so Maximo classes use `Maximo ID`), separated by `;`. An Instance ID is accepted too, and is what an export writes when a target has no identifier or its identifier is not unique. The cell is the whole set of targets: missing ones are removed, new ones added, an empty cell removes them all, and a column absent from the file is left alone. An unknown or ambiguous identifier, or more than one target on a single-target relation, is a row error. Targets are found among the instances of the relation's target class and its subclasses.
- Permissions: export is a read (any role); import is a write (data-editor, with site access).

## Limits

- The identifier is a naming attribute, not an enforced unique key. If two instances share its value, rows that point at them fail as ambiguous and must use the Instance ID.
- Targets must already exist: a row cannot link to an instance created by another row of the same file. Load the target class first (or import in two rounds for relations within one class).
- Relation attributes (the data carried by a link) cannot be set from Excel; links created there get none, and required ones show up as warnings.
- A file without `Instance ID` creates new instances on every import; there is no matching on a business key yet. Export first if you want to update.
- Booleans accept true/false, yes/no, 1/0 (also Italian si/no, vero/falso); dates must be real Excel dates or `YYYY-MM-DD`.
- Units of measure are not in the sheet, and there are no dropdowns or cell-level validation in Excel itself.
