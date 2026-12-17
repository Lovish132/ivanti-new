"""Admin pages (Admin role): TranslationSettings, People, Web Service Connection,
ITSM tenant connection, translation engine, field mapping, Quick Actions,
Workflows, Translation Log. The demo switch lives on its own router (any user)."""
from __future__ import annotations

import json
import time
from typing import Any
from typing import Literal, Optional

import httpx

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..config import get_settings, load_yaml, resolve
from ..session import require
from ..flows.base import load_translation_settings
from ..flows.registry import registry
from ..ivanti_client.base import IvantiError
from ..ivanti_client.factory import build_client, get_client
from ..mapping import get_mapping
from ..runtime import get_runtime, mask_secret
from ..workflow.engine import workflow_engine
from ..wsc.connection import WebServiceConnection

async def _admin_only(request: Request) -> None:
    await require(request, "configure")


router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(_admin_only)])
demo_router = APIRouter(prefix="/api/admin", tags=["demo"])


def _env(name: str):
    rt = get_runtime()
    if name not in rt.envs:
        raise HTTPException(404, f"Unknown environment '{name}'")
    return rt.envs[name]


# ------------------------------------------------------------ TranslationSettings
@router.get("/settings")
async def get_translation_settings() -> dict:
    s = await load_translation_settings()
    m = get_mapping()
    available = [{"object": m.obj(k).display_name, "fields": [m.obj(k).f(f) for f in fields]}
                 for k, fields in get_settings().translatable_fields.items()]
    return {"settings": s.__dict__, "available": available, "languages": get_settings().languages,
            "object_name": m.obj("translation_settings").display_name}


FALLBACK_STEPS = ("requester_profile", "ticket_detected", "service_desk")


class SettingsIn(BaseModel):
    master_enabled: bool
    auto_translate_inbound: bool
    auto_retranslate_on_update: bool
    service_desk_language: str
    enabled_objects_fields: dict[str, list[str]]
    on_demand_enabled: bool
    outbound_enabled: bool
    async_threshold_chars: int = Field(ge=100)
    allowed_languages: list[str] = Field(min_length=1)
    preview_required: bool
    allow_edit_translation: bool
    include_original: bool
    include_original_position: Literal["above", "below"]
    add_disclaimer: bool
    disclaimer_texts: dict[str, str]
    request_timeout_seconds: int = Field(ge=1, le=120)
    cache_enabled: bool
    target_lang_fallback_order: list[str] = Field(min_length=1)


@router.put("/settings")
async def put_translation_settings(body: SettingsIn) -> dict:
    langs = get_settings().languages
    if body.service_desk_language not in langs:
        raise HTTPException(400, f"Language '{body.service_desk_language}' not enabled")
    bad = [l for l in body.allowed_languages if l not in langs]
    if bad:
        raise HTTPException(400, f"Unknown language(s): {', '.join(bad)}")
    if body.service_desk_language not in body.allowed_languages:
        raise HTTPException(400, "The service desk language must be one of the allowed languages")
    if any(x not in FALLBACK_STEPS for x in body.target_lang_fallback_order):
        raise HTTPException(400, f"Fallback steps must be from {', '.join(FALLBACK_STEPS)}")
    c = get_client()
    current = await load_translation_settings(c)
    data = body.model_dump()
    data["enabled_objects_fields"] = json.dumps({k: v for k, v in body.enabled_objects_fields.items() if v})
    data["allowed_languages"] = json.dumps(body.allowed_languages)
    data["disclaimer_texts"] = json.dumps({k: v for k, v in body.disclaimer_texts.items() if v.strip()}, ensure_ascii=False)
    data["target_lang_fallback_order"] = json.dumps(body.target_lang_fallback_order)
    if current.rec_id:
        await c.update("translation_settings", current.rec_id, data)
    else:
        await c.create("translation_settings", data)
    return await get_translation_settings()


# ------------------------------------------------------------ environments
class EnvIn(BaseModel):
    env: str


@router.put("/environment")
async def set_environment(body: EnvIn) -> dict:
    _env(body.env)
    rt = get_runtime()
    rt.active_env = body.env
    rt.touch()
    rt.save()
    return {"active_env": rt.active_env}


