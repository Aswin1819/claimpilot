"""Who is asking: OIDC access tokens, checked on every call that touches patient data.

The web app signs in with Authorization Code + PKCE (web/lib/oidc.ts) and sends the access token
as `Authorization: Bearer ...`. Here we check it: the signature against the identity provider's
published keys (JWKS), the issuer, the audience (`claimpilot-api`) and the expiry. The person and
their role come only from the token. Nothing the browser sends next to it (a header, a body field)
can change who is acting, and there is no switch that turns the check off.

Roles are Keycloak realm roles. With Okta or Entra ID they are groups mapped to the same names.
Each realm role maps to one ClaimPilot role:

    intake_coordinator -> intake      submits requests; cannot decide them
    nurse_reviewer     -> nurse       approves or pends; cannot deny
    medical_director   -> physician   approves, pends or denies
    compliance         -> compliance  reads everything, including the full audit log; changes nothing
    admin              -> admin       loads new policy editions; sees no patient data

An account holds exactly one of these roles (separation of duties, DECISIONS.md D22).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import HTTPException, Request

from .config import Settings

log = logging.getLogger(__name__)

REALM_ROLES = {
    "intake_coordinator": "intake",
    "nurse_reviewer": "nurse",
    "medical_director": "physician",
    "compliance": "compliance",
    "admin": "admin",
}
ROLES = tuple(REALM_ROLES.values())


@dataclass(frozen=True)
class User:
    """The person acting, as proven by their access token."""

    id: str  # the identity provider's username; recorded as submitter, reviewer and audit actor
    name: str  # display name
    role: str  # one of ROLES


@lru_cache
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=300)


def jwks_key(token: str, settings: Settings):
    url = settings.oidc_jwks_url or f"{settings.oidc_issuer.rstrip('/')}/protocol/openid-connect/certs"
    return _jwks_client(url).get_signing_key_from_jwt(token).key


def verify_token(token: str, settings: Settings, key_for: Callable = jwks_key) -> dict:
    try:
        return jwt.decode(
            token,
            key_for(token, settings),
            algorithms=["RS256"],  # never "none", never HS256 with a public key
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iat", "iss", "sub", "aud"]},
            leeway=30,
        )
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(401, "your sign-in has expired: sign in again") from e
    except jwt.PyJWTError as e:
        log.info("token rejected: %s", e)
        raise HTTPException(401, "invalid access token") from e
    except Exception as e:  # the identity provider's keys could not be fetched
        log.warning("token verification failed: %s", type(e).__name__)
        raise HTTPException(401, "could not verify the access token") from e


def user_from_claims(claims: dict) -> User:
    realm_roles = (claims.get("realm_access") or {}).get("roles", [])
    roles = sorted({REALM_ROLES[r] for r in realm_roles if r in REALM_ROLES})
    if not roles:
        raise HTTPException(
            403, f"your account has no ClaimPilot role (one of {', '.join(REALM_ROLES)}); ask your administrator"
        )
    if len(roles) > 1:
        raise HTTPException(403, "your account holds more than one ClaimPilot role; each account must have exactly one")
    username = claims.get("preferred_username") or claims["sub"]
    return User(id=username[:128], name=(claims.get("name") or username)[:128], role=roles[0])


def current_user(request: Request) -> User:
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "sign in first: no access token was sent")
    from .config import settings

    key_for = getattr(request.app.state, "key_for", jwks_key)
    return user_from_claims(verify_token(header[7:].strip(), settings, key_for))
