"""RealIvantiClient (IVANTI_MODE=real): Ivanti Neurons for ITSM OData REST API.

  {IVANTI_BASE_URL}{path_prefix}/api/odata/businessobject/{object}
  Authorization: rest_api_key={IVANTI_API_KEY}

Works against the client's tenant and, unchanged, against the mock (point
IVANTI_BASE_URL at the mock). Timeouts, retries with backoff on network
errors/429/5xx, and clear actionable error messages.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote as urlquote

import httpx

from ..config import IvantiClientCfg, IvantiConnCfg
from ..mapping import Mapping
from ..trace import TRACE_HEADER, current_trace
from .base import IvantiClient, IvantiError

log = logging.getLogger("mock-ivanti.ivanti_client")


class RealIvantiClient(IvantiClient):
    mode = "real"

    def __init__(self, mapping: Mapping, conn: IvantiConnCfg, cfg: IvantiClientCfg):
        super().__init__(mapping)
        if not conn.base_url:
            raise IvantiError("IVANTI_BASE_URL is not set for the active environment")
        if not conn.api_key:
            raise IvantiError("IVANTI_API_KEY is not set for the active environment")
        self.conn = conn
        self.cfg = cfg
        self.base = conn.base_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeout_seconds), follow_redirects=False)

    # ------------------------------------------------------------------ urls
    def collection_url(self, obj: str) -> str:
        return self.base + self.m.collection_path(obj)

    def record_url(self, obj: str, rec_id: str) -> str:
        return f"{self.collection_url(obj)}('{urlquote(rec_id, safe='')}')"

    def _headers(self) -> dict[str, str]:
        h = {
            self.m.api.auth_header: self.m.api.auth_header_value(self.conn.api_key),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if (trace := current_trace.get()):
            h[TRACE_HEADER] = trace
        return h

    # ------------------------------------------------------------- transport
    async def _request(self, method: str, url: str, obj: str, *, params: dict | None = None,
                       json: Any = None, allow_404: bool = False) -> Any:
        display = self.m.obj(obj).display_name
        last: IvantiError | None = None
        for attempt in range(self.cfg.max_retries + 1):
            try:
                resp = await self._client.request(method, url, params=params, json=json, headers=self._headers())
            except httpx.TimeoutException:
                last = IvantiError(
                    f"The ITSM tenant did not respond within {self.cfg.timeout_seconds:g}s (IVANTI_TIMEOUT_SECONDS). "
                    f"Check tenant availability and network path to {self.base}.", url=url, code="TIMEOUT")
            except httpx.TransportError as exc:
                last = IvantiError(
                    f"Cannot connect to the ITSM tenant at {self.base} ({type(exc).__name__}: {exc}). "
                    "Check IVANTI_BASE_URL, DNS, firewall/proxy and TLS.", url=url, code="CONNECTION")
            else:
                log.info("ivanti %s %s -> %s (attempt %s)", method, url.split("?")[0], resp.status_code, attempt + 1)
                if resp.status_code < 300:
                    return resp.json() if resp.content else None
                if resp.status_code == 404 and allow_404:
                    return None
                detail = _ivanti_message(resp)
                if resp.status_code in (401, 403):
                    raise IvantiError(
                        f"The ITSM tenant rejected the API key (HTTP {resp.status_code}{': ' + detail if detail else ''}). "
                        f"Check IVANTI_API_KEY is a valid REST API key for tenant '{self.conn.tenant}' and that its "
                        f"role can access '{display}'. Header sent: "
                        f"{self.m.api.auth_header}: {self.m.api.auth_value.format(api_key='***')}",
                        status=resp.status_code, url=url, code="AUTH")
                if resp.status_code == 404:
                    raise IvantiError(
                        f"Not found (HTTP 404) at {url.split('?')[0]}. Check the object name '{self.m.obj(obj).odata_name}' "
                        f"in ivanti_mapping.yaml and IVANTI_API_PREFIX (current: '{self.m.api.path_prefix or '(none)'}'; "
                        "some tenants use /HEAT). VERIFY IN TENANT.",
                        status=404, url=url, code="NOT_FOUND")
                if resp.status_code == 400:
                    raise IvantiError(
                        f"The ITSM tenant rejected the request for '{display}' (HTTP 400: {detail or 'bad request'}). "
                        "Check field names in ivanti_mapping.yaml (VERIFY IN TENANT).",
                        status=400, url=url, code="BAD_REQUEST")
                if resp.status_code == 429 or resp.status_code >= 500:
                    last = IvantiError(f"The ITSM tenant returned HTTP {resp.status_code}{': ' + detail if detail else ''}",
                                       status=resp.status_code, url=url, code="SERVER")
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit() and attempt < self.cfg.max_retries:
                        await asyncio.sleep(min(int(retry_after), 10))
                        continue
                else:
                    raise IvantiError(f"The ITSM tenant returned HTTP {resp.status_code}{': ' + detail if detail else ''}",
                                      status=resp.status_code, url=url, code="HTTP")
            if attempt < self.cfg.max_retries:
                await asyncio.sleep(self.cfg.backoff_seconds * (2 ** attempt))
        assert last is not None
        last.message += f" (after {self.cfg.max_retries + 1} attempts)"
        raise last

    # ------------------------------------------------------------ interface
    async def query(self, obj, where=None, *, select=None, orderby=None, top=None):
        params = {k: v for k, v in {
            "$filter": self.build_filter(obj, where),
            "$select": self.build_select(obj, select),
            "$orderby": self.build_orderby(obj, orderby),
            "$top": top,
        }.items() if v is not None}
        body = await self._request("GET", self.collection_url(obj), obj, params=params)
        rows = body.get("value", []) if isinstance(body, dict) else []
        om = self.m.obj(obj)
        return [om.to_logical(r) for r in rows]

    async def get(self, obj, rec_id):
        body = await self._request("GET", self.record_url(obj, rec_id), obj, allow_404=True)
        if not body:
            return None
        if isinstance(body, dict) and isinstance(body.get("value"), list):
            body = body["value"][0] if body["value"] else None
        return self.m.obj(obj).to_logical(body) if body else None

    async def create(self, obj, data):
        om = self.m.obj(obj)
        body = await self._request("POST", self.collection_url(obj), obj, json=om.to_tenant(data))
        return om.to_logical(body or {})

    async def update(self, obj, rec_id, data):
        om = self.m.obj(obj)
        body = await self._request("PATCH", self.record_url(obj, rec_id), obj, json=om.to_tenant(data))
        if not body:  # some tenants answer 204 No Content
            return await self.get(obj, rec_id) or {}
        return om.to_logical(body)

    def describe(self):
        return {"mode": self.mode, "base_url": self.base, "tenant": self.conn.tenant,
                "path_prefix": self.m.api.path_prefix, "incidents_url": self.collection_url("incident")}

    async def aclose(self):
        await self._client.aclose()


def _ivanti_message(resp: httpx.Response) -> str:
    """Ivanti error bodies look like {"code": "...", "description": "...", "message": [...]}."""
    try:
        body = resp.json()
    except Exception:
        return ""
    if isinstance(body, dict):
        msg = body.get("description") or body.get("message") or body.get("error")
        if isinstance(msg, list):
            msg = "; ".join(map(str, msg))
        if isinstance(msg, dict):
            msg = msg.get("message")
        return str(msg)[:300] if msg else ""
    return ""