# ------------------------------------------------------------ Web Service Connection
def _wsc_view(name: str) -> dict:
    w = _env(name).wsc
    return {"env": name, "name": w.name, "base_url": w.base_url, "api_key_masked": mask_secret(w.api_key),
            "api_key_set": bool(w.api_key), "timeout_seconds": w.timeout_seconds,
            "auth_header": w.auth_header, "retries": w.retries}


@router.get("/wsc")
async def get_wsc() -> dict:
    rt = get_runtime()
    return {"active_env": rt.active_env, "simulate_service_down": rt.simulate_service_down,
            "source": rt.source, "updated_at": rt.updated_at,
            "environments": [_wsc_view(n) for n in rt.envs]}


class WscIn(BaseModel):
    base_url: str
    auth_header: str = Field("X-API-Key", min_length=1, max_length=60)
    api_key: Optional[str] = None   # blank/None = keep current
    clear_key: bool = False
    timeout_seconds: float = Field(gt=0, le=120)
    retries: int = Field(1, ge=0, le=5)


@router.put("/wsc/{env}")
async def put_wsc(env: str, body: WscIn) -> dict:
    w = _env(env).wsc
    w.base_url = body.base_url.strip()
    if body.clear_key:
        w.api_key = ""
    elif body.api_key and body.api_key.strip():
        w.api_key = body.api_key.strip()
    w.timeout_seconds = body.timeout_seconds
    w.auth_header = body.auth_header.strip()
    w.retries = body.retries
    get_runtime().touch()
    get_runtime().save()
    return _wsc_view(env)


@router.post("/wsc/{env}/test")
async def test_wsc(env: str) -> dict:
    rt = get_runtime()
    down = rt.simulate_service_down and env == rt.active_env
    return await WebServiceConnection(_env(env).wsc, simulate_down=down).test()


# ------------------------------------------------------------ Ivanti connection
def _ivanti_view(name: str) -> dict:
    conn = _env(name).ivanti
    m = get_mapping()
    base = conn.base_url.rstrip("/")
    return {"env": name, "mode": conn.mode, "base_url": conn.base_url, "tenant": conn.tenant,
            "api_key_masked": mask_secret(conn.api_key), "api_key_set": bool(conn.api_key),
            "path_prefix": m.api.path_prefix, "auth_header": m.api.auth_header,
            "auth_value_example": m.api.auth_value.format(api_key="***"),
            "incidents_url": base + m.collection_path("incident")}


@router.get("/ivanti")
async def get_ivanti() -> dict:
    rt = get_runtime()
    return {"active_env": rt.active_env, "source": rt.source, "updated_at": rt.updated_at,
            "environments": [_ivanti_view(n) for n in rt.envs]}


class IvantiIn(BaseModel):
    mode: Literal["mock", "real"]
    base_url: str
    tenant: str = ""
    api_key: Optional[str] = None
    clear_key: bool = False


@router.put("/ivanti/{env}")
async def put_ivanti(env: str, body: IvantiIn) -> dict:
    conn = _env(env).ivanti
    conn.mode = body.mode
    conn.base_url = body.base_url.strip()
    conn.tenant = body.tenant.strip()
    if body.clear_key:
        conn.api_key = ""
    elif body.api_key and body.api_key.strip():
        conn.api_key = body.api_key.strip()
    get_runtime().touch()
    get_runtime().save()
    return _ivanti_view(env)


@router.post("/ivanti/{env}/test")
async def test_ivanti(env: str) -> dict:
    """'Test Ivanti connection': read one Incident, exactly like `python -m app.check_ivanti`."""
    t0 = time.perf_counter()
    steps = []
    client = None
    try:
        client = build_client(_env(env).ivanti)
        steps.append({"step": "client", "ok": True, "detail": json.dumps(client.describe())})
        rows = await client.query("incident", top=1, orderby="created_on desc")
        steps.append({"step": f"GET {get_mapping().obj('incident').odata_name}?$top=1", "ok": True,
                      "detail": f"{len(rows)} record(s) returned"})
        if rows:
            inc = await client.get("incident", rows[0]["rec_id"])
            steps.append({"step": f"GET {get_mapping().obj('incident').odata_name}('{rows[0]['rec_id'][:8]}…')",
                          "ok": bool(inc), "detail": f"Incident #{inc.get('number')} · {inc.get('status')}" if inc else "not found"})
        ok = all(s["ok"] for s in steps)
    except IvantiError as exc:
        steps.append({"step": "failed", "ok": False, "detail": exc.message})
        ok = False
    finally:
        if client:
            await client.aclose()
    return {"ok": ok, "env": env, "elapsed_ms": int((time.perf_counter() - t0) * 1000), "steps": steps}


