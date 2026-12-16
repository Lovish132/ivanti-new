"""Admin API: view and change the translation engine and its credentials.

Protected by a separate key (`X-Admin-Key`, config admin.api_key). Keys are
write-only: responses return a masked value and whether a key is set, never
the key itself.
"""
from __future__ import annotations

import hmac
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import engine_settings
from ..config import get_settings
from ..errors import ErrorCode, ServiceError
from ..security import key_id

ADMIN_HEADER = "X-Admin-Key"


async def require_admin_key(request: Request) -> None:
    expected = get_settings().admin.api_key
    supplied = request.headers.get(ADMIN_HEADER)
    if not supplied:
        raise ServiceError(ErrorCode.AUTH_MISSING_KEY, f"Missing {ADMIN_HEADER} header")
    if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise ServiceError(ErrorCode.AUTH_INVALID_KEY, f"Invalid {ADMIN_HEADER}")
    request.state.key_id = "admin-" + key_id(supplied)


router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_key)])


def mask(value: str | None) -> str:
    if not value:
        return ""
    return value[:3] + "*" * max(4, len(value) - 6) + value[-3:] if len(value) > 8 else "*" * len(value)


class AzureView(BaseModel):
    endpoint: str
    region: str
    key_masked: str
    key_set: bool
    configured: bool


class GrokView(BaseModel):
    base_url: str
    model: str
    api_key_masked: str
    api_key_set: bool
    configured: bool


class MockView(BaseModel):
    latency_ms: int
    configured: bool = True


class EngineSettingsView(BaseModel):
    active: Literal["mock", "azure", "grok"]
    active_configured: bool
    source: Literal["admin", "env"] = Field(description="admin = saved from the admin page, env = .env / service.yaml")
    updated_at: Optional[str] = None
    mock: MockView
    azure: AzureView
    grok: GrokView


def _view(request: Request) -> EngineSettingsView:
    s = get_settings()
    saved = engine_settings.load_saved()
    a, g = s.azure, s.grok
    return EngineSettingsView(
        active=s.engine.active, active_configured=request.app.state.engine.is_configured(),
        source="admin" if saved else "env", updated_at=(saved or {}).get("updated_at"),
        mock=MockView(latency_ms=s.mock.latency_ms),
        azure=AzureView(endpoint=a.endpoint, region=a.region, key_masked=mask(a.key), key_set=bool(a.key),
                        configured=bool(a.key and a.region and a.endpoint)),
        grok=GrokView(base_url=g.base_url, model=g.model, api_key_masked=mask(g.api_key), api_key_set=bool(g.api_key),
                      configured=bool(g.api_key and g.base_url and g.model)))


class AzureIn(BaseModel):
    endpoint: str = Field(min_length=8)
    region: str = Field(min_length=2)
    key: Optional[str] = Field(None, description="New key. Omit or leave empty to keep the current key.")
    clear_key: bool = False


class GrokIn(BaseModel):
    base_url: str = Field(min_length=8)
    model: str = Field(min_length=1)
    api_key: Optional[str] = Field(None, description="New key. Omit or leave empty to keep the current key.")
    clear_key: bool = False


class EngineSettingsIn(BaseModel):
    active: Literal["mock", "azure", "grok"]
    azure: Optional[AzureIn] = None
    grok: Optional[GrokIn] = None


@router.get("/engine", response_model=EngineSettingsView, summary="Current engine and credentials (keys masked)")
async def get_engine(request: Request) -> EngineSettingsView:
    return _view(request)


@router.put("/engine", response_model=EngineSettingsView,
            summary="Change engine / credentials; applied immediately and saved across restarts")
async def put_engine(body: EngineSettingsIn, request: Request) -> EngineSettingsView:
    s = get_settings()
    values: dict = {"engine": {"active": body.active}}
    if body.azure:
        a = {"endpoint": body.azure.endpoint.strip().rstrip("/"), "region": body.azure.region.strip()}
        if body.azure.clear_key:
            a["key"] = ""
        elif body.azure.key and body.azure.key.strip():
            a["key"] = body.azure.key.strip()
        values["azure"] = a
    if body.grok:
        g = {"base_url": body.grok.base_url.strip().rstrip("/"), "model": body.grok.model.strip()}
        if body.grok.clear_key:
            g["api_key"] = ""
        elif body.grok.api_key and body.grok.api_key.strip():
            g["api_key"] = body.grok.api_key.strip()
        values["grok"] = g
    engine_settings.save(s, values)
    await engine_settings.swap_engine(request.app, s, source="admin")
    return _view(request)


@router.post("/engine/reset", response_model=EngineSettingsView,
             summary="Forget admin changes and use the .env / service.yaml values again")
async def reset_engine(request: Request) -> EngineSettingsView:
    s = get_settings()
    engine_settings.reset(s)
    await engine_settings.swap_engine(request.app, s, source="env")
    return _view(request)
