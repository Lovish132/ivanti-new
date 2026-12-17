"""Mock of Ivanti Neurons for ITSM's OData REST API.

Same URL paths, auth header and JSON shapes as the real tenant:

  GET    {prefix}/api/odata/businessobject/{object}?$filter=&$select=&$top=&$skip=&$orderby=
  GET    {prefix}/api/odata/businessobject/{object}('{RecId}')
  POST   {prefix}/api/odata/businessobject/{object}
  PATCH  {prefix}/api/odata/businessobject/{object}('{RecId}')
  Header Authorization: rest_api_key=<key>

so RealIvantiClient can be pointed at this mock today.
"""
from __future__ import annotations

import hmac
import re

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from ..config import get_settings
from ..mapping import get_mapping
from ..tenant import store
from ..trace import TRACE_HEADER, current_trace

_TARGET = re.compile(r"^(?P<name>[A-Za-z0-9_]+)(?:\('(?P<rec>[^']*)'\))?$")


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "description": message, "message": [message]})


def _check_auth(request: Request) -> JSONResponse | None:
    m = get_mapping()
    raw = request.headers.get(m.api.auth_header, "")
    valid = [m.api.auth_header_value(k) for k in get_settings().mock_odata.api_keys]
    if not raw:
        return _error(401, "ISM_401", f"Missing {m.api.auth_header} header (expected '{m.api.auth_value.format(api_key='<key>')}')")
    if not any(hmac.compare_digest(raw.encode(), v.encode()) for v in valid):
        return _error(401, "ISM_401", "Invalid REST API key")
    return None


def _resolve(target: str):
    m = _TARGET.match(target)
    if not m:
        return None, None, _error(400, "ISM_400", f"Invalid resource path '{target}'")
    om = get_mapping().by_odata(m.group("name"))
    if not om:
        return None, None, _error(404, "ISM_404", f"Business object '{m.group('name')}' not found")
    return om, m.group("rec"), None


def _ctx(request: Request, odata_name: str) -> str:
    return f"{str(request.base_url).rstrip('/')}/api/odata/$metadata#{odata_name}"


def build_router(prefix: str) -> APIRouter:
    r = APIRouter(prefix=f"{prefix}{get_mapping().api.odata_root}", tags=[f"Mock Ivanti OData ({prefix or 'no prefix'})"])

    @r.get("/{target}")
    async def read(request: Request, target: str,
                   filter_: str | None = Query(None, alias="$filter"),
                   select_: str | None = Query(None, alias="$select"),
                   orderby: str | None = Query(None, alias="$orderby"),
                   top: int | None = Query(None, alias="$top"),
                   skip: int | None = Query(None, alias="$skip")):
        if (err := _check_auth(request)) is not None:
            return err
        om, rec_id, err = _resolve(target)
        if err:
            return err
        try:
            if rec_id is not None:
                rec = store.get(om.key, rec_id)
                if not rec:
                    return _error(404, "ISM_404", f"Record '{rec_id}' not found on '{om.display_name}'")
                if select_:
                    rec = {k: rec.get(k) for k in select_.split(",")}
                return {"@odata.context": _ctx(request, om.odata_name) + "/$entity", **rec}
            max_top = get_settings().mock_odata.max_top
            rows, total = store.query(om.key, filter=filter_, select_=select_, orderby=orderby,
                                      top=min(top, max_top) if top is not None else max_top, skip=skip)
            return {"@odata.context": _ctx(request, om.odata_name), "@odata.count": total, "value": rows}
        except store.StoreError as exc:
            return _error(exc.status, f"ISM_{exc.status}", exc.message)

    @r.post("/{target}", status_code=201)
    async def create(request: Request, target: str):
        if (err := _check_auth(request)) is not None:
            return err
        om, rec_id, err = _resolve(target)
        if err:
            return err
        if rec_id is not None:
            return _error(405, "ISM_405", "POST must target the collection, not a record")
        try:
            body = await request.json()
        except Exception:
            return _error(400, "ISM_400", "Request body must be JSON")
        token = current_trace.set(request.headers.get(TRACE_HEADER))
        try:
            rec = store.create(om.key, body, om.display_name)
        except store.StoreError as exc:
            return _error(exc.status, f"ISM_{exc.status}", exc.message)
        finally:
            current_trace.reset(token)
        return JSONResponse(status_code=201, content={"@odata.context": _ctx(request, om.odata_name) + "/$entity", **rec})

    async def _update(request: Request, target: str):
        if (err := _check_auth(request)) is not None:
            return err
        om, rec_id, err = _resolve(target)
        if err:
            return err
        if rec_id is None:
            return _error(405, "ISM_405", "PATCH must target a record: {object}('{RecId}')")
        try:
            body = await request.json()
        except Exception:
            return _error(400, "ISM_400", "Request body must be JSON")
        token = current_trace.set(request.headers.get(TRACE_HEADER))
        try:
            rec = store.update(om.key, rec_id, body, om.display_name)
        except store.StoreError as exc:
            return _error(exc.status, f"ISM_{exc.status}", exc.message)
        finally:
            current_trace.reset(token)
        return {"@odata.context": _ctx(request, om.odata_name) + "/$entity", **rec}

    r.add_api_route("/{target}", _update, methods=["PATCH", "PUT"])
    return r
