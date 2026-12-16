"""Web Service Connection (WSC) - the ONLY path from the ITSM side to the
translation service, exactly as an ITSM Web Service Connection would be:
base URL + auth header + timeout + retries, defined per environment (Dev/UAT/Prod).

Every failure is converted to WscError(code, message) so the flows can apply
the fail-safe. Nothing here waits longer than the configured timeout (per try).
Every call is written to the DT_TranslationLog object (metadata only, never text).
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import WscCfg, get_settings
from ..runtime import get_runtime, mask_secret


# Async jobs whose final state is already in the Translation Log (one row per job, even
# when the job is polled again after it finished).
_JOBS_LOGGED: dict[str, None] = {}


def _first_time_logged(job_id: str) -> bool:
    if job_id in _JOBS_LOGGED:
        return False
    _JOBS_LOGGED[job_id] = None
    while len(_JOBS_LOGGED) > 2000:
        _JOBS_LOGGED.pop(next(iter(_JOBS_LOGGED)))
    return True


class WscError(Exception):
    def __init__(self, code: str, message: str, http_status: int | None = None):
        super().__init__(message)
        self.code, self.message, self.http_status = code, message, http_status


@dataclass
class CallContext:
    """Who is calling and for which record - written to the translation log."""
    flow: str = "test"                 # inbound | on_demand | outbound | test
    parent_object: str | None = None
    parent_rec_id: str | None = None
    requested_by: str | None = None


class WebServiceConnection:
    def __init__(self, cfg: WscCfg, simulate_down: bool = False, timeout_override: float | None = None,
                 ctx: CallContext | None = None, capture: bool = False):
        self.cfg = cfg
        self.simulate_down = simulate_down
        self.timeout = float(timeout_override or cfg.timeout_seconds)
        self.ctx = ctx or CallContext()
        self.capture = capture            # keep raw request/response (test page only)
        self.exchanges: list[dict] = []
        # Demo switch: point at an address where nothing listens, so the REAL
        # connection-error path runs (no faked responses).
        self.base_url = (get_settings().demo.unreachable_url if simulate_down else cfg.base_url).rstrip("/")

    @classmethod
    def for_active_env(cls, timeout_override: float | None = None, ctx: CallContext | None = None) -> "WebServiceConnection":
        rt = get_runtime()
        return cls(rt.env.wsc, simulate_down=rt.simulate_service_down, timeout_override=timeout_override, ctx=ctx)

    @property
    def auth_header(self) -> str:
        return self.cfg.auth_header or "X-API-Key"

    # ------------------------------------------------------------------ core
    @staticmethod
    async def _send(method: str, url: str, json_body: Any, headers: dict, timeout: float) -> httpx.Response:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
            return await client.request(method, url, json=json_body, headers=headers)

    async def _call(self, method: str, path: str, json_body: Any = None) -> Any:
        if not self.cfg.base_url:
            raise WscError("WSC_NOT_CONFIGURED", f"{self.cfg.name}: base URL not set")
        headers = {self.auth_header: self.cfg.api_key, "Content-Type": "application/json"}
        url = self.base_url + path
        attempts = max(1, int(self.cfg.retries) + 1)
        last: WscError | None = None
        # One deadline for the whole HTTP call, retries included (RequestTimeoutSeconds).
        # A timeout is final - it is never retried - and an answer that arrives after the
        # deadline (e.g. a busy event loop) counts as a timeout, never as "ok".
        deadline = time.perf_counter() + self.timeout
        timeout_err = WscError("WSC_TIMEOUT", f"{self.cfg.name}: no response within {self.timeout:g}s")
        for attempt in range(1, attempts + 1):
            t0 = time.perf_counter()
            remaining = deadline - t0
            if remaining <= 0:
                raise timeout_err
            try:
                # Wait at most until the deadline, then give up at once. asyncio.wait (not
                # wait_for) does not wait for the abandoned request to finish cancelling - on
                # Windows a pending socket read may only stop when the server finally answers.
                task = asyncio.ensure_future(self._send(method, url, json_body, headers, remaining))
                done, _ = await asyncio.wait({task}, timeout=remaining)
                if not done:
                    task.cancel()
                    task.add_done_callback(lambda t_: t_.cancelled() or t_.exception())
                    raise asyncio.TimeoutError
                resp = task.result()
                if time.perf_counter() > deadline + 0.5:
                    raise asyncio.TimeoutError
            except (httpx.TimeoutException, asyncio.TimeoutError):
                self._record(method, url, headers, json_body, None, None, t0, attempt, timeout_err)
                raise timeout_err
            except httpx.TransportError as exc:
                last = WscError("WSC_UNREACHABLE",
                                f"{self.cfg.name}: cannot reach translation service ({type(exc).__name__})")
                self._record(method, url, headers, json_body, None, None, t0, attempt, last)
                if attempt < attempts:
                    await asyncio.sleep(0.3 * attempt)
                continue
            try:
                body = resp.json()
            except ValueError:
                body = None
            self._record(method, url, headers, json_body, resp.status_code, body, t0, attempt, None)
            if resp.status_code >= 400:
                err = (body or {}).get("error", {}) if isinstance(body, dict) else {}
                last = WscError(err.get("code") or f"HTTP_{resp.status_code}",
                                err.get("message") or f"Translation service returned HTTP {resp.status_code}",
                                resp.status_code)
                retryable = resp.status_code == 429 or resp.status_code >= 500
                if retryable and attempt < attempts:
                    await asyncio.sleep(0.5 * attempt)
                    continue
                raise last
            return body
        assert last is not None
        raise last

    def _record(self, method, url, headers, req_body, status, resp_body, t0, attempt, err) -> None:
        if not self.capture:
            return
        self.exchanges.append({
            "attempt": attempt, "method": method, "url": url,
            "request_headers": {k: (mask_secret(v) if k == self.auth_header else v) for k, v in headers.items()},
            "request_body": req_body, "status": status, "response_body": resp_body,
            "error": f"{err.code}: {err.message}" if err else None,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        })

    async def _logged(self, operation: str, coro_factory, *, chars: int = 0, source: str | None = None,
                      target: str | None = None) -> Any:
        """Run one logical call (with retries) and write one DT_TranslationLog row."""
        from ..translation_log import log_call  # local import: avoids a cycle at start-up
        t0 = time.perf_counter()
        try:
            res = await coro_factory()
        except WscError as exc:
            await log_call(self.ctx, operation, status="failed", error_code=exc.code, char_count=chars,
                           source_lang=source, target_lang=target, latency_ms=int((time.perf_counter() - t0) * 1000))
            raise
        if isinstance(res, dict):
            await log_call(self.ctx, operation, status="ok", char_count=chars,
                           source_lang=res.get("source_lang") or res.get("language") or source,
                           target_lang=res.get("target_lang") or target, engine=res.get("engine"),
                           latency_ms=int((time.perf_counter() - t0) * 1000))
        return res

    # --- translation-service API --------------------------------------------
    async def health(self) -> dict:
        return await self._call("GET", "/health")

    async def detect(self, text: str, client_ref: str | None = None) -> dict:
        return await self._logged("detect", lambda: self._call("POST", "/v1/detect", {"text": text, "client_ref": client_ref}),
                                  chars=len(text))

    def _translate_body(self, text, target_lang, source_lang, client_ref, back_translate) -> dict:
        body = {"text": text, "target_lang": target_lang, "source_lang": source_lang, "client_ref": client_ref,
                "back_translate": back_translate}
        if self.ctx.flow in ("inbound", "on_demand", "outbound"):
            body["direction"] = self.ctx.flow
        return body

    async def translate(self, text: str, target_lang: str, source_lang: str | None = None,
                        client_ref: str | None = None, back_translate: bool = False,
                        operation: str = "translate") -> dict:
        body = self._translate_body(text, target_lang, source_lang, client_ref, back_translate)
        return await self._logged(operation, lambda: self._call("POST", "/v1/translate", body),
                                  chars=len(text), source=source_lang, target=target_lang)

    async def translate_async(self, text: str, target_lang: str, source_lang: str | None = None,
                              client_ref: str | None = None, back_translate: bool = False) -> dict:
        from ..translation_log import log_call
        body = self._translate_body(text, target_lang, source_lang, client_ref, back_translate)
        try:
            res = await self._call("POST", "/v1/translate/async", body)
        except WscError as exc:
            await log_call(self.ctx, "translate_async", status="failed", error_code=exc.code, char_count=len(text),
                           source_lang=source_lang, target_lang=target_lang)
            raise
        await log_call(self.ctx, "translate_async", status="queued", char_count=len(text),
                       source_lang=source_lang, target_lang=target_lang)
        return res

    async def get_job(self, job_id: str) -> dict:
        """Poll an async job. Only the final state is written to the log - once per job."""
        from ..translation_log import log_call
        st = await self._call("GET", f"/v1/jobs/{job_id}")
        if st.get("status") in ("done", "failed") and not _first_time_logged(job_id):
            return st
        if st.get("status") == "done":
            r = st.get("result") or {}
            await log_call(self.ctx, "job", status="ok", char_count=r.get("char_count") or 0,
                           source_lang=r.get("source_lang"), target_lang=r.get("target_lang"),
                           engine=r.get("engine"), latency_ms=r.get("latency_ms"))
        elif st.get("status") == "failed":
            await log_call(self.ctx, "job", status="failed", error_code=(st.get("error") or {}).get("code"))
        return st

    async def test(self) -> dict:
        """'Test translation service' button: health + one real translation,
        with the raw request/response of every HTTP exchange."""
        self.capture = True
        steps = []
        t0 = time.perf_counter()
        try:
            h = await self.health()
            steps.append({"step": "GET /health", "ok": True,
                          "detail": f"status={h.get('status')} engine={h.get('engine')} version={h.get('version')}"})
            sample = get_settings().demo.wsc_test_text
            r = await self.translate(sample, "en", client_ref="wsc-test")
            steps.append({"step": "POST /v1/translate", "ok": True,
                          "detail": f"{r['source_lang']}→{r['target_lang']} via {r['engine']} in {r['latency_ms']} ms",
                          "input": sample, "output": r["translated_text"]})
            ok = True
        except WscError as exc:
            steps.append({"step": "call failed", "ok": False, "detail": f"{exc.code}: {exc.message}"})
            ok = False
        return {"ok": ok, "connection": self.cfg.name, "base_url": self.base_url, "auth_header": self.auth_header,
                "timeout_seconds": self.timeout, "retries": self.cfg.retries,
                "elapsed_ms": int((time.perf_counter() - t0) * 1000), "steps": steps,
                "exchanges": json.loads(json.dumps(self.exchanges, default=str))}
