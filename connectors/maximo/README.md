# Maximo connector data

`sample/` holds **fictitious** data for a made-up chemical plant (`PLANT1`), shaped like the
JSON that Maximo's REST API returns (`{"member": [...]}` with lowercase field names):

| File | Maximo object | Fields used |
|---|---|---|
| `locations.json` | LOCATIONS | location, description, type, status, siteid, parent |
| `classifications.json` | CLASSSTRUCTURE (+ CLASSSPEC) | classstructureid, classificationid, description, parent, hierarchypath, classspec[assetattrid, description, datatype ALN/NUMERIC, measureunitid] |
| `assets.json` | ASSET (+ ASSETSPEC) | assetnum, description, status, siteid, location, parent, classstructureid, serialnum, manufacturer, installdate, priority, assettype, assetspec[assetattrid, alnvalue/numvalue] |
| `workorders.json` | WORKORDER | wonum, description, status, siteid, assetnum, location, worktype, wopriority, targstartdate |

To use real data, export the same four objects to files with these names (or point
`EASY_MAXIMO_DIR` at another folder). If the pilot's real export differs in shape, adapt the
reader in `backend/app/connectors/maximo.py` (`FileSource`); the importer only sees the fields above.
