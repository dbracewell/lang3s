import threading
import time
from dataclasses import dataclass, field
from typing import Annotated

import jwt
import requests
from cachetools import TTLCache
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from lang3s.core import config, get_logger

from .exceptions import UnauthorizedException
from .permissions import PermissionAction

logger = get_logger(__name__)

jwks_client = jwt.PyJWKClient(
    config.jwks_url,
    cache_keys=True,
    cache_jwk_set=True,
    lifespan=3600,
)


@dataclass(frozen=True)
class AuthedUser:
    user_id: str
    role: str
    permissions: dict[str, list[str]] = field(default_factory=dict)

    def has_permission(self, *action: PermissionAction) -> bool:
        for a in action:
            if a.value not in self.permissions.get(a.category, []):
                return False
        return True


class AuthTokenError(Exception):
    pass


API_KEY_CACHE_TTL_SECONDS = 60
# (connect, read) timeouts, so the whole verify request stays within 5 seconds.
API_KEY_VERIFY_TIMEOUT_SECONDS: tuple[float, float] = (2, 3)

# Only successful checks are cached, so a revoked key stops working once its entry expires and a failed check
# (auth server error, timeout, or an invalid key) is retried on the next request. The timer looks up
# time.monotonic at call time so the clock can be controlled in tests.
_api_key_cache: TTLCache[str, AuthedUser] = TTLCache(
    maxsize=1024,
    ttl=API_KEY_CACHE_TTL_SECONDS,
    timer=lambda: time.monotonic(),
)
_api_key_cache_lock = threading.Lock()


def _verify_headers(api_key: str, client_ip: str | None) -> dict[str, str]:
    """Headers for ``/api/verify``: the API key, plus the system key and the caller's IP when they are known.

    With the system key, ``/api/verify`` keys its rate limit on ``x-lang3s-client-ip`` instead of the backend's own
    address, so one client sending bad keys through the backend cannot lock out every other API-key user.
    """
    headers = {"lang3s-api-key": api_key}
    system_key = config.system_key.get_secret_value()
    if system_key:
        headers["x-lang3s-system-key"] = system_key
    if client_ip:
        headers["x-lang3s-client-ip"] = client_ip
    return headers


def _verify_api_key(api_key: str, client_ip: str | None = None) -> AuthedUser | None:
    # Never log the API key or the system key: log only the status code or the exception type, and never a
    # traceback.
    try:
        r = requests.get(
            f"{config.auth_url}/api/verify",
            headers=_verify_headers(api_key, client_ip),
            timeout=API_KEY_VERIFY_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        logger.warning("API key verification request failed: %s", type(exc).__name__)
        return None

    if r.status_code != 200:
        logger.warning("API key verification returned HTTP %d", r.status_code)
        return None

    try:
        payload = r.json()
    except ValueError:
        logger.warning("API key verification returned an invalid JSON body")
        return None

    if not isinstance(payload, dict) or payload.get("valid") is not True:
        return None

    user_id = payload.get("id")
    if not user_id:
        return None

    return AuthedUser(
        user_id=str(user_id),
        role=_role_claim(payload.get("role")),
        permissions=_permissions_claim(payload.get("permissions")),
    )


def _permissions_claim(value: object) -> dict[str, list[str]]:
    """Normalize a permissions claim to dict[str, list[str]].

    A missing, null or non-dict claim means no permissions. Entries with a non-string key or a non-list value are
    dropped, and non-string actions are removed from each list.
    """
    if not isinstance(value, dict):
        return {}
    return {
        category: [action for action in actions if isinstance(action, str)]
        for category, actions in value.items()
        if isinstance(category, str) and isinstance(actions, list)
    }


def _role_claim(value: object) -> str:
    """Normalize a role claim: a missing, null or non-string role becomes an empty string."""
    return value if isinstance(value, str) else ""


def _check_api_key(api_key: str, client_ip: str | None = None) -> AuthedUser | None:
    with _api_key_cache_lock:
        cached_user = _api_key_cache.get(api_key)
    if cached_user is not None:
        return cached_user
    user = _verify_api_key(api_key, client_ip)
    if user is not None:
        with _api_key_cache_lock:
            _api_key_cache[api_key] = user
    return user


security = HTTPBearer(auto_error=False)


def require_auth(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(security),
    ],
    # FastAPI injects the Request only for a plain `Request` annotation, not `Request | None`. The None default keeps
    # direct calls (scripts and tests) working; they send no client IP.
    request: Request = None,  # pyright: ignore[reportArgumentType]
) -> AuthedUser:
    if credentials is None:
        raise UnauthorizedException()

    if str(credentials.credentials).startswith("lang3s-api-key-"):
        # A rejected API key is never tried as a JWT.
        client_ip = request.client.host if request is not None and request.client is not None else None
        claim = _check_api_key(credentials.credentials, client_ip)
        if claim is None:
            raise UnauthorizedException()
        return claim

    try:
        return verify_jwks_token(credentials.credentials)
    except AuthTokenError as exc:
        raise UnauthorizedException() from exc


type AuthenticatedUserDep = Annotated[AuthedUser, Depends(require_auth)]


def verify_jwks_token(token: str) -> AuthedUser:
    """Verifies a Better Auth JWT using the JWKS endpoint and
    returns normalized auth claims."""
    try:
        signing_key = jwks_client.get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=config.jwt_issuer,
            issuer=config.jwt_issuer,
            options={"require": ["exp", "aud", "iss"]},
        )
        user_id = payload.get("id")
        if not user_id:
            raise AuthTokenError("Missing token subject")

        return AuthedUser(
            user_id=str(user_id),
            role=_role_claim(payload.get("role")),
            permissions=_permissions_claim(payload.get("permissions")),
        )
    except jwt.PyJWTError as exc:
        raise AuthTokenError("Invalid token") from exc
