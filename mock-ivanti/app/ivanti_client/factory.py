"""IvantiClient factory - IVANTI_MODE=mock|real (per active environment).
Going live = IVANTI_MODE=real + IVANTI_BASE_URL + IVANTI_API_KEY. No code changes."""
from __future__ import annotations

from ..config import IvantiConnCfg, get_settings
from ..mapping import get_mapping
from ..runtime import get_runtime
from .base import IvantiClient
from .mock_client import MockIvantiClient
from .real_client import RealIvantiClient

_cache: tuple[tuple, IvantiClient] | None = None


def build_client(conn: IvantiConnCfg | None = None) -> IvantiClient:
    """Create a fresh client (default: active environment). Caller closes it."""
    conn = conn or get_runtime().env.ivanti
    if conn.mode == "real":
        return RealIvantiClient(get_mapping(), conn, get_settings().ivanti_client)
    return MockIvantiClient(get_mapping())


def get_client() -> IvantiClient:
    """Shared client for the active environment; rebuilt when connection settings change."""
    global _cache
    rt = get_runtime()
    conn = rt.env.ivanti
    key = (rt.active_env, rt.version, conn.mode, conn.base_url, conn.api_key)
    if _cache is None or _cache[0] != key:
        _cache = (key, build_client())
    return _cache[1]
