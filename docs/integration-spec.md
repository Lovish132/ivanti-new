# Integration Specification: Translation Service ↔ Ivanti Neurons for ITSM

**Audience:** Client Ivanti administrators, client infrastructure team
**Machine-readable contract:** [`openapi.json`](openapi.json) (OpenAPI 3.1, exported from the service).
Regenerate it with `cd translation-service && python -m scripts.export_openapi`.
Live docs: `http://<service>:8080/docs`.

---

## 1. Endpoints

| Method | Path | Purpose | Auth |
|---|---|---|---|
| `POST` | `/v1/detect` | Detect language | X-API-Key |
| `POST` | `/v1/translate` | Translate synchronously (≤ `TS_SYNC_MAX_CHARS`, default 5,000) | X-API-Key |
| `POST` | `/v1/translate/async` | Queue a long translation (≤ `TS_ASYNC_MAX_CHARS`, default 100,000) | X-API-Key |
| `GET` | `/v1/jobs/{job_id}` | Poll async job | X-API-Key |
| `GET` | `/v1/languages` | Enabled languages | X-API-Key |
| `GET` | `/health` | Liveness + active engine | none |

Pipeline for every translation: **detect → mask PII → (chunk) → translate → unmask → return**.

Enabled languages (configurable, `TS_LANGUAGES`): `en, de, fr, it, es, nl, pt, pl, sv, da, fi`.

## 2. Authentication

```
X-API-Key: <key>
```

- Keys are configured in `TS_API_KEYS` (comma-separated). Use **one key per environment** (Dev/UAT/Prod)
  so a key can be rotated without affecting the other environments.
- Missing key → `401 AUTH_MISSING_KEY`; wrong key → `401 AUTH_INVALID_KEY`.
- Logs show only a non-reversible 8-character fingerprint of the key (`key_id`).

## 3. Request / response samples

### 3.1 Detect

```http
POST /v1/detect
X-API-Key: dev-ts-key-change-me
Content-Type: application/json

{"text": "Mein Laptop startet nicht mehr.", "client_ref": "Incident:7F3A..."}
```
```json
{"request_id": "71dab826-...", "language": "de", "confidence": 1.0, "supported": true, "engine": "mock"}
```

### 3.2 Translate (sync)

```http
POST /v1/translate
X-API-Key: dev-ts-key-change-me
Content-Type: application/json

{
  "text": "Bitte rufen Sie mich unter +49 170 1234567 an.",
  "target_lang": "en",
  "source_lang": null,
  "mask_pii": true,
  "client_ref": "Incident.Symptom:7F3A..."
}
```
```json
{
  "request_id": "aee2bf8f-2bc5-4a47-8bd4-1e1351424abb",
  "source_lang": "de",
  "target_lang": "en",
  "detected": true,
  "confidence": 1.0,
  "translated_text": "Please call me at +49 170 1234567.",
  "skipped": false,
  "engine": "mock",
  "char_count": 46,
  "pii_masked": 1,
  "latency_ms": 647
}
```

| Field | Notes |
|---|---|
| `source_lang` | Omit or `null` to auto-detect. Ivanti sends the language detected once per message. |
| `client_ref` | Free text (max 128) for correlation, e.g. `Incident.Symptom:<RecId>`. Logged. |
| `skipped` | `true` when source = target. The text is returned unchanged and Ivanti stores `Status=skipped`. |
| `pii_masked` | Number of values replaced by `[[PII_n]]` before the engine saw the text. |

### 3.3 Translate (async, long text)

```http
POST /v1/translate/async        → 202 Accepted
{"text": "<2,179 chars>", "target_lang": "en", "source_lang": "de", "client_ref": "Incident.Symptom:2F92..."}
```
```json
{"job_id": "61ce0d63-a745-4719-a419-d14189fe48a2", "status": "queued", "poll_url": "/v1/jobs/61ce0d63-a745-4719-a419-d14189fe48a2"}
```
```http
GET /v1/jobs/61ce0d63-a745-4719-a419-d14189fe48a2
```
```json
{"job_id": "61ce0d63-...", "status": "done", "created_at": "...", "updated_at": "...",
 "result": { "...same shape as /v1/translate..." }, "error": null}
```

