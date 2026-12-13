from __future__ import annotations

import asyncio
import contextvars
import os
from dataclasses import asdict, dataclass
from typing import Callable

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel

from . import auth
from .connectors import maximo
from .actions import ActionForbidden, ActionService
from .excel import MAX_BYTES, ExcelService
from .fuseki_store import FusekiError, FusekiStore
from .instances import InstanceService, ValidationFailed
from .ontology import OntologyError, OntologyService
from .store import MemoryStore, TripleStore

auth.configure_from_env()

app = FastAPI(title="easy-app API", dependencies=[Depends(auth.authorize)])


# -- storage and unit of work ------------------------------------------------
#
# EASY_STORE=memory (default) keeps everything in process memory, handy without Docker.
# EASY_STORE=fuseki uses FUSEKI_URL (default http://localhost:3030/easy). Each request gets
# its own store; its changes are written to Fuseki in one atomic update, and only when the
# request succeeded.

_memory_store = MemoryStore()
_http_client: httpx.Client | None = None


def _default_store_factory() -> TripleStore:
    global _http_client
    if os.environ.get("EASY_STORE", "memory") == "fuseki":
        if _http_client is None:
            _http_client = httpx.Client(timeout=30.0)
        return FusekiStore(os.environ.get("FUSEKI_URL", "http://localhost:3030/easy"), _http_client)
    return _memory_store


store_factory: Callable[[], TripleStore] = _default_store_factory


@dataclass
class _Services:
    store: TripleStore
    ontology: OntologyService
    instances: InstanceService


_current: contextvars.ContextVar[_Services] = contextvars.ContextVar("services")


class _Current:
    """Delegates to the services of the request being handled."""

    def __init__(self, attr: str) -> None:
        self._attr = attr

    def __getattr__(self, name: str):
        return getattr(getattr(_current.get(), self._attr), name)


ontology = _Current("ontology")
instances = _Current("instances")

_write_lock = asyncio.Lock()  # one writer at a time: keeps read-modify-write checks honest


def _finish(store: TripleStore, status_code: int) -> None:
    if status_code < 400:
        store.flush()
    else:
        store.discard()


@app.middleware("http")
async def unit_of_work(request: Request, call_next):
    store = store_factory()
    token = _current.set(_Services(store, OntologyService(store), InstanceService(store)))
    try:
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return await call_next(request)
        async with _write_lock:
            response = await call_next(request)
            await run_in_threadpool(_finish, store, response.status_code)
            return response
    finally:
        _current.reset(token)


class ClassIn(BaseModel):
    label: str
    parent: str | None = None


class AttributeIn(BaseModel):
    label: str
    datatype: str
    required: bool = False


class RelationIn(BaseModel):
    label: str
    range_uri: str
    single: bool = False
    inverse_label: str | None = None


class ClassPatch(BaseModel):
    label: str | None = None


class AttributePatch(BaseModel):
    label: str | None = None
    required: bool | None = None
    datatype: str | None = None
    identifier: bool | None = None


class RelationPatch(BaseModel):
    label: str | None = None
    single: bool | None = None
    inverse_label: str | None = None  # only applied when sent; null removes the inverse


class LinkIn(BaseModel):
    source: str
    relation: str
    target: str
    values: dict[str, object] = {}


class InstanceIn(BaseModel):
    class_uri: str
    values: dict[str, object]


@app.exception_handler(OntologyError)
def _ontology_error(_, exc: OntologyError):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(ActionForbidden)
def _action_forbidden(_, exc: ActionForbidden):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=403, content={"detail": str(exc)})


@app.exception_handler(ValidationFailed)
def _validation_failed(_, exc: ValidationFailed):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=422, content={"violations": exc.violations})


@app.exception_handler(httpx.TransportError)
def _store_unreachable(_, exc: httpx.TransportError):
    from fastapi.responses import JSONResponse

    return JSONResponse(
        status_code=503,
        content={"detail": "The triple store (Fuseki) is not reachable. Is it running?"},
    )


@app.exception_handler(FusekiError)
def _store_error(_, exc: FusekiError):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=502, content={"detail": str(exc)})


def maximo_source() -> maximo.MaximoSource:
    return maximo.default_source()


@app.get("/api/connectors/maximo/status")
def maximo_status() -> dict:
    return maximo.status(_current.get().store, maximo_source())


@app.post("/api/connectors/maximo/prepare")
def maximo_prepare() -> dict:
    return maximo.prepare(_current.get().store, maximo_source())


