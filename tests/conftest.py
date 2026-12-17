"""Test stack: starts its own processes on separate ports with throw-away data, so a demo
running on 8080/8090 is never touched.

  translation-service  :18280  mock engine, 100 ms latency
  translation-service  :18281  "slow" instance: 3 s engine latency, 2 s engine timeout (timeout tests)
  translation-service  :18282  "20 s" instance: engine sleeps 20 s; service request timeout 15 s,
                               engine timeout 60 s (so only the 15 s limits can fire)
  mock ITSM console    :18290  -> WSC points at :18280
  SMTP sink            :18225  (create <tmp>/mail/DOWN to make it refuse connections)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
TS_PORT, TS_SLOW_PORT, TS_20S_PORT, MI_PORT, SMTP_PORT = 18280, 18281, 18282, 18290, 18225
TS_URL, TS_SLOW_URL, TS_20S_URL, MI_URL = (f"http://127.0.0.1:{p}" for p in (TS_PORT, TS_SLOW_PORT, TS_20S_PORT, MI_PORT))
API_KEY, ADMIN_KEY = "dev-ts-key-change-me", "dev-ts-admin-key-change-me"
WAIT = float(os.environ.get("TEST_WAIT_SECONDS", "120"))   # this machine can be slow


def _wait_http(url: str, timeout: float = WAIT) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if httpx.get(url, timeout=5).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"{url} did not come up within {timeout:.0f}s")


def _clean_env(extra: dict) -> dict:
    env = {k: v for k, v in os.environ.items()}
    env.update({k: str(v) for k, v in extra.items()})
    return env


@pytest.fixture(scope="session")
def stack():
    tmp = Path(tempfile.mkdtemp(prefix="dt-tests-"))
    procs: list[subprocess.Popen] = []
    logs = []

    def start(args, cwd, env, name):
        log = open(tmp / f"{name}.log", "w", encoding="utf-8")
        logs.append(log)
        procs.append(subprocess.Popen(args, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT))

    common_ts = {"TRANSLATION_ENGINE": "mock", "TS_API_KEYS": API_KEY, "TS_ADMIN_API_KEY": ADMIN_KEY,
                 "PYTHONIOENCODING": "utf-8"}
    start([PY, str(ROOT / "tests/helpers/smtp_sink.py"), str(SMTP_PORT), str(tmp / "mail")], ROOT, _clean_env({}), "smtp")
    start([PY, "-m", "uvicorn", "app.main:app", "--port", str(TS_PORT)], ROOT / "translation-service",
          _clean_env({**common_ts, "MOCK_ENGINE_LATENCY_MS": 100, "TS_DB_URL": f"sqlite:///{tmp / 'ts.db'}",
                      "TS_ADMIN_OVERRIDES_FILE": tmp / "engine.json"}), "ts")
    start([PY, "-m", "uvicorn", "app.main:app", "--port", str(TS_SLOW_PORT)], ROOT / "translation-service",
          _clean_env({**common_ts, "MOCK_ENGINE_LATENCY_MS": 3000, "TS_ENGINE_TIMEOUT_SECONDS": 2,
                      "TS_DB_URL": f"sqlite:///{tmp / 'ts-slow.db'}", "TS_ADMIN_OVERRIDES_FILE": tmp / "engine-slow.json"}), "ts-slow")
    start([PY, "-m", "uvicorn", "app.main:app", "--port", str(TS_20S_PORT)], ROOT / "translation-service",
          _clean_env({**common_ts, "MOCK_ENGINE_LATENCY_MS": 20000, "TS_ENGINE_TIMEOUT_SECONDS": 60,
                      "TS_REQUEST_TIMEOUT_SECONDS": 15, "TS_DB_URL": f"sqlite:///{tmp / 'ts-20s.db'}",
                      "TS_ADMIN_OVERRIDES_FILE": tmp / "engine-20s.json"}), "ts-20s")
    start([PY, "-m", "uvicorn", "app.main:app", "--port", str(MI_PORT)], ROOT / "mock-ivanti",
          _clean_env({"MOCK_IVANTI_DB_URL": f"sqlite:///{tmp / 'mi.db'}", "MOCK_IVANTI_ADMIN_OVERRIDES_FILE": tmp / "conn.json",
                      "APP_ENV": "Dev", "IVANTI_MODE": "mock", "IVANTI_BASE_URL": MI_URL,
                      "WSC_BASE_URL": TS_URL, "WSC_API_KEY": API_KEY, "TS_ADMIN_API_KEY": ADMIN_KEY,
                      "SMTP_HOST": "127.0.0.1", "SMTP_PORT": SMTP_PORT, "MAILPIT_WEB_URL": "",
                      "EMAIL_LISTENER_STEP_DELAY_MS": 0, "PYTHONIOENCODING": "utf-8"}), "mi")
    try:
        for url in (f"{TS_URL}/health", f"{TS_SLOW_URL}/health", f"{TS_20S_URL}/health", f"{MI_URL}/health"):
            _wait_http(url)
        yield {"tmp": tmp, "mail": tmp / "mail", "ts": TS_URL, "ts_slow": TS_SLOW_URL, "ts_20s": TS_20S_URL, "mi": MI_URL}
    finally:
        for p in procs:
            p.kill()
        for p in procs:
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                pass
        for log in logs:
            log.close()
        if os.environ.get("KEEP_TEST_DATA") != "1":
            shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ helpers
class Console:
    """Thin client for the mock console APIs (keeps the demo-user cookie)."""

    def __init__(self, base: str):
        self.c = httpx.Client(base_url=base, timeout=WAIT)
        self._users = None
        self._admin = None

    @property
    def admin(self) -> httpx.Client:
        """Separate session logged in as 'Service Desk' (Analyst + Admin) for admin-only reads/writes."""
        if self._admin is None:
            self._admin = httpx.Client(base_url=str(self.c.base_url), timeout=WAIT)
            u = next(x for x in self.users() if x["name"] == "Service Desk")
            self._admin.post("/api/ui/session", json={"rec_id": u["rec_id"]})
        return self._admin

    def get(self, path, **kw):
        return self.c.get(path, **kw)

    def post(self, path, **kw):
        return self.c.post(path, **kw)

    def put(self, path, **kw):
        return self.c.put(path, **kw)

    def users(self) -> list[dict]:
        if self._users is None:
            self._users = self.get("/api/ui/meta").json()["users"]
        return self._users

    def login(self, name_prefix: str) -> dict:
        u = next(x for x in self.users() if x["name"].startswith(name_prefix))
        r = self.post("/api/ui/session", json={"rec_id": u["rec_id"]})
        assert r.status_code == 200, r.text
        return u

    # ---- data helpers
    def samples(self) -> dict:
        return self.get("/api/ui/mailbox/samples").json()

    def send_mail(self, frm: str, subject: str, body: str) -> str:
        d = self.samples()
        return self.post("/api/ui/mailbox/send", json={"from_address": frm, "to_address": d["service_desk_address"],
                                                        "subject": subject, "body": body}).json()["trace_id"]

    def wait_listener(self, trace_id: str) -> dict:
        t0 = time.time()
        while time.time() - t0 < WAIT:
            r = self.get(f"/api/ui/trace/{trace_id}").json()
            if r.get("result"):
                return r["result"]
            time.sleep(0.5)
        raise TimeoutError("listener did not finish")

    def ticket(self, rec_id: str, obj: str = "incident") -> dict:
        return self.get(f"/api/ui/tickets/{obj}/{rec_id}").json()

    def wait_translations(self, rec_id: str, predicate, obj: str = "incident") -> dict:
        t0 = time.time()
        while time.time() - t0 < WAIT:
            d = self.ticket(rec_id, obj)
            if predicate(d["translations"]):
                return d
            time.sleep(0.7)
        raise TimeoutError(f"translations on {rec_id[:8]} did not reach the expected state")

    def new_de_incident(self) -> str:
        """Flow A: the German laptop sample -> new incident with inbound Subject+Symptom done."""
        s = self.samples()["samples"][0]
        res = self.wait_listener(self.send_mail(s["from"], s["subject"], s["body"]))
        rid = res["incident_rec_id"]
        self.wait_translations(rid, lambda trs: sum(1 for t in trs if t["direction"] == "inbound"
                                                     and t["status"] == "done") >= 2)
        return rid

    def log_rows(self, rec_id: str) -> list[dict]:
        return self.admin.get("/api/admin/translation-log", params={"rec": rec_id[:12], "limit": 500}).json()["rows"]

    def set_down(self, down: bool) -> None:
        assert self.admin.put("/api/admin/demo", json={"simulate_service_down": down}).status_code == 200

    def settings(self) -> dict:
        return self.admin.get("/api/admin/settings").json()["settings"]

    def put_settings(self, **changes) -> dict:
        s = self.settings()
        keys = ("master_enabled", "auto_translate_inbound", "auto_retranslate_on_update", "service_desk_language", "enabled_objects_fields",
                "on_demand_enabled", "outbound_enabled", "async_threshold_chars", "allowed_languages",
                "preview_required", "allow_edit_translation", "include_original", "include_original_position",
                "add_disclaimer", "disclaimer_texts", "request_timeout_seconds", "cache_enabled",
                "target_lang_fallback_order")
        body = {k: s[k] for k in keys}
        body.update(changes)
        r = self.admin.put("/api/admin/settings", json=body)
        assert r.status_code == 200, r.text
        return s


@pytest.fixture()
def console(stack):
    c = Console(stack["mi"])
    c.login("Service Desk")
    c.set_down(False)
    yield c
    c.set_down(False)


@pytest.fixture()
def ts(stack):
    return httpx.Client(base_url=stack["ts"], timeout=WAIT, headers={"X-API-Key": API_KEY})


DE_LAPTOP_REPLY = ("Hello Hans,\n\nThank you for your message.\n"
                   "Please restart the laptop and let us know if the problem persists.\n\nKind regards\nService Desk")