`status`: `queued` → `running` → `done` | `failed`. When `failed`, `error` has the structured error below.
Ivanti polls every `WORKFLOW_ASYNC_POLL_SECONDS` (default 1.5 s) up to `WORKFLOW_ASYNC_MAX_SECONDS`
(default 180 s), then fails safe with `ASYNC_TIMEOUT`. Results are purged after `TS_JOB_TTL_SECONDS` (1 h).

## 4. Long text and chunking

- Ivanti chooses async when the field is longer than `DT_TranslationSettings.AsyncThresholdChars` (default 2,000).
- The service splits text into chunks ≤ `TS_CHUNK_MAX_CHARS` (default 4,500) on paragraph, then sentence,
  then word boundaries, keeps the separators, and reassembles the result with the original layout.
- **Azure engine:** chunks are batched per request within Translator v3 limits (`AZURE_MAX_CHARS_PER_REQUEST`,
  `AZURE_MAX_ELEMENTS_PER_REQUEST`). PII placeholders are protected with Translator's dynamic dictionary markup.

## 5. Error model and codes

Every error uses one shape:

```json
{"error": {"code": "ENGINE_TIMEOUT", "message": "grok: no answer within 20s", "retryable": true, "request_id": "..."}}
```

| HTTP | Code | Retryable | Meaning | Ivanti action |
|---|---|---|---|---|
| 401 | `AUTH_MISSING_KEY` | no | Header missing | `failed`. Fix the WSC config. |
| 401 | `AUTH_INVALID_KEY` | no | Key unknown | `failed`. Fix the WSC key. |
| 422 | `VALIDATION_ERROR` | no | Bad body (input never echoed back) | `failed` |
| 400 | `UNSUPPORTED_LANGUAGE` | no | Language not in `TS_LANGUAGES` | `failed` |
| 413 | `TEXT_TOO_LONG` | no | Over the sync/async limit | Use async / `failed` |
| 422 | `DETECTION_FAILED` | no | Language could not be detected | `failed` |
| 503 | `ENGINE_NOT_CONFIGURED` | no | Engine key/region missing | `failed`. Fix the service config. |
| 502 | `ENGINE_AUTH_FAILED` | no | Engine rejected credentials | `failed` |
| 503 | `ENGINE_UNAVAILABLE` | yes | Engine unreachable, 429 or 5xx (after retries) | `failed` |
| 504 | `ENGINE_TIMEOUT` | yes | Engine exceeded `TS_ENGINE_TIMEOUT_SECONDS` | `failed` |
| 502 | `ENGINE_ERROR` | no | Unexpected engine answer | `failed` |
| 504 | `REQUEST_TIMEOUT` | yes | Overall `TS_REQUEST_TIMEOUT_SECONDS` exceeded | `failed` |
| 404 | `JOB_NOT_FOUND` | no | Job unknown or expired | `failed` |
| 500 | `INTERNAL_ERROR` | yes | Unexpected | `failed` |

Error codes produced on the **Ivanti side** (WSC/workflow) and stored in `DT_Translation.ErrorCode`:

| Code | Meaning |
|---|---|
| `WSC_UNREACHABLE` | Connection refused / DNS / TLS failure |
| `WSC_TIMEOUT` | No answer within the WSC timeout |
| `WSC_NOT_CONFIGURED` | WSC base URL empty |
| `ASYNC_TIMEOUT` | Async job not finished within the max poll time |
| `HTTP_<status>` | Non-JSON error from a proxy/gateway |

## 6. Timeouts (nothing hangs)

| Layer | Setting | Default |
|---|---|---|
| Ivanti WSC → service | WSC timeout (per environment) | Dev/UAT 15 s, Prod 10 s |
| Service → engine, per chunk | `TS_ENGINE_TIMEOUT_SECONDS` | 20 s |
| Service request total | `TS_REQUEST_TIMEOUT_SECONDS` | 30 s |
| Engine retries (network, 429, 5xx) | `TS_ENGINE_MAX_RETRIES` with exponential backoff | 2 |
| Async poll interval / max | `WORKFLOW_ASYNC_POLL_SECONDS` / `WORKFLOW_ASYNC_MAX_SECONDS` | 1.5 s / 180 s |

> Set the WSC timeout lower than Ivanti's own workflow step timeout, and the service's request timeout
> lower than or equal to the WSC timeout plus headroom for retries. Long text always goes through async.