class MaximoImportIn(BaseModel):
    maximo_site: str


@app.post("/api/sites/{site_id}/maximo/import")
def maximo_import(site_id: str, body: MaximoImportIn, commit: bool = True) -> dict:
    """`commit=false` runs the import and undoes it: a preview of exactly what would change."""
    store = _current.get().store
    report = maximo.import_site(store, maximo_source(), site_id, body.maximo_site, commit=commit)
    if not commit:
        store.discard()  # nothing of the preview may reach the database
    return report


class ActionIn(BaseModel):
    label: str
    description: str = ""
    required_role: str = "data-editor"
    definition: dict


class ActionPatch(BaseModel):
    label: str | None = None
    description: str | None = None
    required_role: str | None = None
    definition: dict | None = None
    deprecated: bool | None = None


class ActionRun(BaseModel):
    parameters: dict[str, object | None] = {}


def _actions() -> ActionService:
    return ActionService(_current.get().store)


@app.get("/api/ontology/actions")
def list_actions(draft: bool = True) -> list[dict]:
    return _actions().list(draft)


@app.post("/api/ontology/actions", status_code=201)
def create_action(body: ActionIn) -> dict:
    return {"uri": _actions().create(body.label, body.definition, body.description, body.required_role)}


@app.patch("/api/ontology/actions")
def update_action(action_uri: str, body: ActionPatch) -> dict:
    _actions().update(action_uri, **body.model_dump())
    return {"ok": True}


@app.delete("/api/ontology/actions")
def delete_action(action_uri: str) -> dict:
    _actions().delete(action_uri)
    return {"ok": True}