@router.post("/connections/reset")
async def reset_connections() -> dict:
    """Forget every saved admin change (WSC, Ivanti connection, active environment)
    and use the .env / environments.yaml values again."""
    get_runtime().reset()
    return {"active_env": get_runtime().active_env, "source": "env"}


# ------------------------------------------------------------ translation engine
# The engine lives in the translation service. This page manages it through the
# service's admin API at the ACTIVE environment's WSC base URL.
async def _engine_call(method: str, path: str, body: Any = None) -> dict:
    rt = get_runtime()
    cfg = get_settings().translation_admin
    base = rt.env.wsc.base_url.rstrip("/")
    if not base:
        raise HTTPException(400, f"{rt.env.wsc.name}: base URL not set (Integrations → Web Service Connection)")
    try:
        async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
            resp = await client.request(method, base + path, json=body, headers={"X-Admin-Key": cfg.api_key})
    except httpx.TimeoutException:
        raise HTTPException(504, f"Translation service at {base} did not answer within {cfg.timeout_seconds:g}s")
    except httpx.TransportError:
        raise HTTPException(502, f"Cannot reach the translation service at {base}. Start it, or fix the base URL "
                                 f"under Integrations → Web Service Connection ({rt.active_env}).")
    try:
        data = resp.json()
    except ValueError:
        data = None
    if resp.status_code >= 400:
        err = (data or {}).get("error", {}) if isinstance(data, dict) else {}
        msg = err.get("message") or f"HTTP {resp.status_code}"
        if resp.status_code == 401:
            msg += " - TS_ADMIN_API_KEY must match on both services"
        elif resp.status_code == 404:
            msg = f"{base} has no admin API (/admin/engine). Is this the translation service?"
        raise HTTPException(resp.status_code if resp.status_code < 500 else 502, msg)
    return {**data, "service_url": base, "env": rt.active_env, "wsc_name": rt.env.wsc.name}


@router.get("/engine")
async def get_engine() -> dict:
    return await _engine_call("GET", "/admin/engine")


@router.put("/engine")
async def put_engine(body: dict) -> dict:
    return await _engine_call("PUT", "/admin/engine", body)


@router.post("/engine/reset")
async def reset_engine() -> dict:
    return await _engine_call("POST", "/admin/engine/reset")


# ------------------------------------------------------------ mapping / workflow / demo
@router.get("/mapping")
async def mapping() -> dict:
    m = get_mapping()
    return {"api": m.api.__dict__, "objects": [
        {"key": o.key, "display_name": o.display_name, "odata_name": o.odata_name,
         "url_path": m.collection_path(o.key), "fields": o.fields} for o in m.objects.values()]}


@router.get("/workflow")
async def workflow() -> dict:
    return {"triggers": [{"name": t.name, "object": get_mapping().obj(t.obj).display_name, "event": f"on {t.event}"}
                         for t in workflow_engine.triggers()],
            "excluded_objects": [get_mapping().obj(k).display_name for k in get_settings().workflow.excluded_objects],
            "flows": [f.info() for f in registry.all()]}


class DemoIn(BaseModel):
    simulate_service_down: bool


@demo_router.get("/demo")
async def get_demo() -> dict:
    return {"simulate_service_down": get_runtime().simulate_service_down}


@demo_router.put("/demo")
async def put_demo(body: DemoIn) -> dict:
    get_runtime().simulate_service_down = body.simulate_service_down
    return {"simulate_service_down": body.simulate_service_down}


