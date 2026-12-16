"""API-key authentication (header configured in service.yaml, default X-API-Key)."""
from __future__ import annotations

import hashlib
import hmac

from fastapi import Request

from .config import get_settings
from .errors import ErrorCode, ServiceError


def key_id(key: str) -> str:
    """Non-reversible short fingerprint used in logs instead of the key."""
    return hashlib.sha256(key.encode()).hexdigest()[:8]


async def require_api_key(request: Request) -> str:
    settings = get_settings()
    supplied = request.headers.get(settings.auth.header)
    if not supplied:
        raise ServiceError(ErrorCode.AUTH_MISSING_KEY)
    for valid in settings.auth.api_keys:
        if hmac.compare_digest(supplied.encode(), valid.encode()):
            request.state.key_id = key_id(supplied)
            return request.state.key_id
    raise ServiceError(ErrorCode.AUTH_INVALID_KEY)