@app.post("/api/sites/{site_id}/actions/run")
def run_action(site_id: str, action_uri: str, body: ActionRun, request: Request, commit: bool = True) -> dict:
    """`commit=false` runs the action and rolls it back: a preview of exactly what would change."""
    store = _current.get().store
    result = _actions().run(site_id, action_uri, body.parameters, request.state.user, commit)
    if not commit:
        store.discard()  # nothing of the preview may reach the database
    return result


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@app.get("/api/sites/{site_id}/excel/export")
def excel_export(site_id: str, class_uri: str, template: bool = False) -> Response:
    """Instances of one class as a workbook; `template=true` gives the empty one."""
    content = ExcelService(_current.get().store).export(site_id, class_uri, with_data=not template)
    return Response(content, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="export.xlsx"'})


@app.post("/api/sites/{site_id}/excel/import")
async def excel_import(site_id: str, class_uri: str, request: Request, apply: bool = False) -> dict:
    """The request body is the .xlsx file itself. Without `apply=true` it only checks the file."""
    if int(request.headers.get("content-length") or 0) > MAX_BYTES:
        raise HTTPException(413, "The file is too large")
    body = await request.body()
    service = ExcelService(_current.get().store)
    return await run_in_threadpool(service.import_file, site_id, class_uri, body, apply)


@app.get("/api/me")
def me(request: Request) -> dict:
    user: auth.User = request.state.user
    return {
        "name": user.name,
        "roles": sorted(user.roles),
        "sites": sorted(user.sites),  # empty = all sites
        "can_edit_ontology": user.has(auth.ADMIN),
        "can_edit_data": user.has(auth.EDITOR),
    }


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/ontology/classes")
def list_classes(draft: bool = False) -> list[dict]:
    return [asdict(c) for c in ontology.list_classes(draft=draft)]


@app.post("/api/ontology/classes", status_code=201)
def create_class(body: ClassIn) -> dict:
    return {"uri": ontology.create_class(body.label, body.parent)}


@app.get("/api/ontology/classes/attributes")
def list_attributes(class_uri: str) -> list[dict]:
    return [asdict(a) for a in ontology.list_attributes(class_uri)]


@app.post("/api/ontology/classes/attributes", status_code=201)
def add_attribute(class_uri: str, body: AttributeIn) -> dict:
    return {"uri": ontology.add_attribute(class_uri, body.label, body.datatype, body.required)}


@app.get("/api/ontology/classes/relations")
def list_relations(class_uri: str) -> list[dict]:
    return [asdict(r) for r in ontology.list_relations(class_uri)]


@app.post("/api/ontology/classes/relations", status_code=201)
def add_relation(class_uri: str, body: RelationIn) -> dict:
    return {
        "uri": ontology.add_relation(
            class_uri, body.label, body.range_uri, body.single, body.inverse_label
        )
    }


@app.post("/api/ontology/relations/attributes", status_code=201)
def add_relation_attribute(relation_uri: str, body: AttributeIn) -> dict:
    return {
        "uri": ontology.add_relation_attribute(
            relation_uri, body.label, body.datatype, body.required
        )
    }


@app.get("/api/ontology/describe")
def describe(draft: bool = True) -> dict:
    return ontology.describe(draft=draft)


@app.patch("/api/ontology/classes")
def update_class(class_uri: str, body: ClassPatch) -> dict:
    ontology.update_class(class_uri, label=body.label)
    return {"ok": True}


@app.patch("/api/ontology/classes/attributes")
def update_attribute(attribute_uri: str, body: AttributePatch) -> dict:
    ontology.update_attribute(
        attribute_uri, label=body.label, required=body.required, datatype=body.datatype,
        identifier=body.identifier,
    )
    return {"ok": True}


@app.patch("/api/ontology/classes/relations")
def update_relation(relation_uri: str, body: RelationPatch) -> dict:
    changes: dict = {"label": body.label, "single": body.single}
    if "inverse_label" in body.model_fields_set:
        changes["inverse_label"] = body.inverse_label
    ontology.update_relation(relation_uri, **changes)
    return {"ok": True}


@app.post("/api/ontology/deprecate")
def deprecate(element_uri: str, deprecated: bool = True) -> dict:
    ontology.deprecate(element_uri, deprecated)
    return {"ok": True}


@app.delete("/api/ontology/elements")
def delete_element(element_uri: str) -> dict:
    ontology.delete_element(element_uri)
    return {"ok": True}


@app.get("/api/ontology/usage")
def usage(element_uri: str) -> dict:
    return ontology.usage(element_uri)


@app.get("/api/ontology/publish/preview")
def publish_preview() -> dict:
    return ontology.preview_publish()


@app.post("/api/ontology/draft/discard")
def discard_draft() -> dict:
    ontology.discard_draft()
    return {"ok": True}


class PublishIn(BaseModel):
    note: str | None = None


@app.post("/api/ontology/publish")
def publish(body: PublishIn | None = None) -> dict:
    return {"version": ontology.publish(body.note if body else None)}


@app.get("/api/ontology/versions")
def ontology_versions() -> list[dict]:
    return ontology.versions()


@app.post("/api/ontology/versions/restore")
def restore_version(version: int) -> dict:
    ontology.restore_version(version)
    return {"ok": True}


@app.get("/api/ontology/versions/diff")
def ontology_diff(older: int, newer: int) -> list[dict]:
    return ontology.diff_versions(older, newer)


@app.post("/api/sites/{site_id}/instances", status_code=201)
def create_instance(site_id: str, body: InstanceIn) -> dict:
    result = instances.create(site_id, body.class_uri, body.values)
    return {"uri": result.uri, "warnings": result.warnings}


@app.get("/api/sites/{site_id}/instances")
def list_instances(site_id: str, class_uri: str) -> list[dict]:
    if not class_uri:
        raise HTTPException(400, "class_uri is required")
    return instances.list_by_class(site_id, class_uri)


@app.post("/api/sites/{site_id}/links", status_code=201)
def create_link(site_id: str, body: LinkIn) -> dict:
    warnings = instances.link(site_id, body.source, body.relation, body.target, body.values)
    return {"warnings": warnings}


class InstanceUpdate(BaseModel):
    values: dict[str, object | None]


@app.patch("/api/sites/{site_id}/instances")
def update_instance(site_id: str, instance: str, body: InstanceUpdate) -> dict:
    return {"warnings": instances.update(site_id, instance, body.values)}


@app.get("/api/sites/{site_id}/instances/impact")
def instance_impact(site_id: str, instance: str) -> dict:
    return instances.impact(site_id, instance)


@app.delete("/api/sites/{site_id}/instances")
def delete_instance(site_id: str, instance: str) -> dict:
    return {"removed_links": instances.delete(site_id, instance)}


@app.delete("/api/sites/{site_id}/links")
def delete_link(site_id: str, source: str, relation: str, target: str) -> dict:
    instances.unlink(site_id, source, relation, target)
    return {"ok": True}


@app.get("/api/sites/{site_id}/history")
def instance_history(site_id: str, instance: str) -> list[dict]:
    return instances.history(site_id, instance)


@app.get("/api/sites/{site_id}/relations")
def instance_relations(site_id: str, instance: str) -> list[dict]:
    return instances.relations_of(site_id, instance)
