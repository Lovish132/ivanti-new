"""Regression: translation service API (:8080 contract)."""
import time

import httpx

from .conftest import API_KEY, WAIT

DE = "Bitte rufen Sie mich unter +49 170 1234567 an."


def test_health(ts):
    r = ts.get("/health").json()
    assert r["status"] == "ok" and r["engine"] == "mock"


def test_auth_required(stack):
    r = httpx.post(f"{stack['ts']}/v1/translate", json={"text": "Hallo", "target_lang": "en"}, timeout=WAIT)
    assert r.status_code == 401 and r.json()["error"]["code"] == "AUTH_MISSING_KEY"


def test_translate_detects_and_masks_pii(ts):
    r = ts.post("/v1/translate", json={"text": DE, "target_lang": "en"}).json()
    assert r["source_lang"] == "de" and r["detected"] is True
    assert r["translated_text"] == "Please call me at +49 170 1234567."   # phone restored after masking
    assert r["pii_masked"] == 1
    assert {"engine", "char_count", "latency_ms", "request_id"} <= set(r)


def test_back_translate(ts):
    r = ts.post("/v1/translate", json={"text": "Kind regards", "target_lang": "de", "source_lang": "en",
                                       "back_translate": True, "direction": "outbound"}).json()
    assert r["translated_text"] == "Mit freundlichen Grüßen"
    assert r["back_translated_text"] == "Kind regards"
    assert r["direction"] == "outbound"


def test_async_job(ts):
    job = ts.post("/v1/translate/async", json={"text": DE, "target_lang": "en"})
    assert job.status_code == 202
    jid = job.json()["job_id"]
    t0 = time.time()
    while time.time() - t0 < WAIT:
        st = ts.get(f"/v1/jobs/{jid}").json()
        if st["status"] in ("done", "failed"):
            break
        time.sleep(0.3)
    assert st["status"] == "done"
    assert st["result"]["translated_text"] == "Please call me at +49 170 1234567."


def test_engine_timeout_returns_504(stack):
    """The slow instance: 3 s engine latency, 2 s engine timeout -> 504 ENGINE_TIMEOUT."""
    r = httpx.post(f"{stack['ts_slow']}/v1/translate", headers={"X-API-Key": API_KEY},
                   json={"text": DE, "target_lang": "en", "source_lang": "de"}, timeout=WAIT)
    assert r.status_code == 504
    assert r.json()["error"]["code"] == "ENGINE_TIMEOUT"
