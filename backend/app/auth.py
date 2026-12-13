"""Authentication (OpenID Connect bearer tokens) and role-based authorization.

Keycloak (or any OIDC provider) signs the access token; this module only VERIFIES it:
signature against the provider's published keys, issuer, audience and expiry. No passwords
or sessions live here.

Roles (realm roles in the token):
  ontology-admin  edits and publishes the ontology (implies the two below)
  data-editor     creates, edits and deletes instances and links (implies viewer)
  viewer          read-only

Sites: a role named `site:<id>` limits the user to that site. A user with no `site:` roles
sees every site; with some, only those. Authorization is DEFAULT DENY: a route that the
policy below does not know is refused, so a forgotten route is never open by accident.
"""

from __future__ import annotations

import contextvars
import logging
import os
import re
from dataclasses import dataclass
from typing import Callable, Protocol

import jwt
from fastapi import HTTPException, Request

log = logging.getLogger("easy.auth")

ADMIN, EDITOR, VIEWER = "ontology-admin", "data-editor", "viewer"
SITE_ROLE_PREFIX = "site:"
_IMPLIES = {ADMIN: {ADMIN, EDITOR, VIEWER}, EDITOR: {EDITOR, VIEWER}, VIEWER: {VIEWER}}


@dataclass(frozen=True)
class User:
    name: str
    roles: frozenset[str]

    @property
    def sites(self) -> frozenset[str]:
        """Sites this user is restricted to; empty means all sites."""
        return frozenset(r[len(SITE_ROLE_PREFIX):] for r in self.roles if r.startswith(SITE_ROLE_PREFIX))

    def has(self, role: str) -> bool:
        return any(role in _IMPLIES.get(r, ()) for r in self.roles)

    def can_see_site(self, site_id: str) -> bool:
        return not self.sites or site_id in self.sites


DEV_USER = User("dev", frozenset({ADMIN}))

_actor: contextvars.ContextVar[str] = contextvars.ContextVar("easy_actor", default="anonymous")


def current_actor() -> str:
    """Name to record in the audit trail for the request being served."""
    return _actor.get()


# -- token verification ------------------------------------------------------------------


class Verifier(Protocol):
    def verify(self, token: str) -> dict: ...


class OidcVerifier:
    """Verifies RS/ES-signed JWTs. `key_for(token)` returns the public key that signed it."""

    ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384"]  # never "none" or HMAC

    def __init__(self, issuer: str, audience: str, key_for: Callable[[str], object]) -> None:
        self.issuer = issuer
        self.audience = audience
        self.key_for = key_for

    @classmethod
    def from_jwks_url(cls, issuer: str, audience: str, jwks_url: str) -> "OidcVerifier":
        client = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600)
        return cls(issuer, audience, lambda token: client.get_signing_key_from_jwt(token).key)

    def verify(self, token: str) -> dict:
        key = self.key_for(token)
        return jwt.decode(
            token,
            key,
            algorithms=self.ALGORITHMS,
            audience=self.audience,
            issuer=self.issuer,
            options={"require": ["exp", "iss", "aud"]},
        )


def user_from_claims(claims: dict) -> User:
    roles = (claims.get("realm_access") or {}).get("roles") or []
    name = claims.get("preferred_username") or claims.get("email") or claims.get("sub") or "unknown"
    return User(str(name), frozenset(str(r) for r in roles))


# -- configuration ----------------------------------------------------------------------


class _Config:
    verifier: Verifier | None = None  # None = authentication switched off (development only)


_config = _Config()


def configure(verifier: Verifier | None) -> None:
    _config.verifier = verifier


def configure_from_env() -> None:
    """EASY_AUTH=off disables authentication (development only); the default is on."""
    if os.environ.get("EASY_AUTH", "oidc").lower() == "off":
        log.warning("AUTHENTICATION IS OFF (EASY_AUTH=off): everyone is an ontology admin")
        configure(None)
        return
    issuer = os.environ.get("EASY_OIDC_ISSUER")
    if not issuer:
        raise RuntimeError(
            "EASY_OIDC_ISSUER is not set. Point it at the Keycloak realm, e.g. "
            "http://localhost:8080/realms/easy, or set EASY_AUTH=off for local development."
        )
    audience = os.environ.get("EASY_OIDC_AUDIENCE", "easy-api")
    jwks = os.environ.get("EASY_OIDC_JWKS_URL", issuer.rstrip("/") + "/protocol/openid-connect/certs")
    configure(OidcVerifier.from_jwks_url(issuer, audience, jwks))


# -- authentication ---------------------------------------------------------------------


def authenticate(request: Request) -> User:
    if _config.verifier is None:
        return DEV_USER
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("Missing bearer token")
    try:
        return user_from_claims(_config.verifier.verify(token))
    except jwt.ExpiredSignatureError:
        raise _unauthorized("Token expired")
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "Identity provider is not reachable")
    except jwt.PyJWTError:
        raise _unauthorized("Invalid token")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


# -- authorization policy ----------------------------------------------------------------

_SITE_PATH = re.compile(r"^/api/sites/([^/]+)(/|$)")
OPEN = "open"  # no login needed
ANY_USER = "any"  # logged in, no particular role


def required_role(method: str, path: str) -> str | None:
    """Role a request needs, OPEN / ANY_USER, or None when the route is unknown (denied)."""
    write = method not in ("GET", "HEAD", "OPTIONS")
    if path == "/api/health":
        return OPEN
    if path == "/api/me":
        return ANY_USER
    if path.startswith("/api/ontology/") or path == "/api/ontology":
        return ADMIN if write else VIEWER
    if path == "/api/connectors/maximo/status":
        return VIEWER
    if path == "/api/connectors/maximo/prepare":
        return ADMIN  # it changes the ontology draft
    if _SITE_PATH.match(path):
        return EDITOR if write else VIEWER
    return None


async def authorize(request: Request) -> None:
    """FastAPI dependency applied to every route."""
    path = request.url.path
    role = required_role(request.method, path)
    if role == OPEN:
        return
    user = authenticate(request)
    request.state.user = user
    _actor.set(user.name)
    if role is None:
        raise HTTPException(403, "Forbidden")
    if role != ANY_USER and not user.has(role):
        raise HTTPException(403, f"This action needs the '{role}' role")
    site = _SITE_PATH.match(path)
    if site and not user.can_see_site(site.group(1)):
        raise HTTPException(403, "No access to this site")
