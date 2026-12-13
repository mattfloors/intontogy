"""Token verification, role enforcement and the audit actor, with locally signed tokens."""

import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from app import auth, main
from app.store import MemoryStore

ISSUER = "http://idp.test/realms/easy"
AUDIENCE = "easy-api"
SITE = "plant-1"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(roles=(), name="alice", key=KEY, issuer=ISSUER, audience=AUDIENCE, exp=3600, alg="RS256"):
    claims = {
        "iss": issuer,
        "aud": audience,
        "exp": int(time.time()) + exp,
        "preferred_username": name,
        "realm_access": {"roles": list(roles)},
    }
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": "k1"})


def bearer(**kw):
    return {"Authorization": f"Bearer {token(**kw)}"}


@pytest.fixture
def client(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(main, "store_factory", lambda: store)
    auth.configure(auth.OidcVerifier(ISSUER, AUDIENCE, lambda t: KEY.public_key()))
    yield TestClient(main.app)
    auth.configure(None)


# -- who is allowed in -------------------------------------------------------------------


def test_health_is_open_everything_else_needs_a_token(client):
    assert client.get("/api/health").status_code == 200
    r = client.get("/api/ontology/classes")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "bad",
    [
        dict(key=OTHER_KEY),  # signed by someone else
        dict(exp=-10),  # expired
        dict(audience="another-api"),
        dict(issuer="http://evil.test/realms/easy"),
    ],
)
def test_bad_tokens_are_rejected(client, bad):
    r = client.get("/api/ontology/classes", headers=bearer(roles=["viewer"], **bad))
    assert r.status_code == 401


def test_unsigned_and_hmac_tokens_are_rejected(client):
    unsigned = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 60,
                           "realm_access": {"roles": ["ontology-admin"]}}, None, algorithm="none")
    assert client.get("/api/ontology/classes", headers={"Authorization": f"Bearer {unsigned}"}).status_code == 401
    # classic downgrade attack: HMAC-sign with the public key as the secret
    public_pem = KEY.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=")
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = b64(json.dumps({"iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 60,
                              "realm_access": {"roles": ["ontology-admin"]}}).encode())
    signature = b64(hmac.new(public_pem, header + b"." + payload, hashlib.sha256).digest())
    forged = (header + b"." + payload + b"." + signature).decode()
    assert client.get("/api/ontology/classes", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_garbage_authorization_header(client):
    for value in ["", "Bearer", "Bearer not.a.jwt", "Basic abc"]:
        assert client.get("/api/ontology/classes", headers={"Authorization": value}).status_code == 401


# -- what each role may do ---------------------------------------------------------------


def _create_class(client, who):
    return client.post("/api/ontology/classes", json={"label": "Pump"}, headers=bearer(roles=who))


def test_ontology_changes_need_the_admin_role(client):
    assert _create_class(client, ["viewer"]).status_code == 403
    assert _create_class(client, ["data-editor"]).status_code == 403
    assert _create_class(client, []).status_code == 403
    assert _create_class(client, ["ontology-admin"]).status_code == 201


def test_everyone_with_a_role_can_read(client):
    for role in ["viewer", "data-editor", "ontology-admin"]:
        assert client.get("/api/ontology/classes", headers=bearer(roles=[role])).status_code == 200
    assert client.get("/api/ontology/classes", headers=bearer(roles=[])).status_code == 403


def test_data_changes_need_the_editor_role(client):
    admin = bearer(roles=["ontology-admin"])
    pump = client.post("/api/ontology/classes", json={"label": "Pump"}, headers=admin).json()["uri"]
    client.post("/api/ontology/publish", headers=admin)
    body = {"class_uri": pump, "values": {}}
    path = f"/api/sites/{SITE}/instances"

    assert client.post(path, json=body, headers=bearer(roles=["viewer"])).status_code == 403
    assert client.post(path, json=body, headers=bearer(roles=["data-editor"])).status_code == 201
    assert client.get(path, params={"class_uri": pump}, headers=bearer(roles=["viewer"])).status_code == 200


def test_site_roles_limit_which_site_a_user_can_use(client):
    admin = bearer(roles=["ontology-admin"])
    pump = client.post("/api/ontology/classes", json={"label": "Pump"}, headers=admin).json()["uri"]
    client.post("/api/ontology/publish", headers=admin)
    body = {"class_uri": pump, "values": {}}

    limited = bearer(roles=["data-editor", "site:plant-1"])
    assert client.post("/api/sites/plant-1/instances", json=body, headers=limited).status_code == 201
    assert client.post("/api/sites/plant-2/instances", json=body, headers=limited).status_code == 403
    assert client.get("/api/sites/plant-2/instances", params={"class_uri": pump}, headers=limited).status_code == 403
    # no site role = every site
    assert client.post("/api/sites/plant-2/instances", json=body, headers=bearer(roles=["data-editor"])).status_code == 201


def test_me_reports_roles_and_permissions(client):
    me = client.get("/api/me", headers=bearer(roles=["data-editor", "site:plant-1"], name="bob")).json()
    assert me == {"name": "bob", "roles": ["data-editor", "site:plant-1"], "sites": ["plant-1"],
                  "can_edit_ontology": False, "can_edit_data": True}
    assert client.get("/api/me").status_code == 401


def test_audit_trail_records_who_made_the_change(client):
    admin = bearer(roles=["ontology-admin"], name="carol")
    pump = client.post("/api/ontology/classes", json={"label": "Pump"}, headers=admin).json()["uri"]
    client.post("/api/ontology/publish", headers=admin)
    uri = client.post(f"/api/sites/{SITE}/instances", json={"class_uri": pump, "values": {}},
                      headers=bearer(roles=["data-editor"], name="dave")).json()["uri"]
    events = client.get(f"/api/sites/{SITE}/history", params={"instance": uri},
                        headers=bearer(roles=["viewer"])).json()
    assert [(e["action"], e["actor"]) for e in events] == [("create", "dave")]


# -- policy and configuration ------------------------------------------------------------


def test_every_route_has_an_explicit_policy():
    """Default deny means a forgotten route would be unusable; this catches it early."""
    for route in main.app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api"):
            continue
        sample = path.replace("{site_id}", "s")
        for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
            assert auth.required_role(method, sample) is not None, f"{method} {path} has no policy"


def test_unknown_paths_are_denied_by_policy():
    assert auth.required_role("GET", "/api/secret") is None
    assert auth.required_role("GET", "/api/ontologyx") is None


def test_roles_imply_lower_roles():
    admin = auth.User("a", frozenset({"ontology-admin"}))
    assert admin.has("data-editor") and admin.has("viewer")
    viewer = auth.User("v", frozenset({"viewer"}))
    assert not viewer.has("data-editor")


def test_startup_requires_an_issuer_unless_auth_is_off(monkeypatch):
    monkeypatch.setenv("EASY_AUTH", "oidc")
    monkeypatch.delenv("EASY_OIDC_ISSUER", raising=False)
    with pytest.raises(RuntimeError, match="EASY_OIDC_ISSUER"):
        auth.configure_from_env()
    monkeypatch.setenv("EASY_AUTH", "off")
    auth.configure_from_env()
    assert auth._config.verifier is None


def test_auth_off_makes_everyone_a_dev_admin(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(main, "store_factory", lambda: store)
    auth.configure(None)
    c = TestClient(main.app)
    assert c.get("/api/me").json()["name"] == "dev"
    assert c.post("/api/ontology/classes", json={"label": "Pump"}).status_code == 201