# ------------------------------------------------------------ People (PreferredLanguage, roles)
@router.get("/people")
async def people() -> dict:
    c = get_client()
    out = []
    for key in ("employee", "contact"):
        for p in await c.query(key, orderby="display_name", top=500):
            out.append({"type": get_mapping().obj(key).display_name, "key": key, "rec_id": p["rec_id"],
                        "display_name": p.get("display_name"), "email": p.get("email"),
                        "preferred_language": p.get("preferred_language"),
                        "roles": [r.strip() for r in (p.get("roles") or "").split(",") if r.strip()],
                        "is_agent": bool(p.get("is_agent")),
                        "department": p.get("department") or p.get("company")})
    return {"people": out, "roles": list(get_settings().roles), "languages": get_settings().languages}


class PersonIn(BaseModel):
    preferred_language: Optional[str] = None
    roles: Optional[list[str]] = None


@router.put("/people/{key}/{rec_id}")
async def put_person(key: Literal["employee", "contact"], rec_id: str, body: PersonIn) -> dict:
    data: dict = {}
    if body.preferred_language is not None:
        lang = body.preferred_language.lower()
        if lang and lang not in get_settings().languages:
            raise HTTPException(400, f"Language '{lang}' not enabled")
        data["preferred_language"] = lang or None
    if body.roles is not None and key == "employee":
        unknown = [r for r in body.roles if r not in get_settings().roles]
        if unknown:
            raise HTTPException(400, f"Unknown role(s): {', '.join(unknown)}")
        data["roles"] = ",".join(body.roles)
        data["is_agent"] = "Service Desk Analyst" in body.roles
    if not data:
        raise HTTPException(400, "Nothing to update")
    await get_client().update(key, rec_id, data)
    return {"status": "saved"}


# ------------------------------------------------------------ Quick Actions / Workflows (designer views)
def _quick_actions() -> dict:
    return load_yaml(resolve(get_settings().app.quick_actions_file))


@router.get("/quick-actions")
async def quick_actions() -> dict:
    rt = get_runtime()
    qa = _quick_actions()
    return {**qa, "environment": rt.active_env, "wsc_name": rt.env.wsc.name}


@router.get("/quick-actions/export")
async def quick_actions_export():
    from fastapi.responses import JSONResponse
    return JSONResponse(_quick_actions(), headers={"Content-Disposition": 'attachment; filename="quick_actions.json"'})


@router.get("/workflows")
async def workflows() -> dict:
    wf = load_yaml(resolve(get_settings().app.workflows_file))
    wf["registered_triggers"] = [{"name": t.name, "object": get_mapping().obj(t.obj).display_name, "event": f"on {t.event}"}
                                 for t in workflow_engine.triggers()]
    wf["excluded_objects"] = [get_mapping().obj(k).display_name for k in get_settings().workflow.excluded_objects]
    return wf


# ------------------------------------------------------------ Translation Log (metadata only)
@router.get("/translation-log")
async def translation_log(flow: Optional[str] = None, status: Optional[str] = None, engine: Optional[str] = None,
                          user: Optional[str] = None, obj: Optional[str] = None, rec: Optional[str] = None,
                          limit: int = 300) -> dict:
    where = {k: v for k, v in (("flow", flow), ("status", status), ("engine", engine), ("requested_by", user),
                               ("parent_object", obj)) if v}
    rows = await get_client().query("translation_log", where or None, orderby="created_on desc", top=min(limit, 500))
    if rec:
        rows = [r for r in rows if (r.get("parent_rec_id") or "").upper().startswith(rec.upper())]
    all_rows = await get_client().query("translation_log", select=["flow", "status", "engine", "requested_by",
                                                                    "parent_object"], top=500)
    facets = {k: sorted({r.get(k) for r in all_rows if r.get(k)}) for k in
              ("flow", "status", "engine", "requested_by", "parent_object")}
    # Object filter always offers every translatable object (e.g. Journal.Notes before its first call)
    m = get_mapping()
    facets["parent_object"] = sorted(set(facets["parent_object"]) | {m.obj(k).display_name for k in
                                     ("incident", "servicereq", "journal_email", "journal_note")})
    return {"rows": rows, "facets": facets}
