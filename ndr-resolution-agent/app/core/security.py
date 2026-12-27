from dataclasses import dataclass
import hmac
import os
from typing import Optional
from fastapi import Depends, Header, HTTPException


ROLE_RANK = {
    "viewer": 1,
    "operator": 2,
    "admin": 3,
}


@dataclass
class AuthContext:
    actor: str
    role: str


def _configured_keys() -> dict[str, tuple[str, str]]:
    """Return mapping of api_key -> (actor, role) from environment variables."""
    keys: dict[str, tuple[str, str]] = {}
    admin_key = os.getenv("OPS_ADMIN_KEY")
    operator_key = os.getenv("OPS_OPERATOR_KEY")
    viewer_key = os.getenv("OPS_VIEWER_KEY")

    if admin_key:
        keys[admin_key] = ("ops-admin", "admin")
    if operator_key:
        keys[operator_key] = ("ops-operator", "operator")
    if viewer_key:
        keys[viewer_key] = ("ops-viewer", "viewer")

    # Allow local dev/test keys only when explicitly in dev/test mode and no keys are set
    if not keys and os.getenv("APP_ENV", "development").lower() in ("development", "test"):
        keys["dev-admin-key"] = ("dev-admin", "admin")
        keys["dev-operator-key"] = ("dev-operator", "operator")
        keys["dev-viewer-key"] = ("dev-viewer", "viewer")

    return keys


def authenticate_request(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> AuthContext:
    token = x_api_key
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if not token:
        raise HTTPException(status_code=401, detail="Missing authentication credentials")

    for configured_key, (actor, role) in _configured_keys().items():
        if hmac.compare_digest(token, configured_key):
            return AuthContext(actor=actor, role=role)

    raise HTTPException(status_code=401, detail="Invalid authentication credentials")


def require_role(minimum_role: str):
    min_rank = ROLE_RANK[minimum_role]

    def _dependency(auth: AuthContext = Depends(authenticate_request)) -> AuthContext:
        if ROLE_RANK.get(auth.role, 0) < min_rank:
            raise HTTPException(
                status_code=403,
                detail=f"Insufficient permissions: requires {minimum_role} role",
            )
        return auth

    return _dependency
