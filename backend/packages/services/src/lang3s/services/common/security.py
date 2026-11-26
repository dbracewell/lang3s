import threading
import time
from dataclasses import dataclass, field
from typing import Annotated

import jwt
import requests
from cachetools import TTLCache
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from lang3s.core import config, get_logger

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


SYSTEM_USER = AuthedUser(user_id="SYSTEM", role=config.system_key)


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


def _verify_api_key(api_key: str) -> AuthedUser | None:
    # Never log the API key: log only the status code or the exception type, and never a traceback.
    try:
        r = requests.get(
            f"{config.auth_url}/api/verify",
            headers={"lang3s-api-key": api_key},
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

    if not isinstance(payload, dict) or not payload.get("valid", False):
        return None

    user_id = payload.get("id")
    if not user_id:
        return None

    return AuthedUser(
        user_id=str(user_id),
        role=payload.get("role"),
        permissions=payload.get("permissions") or {},
    )


def _check_api_key(api_key: str) -> AuthedUser | None:
    with _api_key_cache_lock:
        cached_user = _api_key_cache.get(api_key)
    if cached_user is not None:
        return cached_user
    user = _verify_api_key(api_key)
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
) -> AuthedUser:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if str(credentials.credentials).startswith("lang3s-api-key-"):
        claim = _check_api_key(credentials.credentials)
        if claim:
            return claim

    try:
        return verify_jwks_token(credentials.credentials)
    except AuthTokenError as exc:
        raise HTTPException(status_code=401, detail="Unauthorized") from exc  # noqa: F821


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
            audience=config.auth_url,
            issuer=config.auth_url,
        )
        user_id = payload.get("id")
        if not user_id:
            raise AuthTokenError("Missing token subject")

        return AuthedUser(
            user_id=str(user_id),
            role=payload.get("role"),
            permissions=payload.get("permissions"),
        )
    except jwt.PyJWTError as exc:
        raise AuthTokenError("Invalid token") from exc