## 7. Sample Web Service Connection configuration

One WSC per environment. All translation calls use it. Names are suggestions.

| Setting | Dev | UAT | Prod |
|---|---|---|---|
| Name | `WSC_Translation_Dev` | `WSC_Translation_UAT` | `WSC_Translation_Prod` |
| Base URL | `https://translation-dev.client.internal` | `https://translation-uat.client.internal` | `https://translation.client.internal` |
| Method / content type | POST, `application/json` | same | same |
| Header | `X-API-Key: {{Dev key}}` | `X-API-Key: {{UAT key}}` | `X-API-Key: {{Prod key}}` |
| Timeout | 15 s | 15 s | 10 s |
| Endpoints used | `/v1/detect`, `/v1/translate`, `/v1/translate/async`, `/v1/jobs/{id}`, `/health` | same | same |

Request body template for `/v1/translate` (Ivanti expression syntax is indicative):

```json
{
  "text": "$(Symptom)",
  "target_lang": "$(DT_TranslationSettings.ServiceDeskLanguage)",
  "source_lang": "$(DetectedLanguage)",
  "client_ref": "Incident.Symptom:$(RecId)"
}
```

Response mapping: `translated_text` → `DT_Translation.TranslatedText`, `source_lang` → `SourceLang`,
`engine` → `Engine`; on error `error.code` → `ErrorCode`, `error.message` → `ErrorMessage`.

The mock shows these values on **Integrations → Web Service Connection** (with "Test translation service").
Source of truth in the mock: `mock-ivanti/config/environments.yaml`.

## 8. Ivanti REST endpoints used (OData)

Base: `{IVANTI_BASE_URL}{IVANTI_API_PREFIX}/api/odata/businessobject/` (**VERIFY IN TENANT**: some tenants need the `/HEAT` prefix)
Header: `Authorization: rest_api_key={IVANTI_API_KEY}`

| Operation | Method & path | Used by |
|---|---|---|
| Read one incident (connectivity check) | `GET incidents?$top=1` then `GET incidents('{RecId}')` | `python -m app.check_ivanti`, admin test |
| Find incident by number | `GET incidents?$filter=IncidentNumber eq 12345&$top=1` | Email Listener (reply threading) |
| Create incident | `POST incidents` | Email Listener |
| Match sender | `GET employees?$filter=PrimaryEmail eq 'x@y'&$top=1`, then `contacts` | Email Listener |
| Create email journal | `POST journal__emails` | Email Listener |
| Read journals of a ticket | `GET journal__emails?$filter=ParentLink_RecID eq '{RecId}'` (and `journal__notes`) | Console, Flow B |
| Read settings | `GET dt_translationsettings?$top=1` | Every flow |
| Update settings | `PATCH dt_translationsettings('{RecId}')` | Admin page |
| Create translation | `POST dt_translations` | Every flow (Status=pending) |
| Update translation | `PATCH dt_translations('{RecId}')` | Every flow (done/failed/skipped) |
| List translations of a ticket | `GET dt_translations?$filter=ParentRecId eq '...' or ParentRecId eq '...'&$orderby=CreatedOn desc` | Console |

Supported query options: `$filter` (`eq ne gt ge lt le`, `and/or/not`, `contains/startswith/endswith`), `$select`,
`$orderby`, `$top`, `$skip`. List responses: `{"@odata.context": ..., "@odata.count": n, "value": [...]}`.
Errors: `{"code": "...", "description": "...", "message": ["..."]}`.

**Client behaviour** (`RealIvantiClient`): timeout `IVANTI_TIMEOUT_SECONDS` (15 s), retries `IVANTI_MAX_RETRIES` (3)
with exponential backoff on network errors, 429 (honours `Retry-After`) and 5xx. No retry on 4xx. Error messages
name the fix, e.g. *"Ivanti rejected the API key (HTTP 401)… Check IVANTI_API_KEY…"* or *"Not found (HTTP 404)…
Check the object name 'incidents' in ivanti_mapping.yaml and IVANTI_API_PREFIX"*.

The mock serves the **same paths, header and JSON shapes** at `http://localhost:8090` (and with the `/HEAT`
prefix), so the real client is tested today.
