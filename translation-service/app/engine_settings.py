"""Engine settings an administrator can change at runtime (admin API).

Start-up values come from service.yaml / .env. Values saved through the admin
API are written to `admin.overrides_file` and re-applied on every start, so
they survive restarts. "Reset" deletes the file and restores the .env values.

The overrides file holds engine keys. Keep it on a protected volume, or leave
the admin API unused and manage keys in .env / a secret store.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI

from .config import Settings
from .engines.factory import create_engine
from .logging_setup import log_event

# Fields an admin may change, per section. Everything else stays in service.yaml.
EDITABLE: dict[str, tuple[str, ...]] = {
    "engine": ("active",),
    "azure": ("endpoint", "region", "key"),
    "grok": ("base_url", "model", "api_key"),
}

_defaults: dict[str, dict[str, Any]] | None = None


def _snapshot(s: Settings) -> dict[str, dict[str, Any]]:
    return {sec: {f: getattr(getattr(s, sec), f) for f in fields} for sec, fields in EDITABLE.items()}


def _apply(s: Settings, values: dict[str, dict[str, Any]]) -> None:
    for sec, fields in EDITABLE.items():
        for f in fields:
            if f in values.get(sec, {}):
                setattr(getattr(s, sec), f, values[sec][f])


def _path(s: Settings):
    return s.resolve_path(s.admin.overrides_file)


def load_saved() -> dict[str, Any] | None:
    from .config import get_settings
    p = _path(get_settings())
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def init(s: Settings) -> str:
    """Remember the .env values, then apply saved admin values. Returns the source."""
    global _defaults
    _defaults = _snapshot(s)
    saved = load_saved()
    if saved:
        _apply(s, saved.get("values", {}))
        return "admin"
    return "env"


def save(s: Settings, values: dict[str, dict[str, Any]]) -> None:
    _apply(s, values)
    p = _path(s)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "values": _snapshot(s)}, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def reset(s: Settings) -> None:
    if _defaults:
        _apply(s, _defaults)
    p = _path(s)
    if p.exists():
        p.unlink()


async def swap_engine(app: FastAPI, s: Settings, source: str) -> None:
    """Build the engine from current settings and switch to it. The old engine
    is closed a little later so in-flight requests can finish."""
    new = create_engine(s)
    old = app.state.engine
    app.state.engine = new
    app.state.pipeline.engine = new
    log_event("engine_changed", engine=new.name, source=source,
              status="configured" if new.is_configured() else "not_configured")

    async def _close_later() -> None:
        await asyncio.sleep(s.engine.request_timeout_seconds * 4 + 5)
        await old.aclose()

    asyncio.get_running_loop().create_task(_close_later())
