# Go-Live Checklist: configuration changes only

**Audience:** Client Ivanti admin and client infrastructure team
**Principle:** going live changes **configuration values only**. No code changes, no rebuild of logic.
Everything below is a value in `.env`, `environments.yaml` or `ivanti_mapping.yaml` (or the Ivanti WSC).

---

## A. Translation Service (`.env` on client infrastructure)

| # | Setting | Demo value | Go-live value | Where |
|---|---|---|---|---|
| A1 | `TRANSLATION_ENGINE` | `mock` | `azure` (EU) **or** `grok`, as agreed | `.env` |
| A2 | `AZURE_TRANSLATOR_KEY` | empty | Azure Translator resource key | `.env` / secret store |
| A3 | `AZURE_TRANSLATOR_REGION` | `westeurope` | Region of the Azure resource | `.env` |
| A4 | `AZURE_TRANSLATOR_ENDPOINT` | `https://api-eu.cognitive.microsofttranslator.com` | unchanged (EU) | `.env` |
| A5 | `GROK_API_KEY` / `GROK_BASE_URL` / `GROK_MODEL` | empty / xAI / `grok-3-mini` | only if engine = grok | `.env` / secret store |
| A6 | `TS_API_KEYS` | `dev-ts-key-change-me` | One strong key per environment (comma-separated) | `.env` / secret store |
| A7 | `TS_LANGUAGES` | 11 languages | unchanged unless the client adds/removes languages | `.env` |
| A8 | `TS_ADMIN_API_KEY` | `dev-ts-admin-key-change-me` | Strong admin-only key, or empty to disable the admin API | `.env` / secret store |

A1–A5 can also be set from the console page **Integrations → Translation engine**. Those values are saved in
`data/engine_settings.json` on the service and take precedence over `.env`. To go back to `.env`, use
**Reset to .env defaults** on that page. For production, prefer `.env` or a secret store and leave the admin API unused.

Verify: `GET /health` → `"engine": "azure"`, `"engine_configured": true`.

## B. Ivanti Web Service Connection (per environment, in the Ivanti tenant)

| # | Setting | Dev | UAT | Prod |
|---|---|---|---|---|
| B1 | WSC base URL | Dev service URL | UAT service URL | Prod service URL |
| B2 | WSC `X-API-Key` | Dev key (from A6) | UAT key | Prod key |
| B3 | WSC timeout | 15 s | 15 s | 10 s |

In the mock these are `WSC_BASE_URL_*`, `WSC_API_KEY_*` and `WSC_TIMEOUT_SECONDS_*`, or `WSC_BASE_URL` /
`WSC_API_KEY` / `WSC_TIMEOUT_SECONDS` for the active environment.

## C. Field / object mapping (`mock-ivanti/config/ivanti_mapping.yaml`)

| # | Item | Action |
|---|---|---|
| C1 | Object OData names (`incidents`, `servicereqs`, `journal__emails`, `journal__notes`, `employees`, `contacts`, `dt_translations`, `dt_translationsettings`) | Replace any that differ in the client's tenant |
| C2 | Field names (Subject, Symptom, EmailBody, ParentLink_RecID, PreferredLanguage, …) | Replace any that differ |
| C3 | New object/field names chosen in admin guide step 1 | Must match exactly |
| C4 | `api.path_prefix` → `IVANTI_API_PREFIX` | `""` or `/HEAT`, whichever answered in admin guide step 1 |

Every line in the file is marked **VERIFY IN TENANT**. Tick each one off.

## D. Ivanti connection (`.env`, for the active environment)

| # | Setting | Demo value | Go-live value |
|---|---|---|---|
| D1 | `APP_ENV` | `Dev` | `Dev` / `UAT` / `Prod` |
| D2 | `IVANTI_MODE` | `mock` | `real` |
| D3 | `IVANTI_BASE_URL` | `http://localhost:8090` | `https://<client-tenant>` (e.g. `https://client.ivanticloud.com`) |
| D4 | `IVANTI_API_KEY` | `mock-ivanti-key-change-me` | Ivanti REST API key (secret store) |
| D5 | `IVANTI_TENANT` | `client-dev.ivanticloud.com` | Client tenant host name |
| D6 | `IVANTI_API_PREFIX` | empty | `""` or `/HEAT` (same as C4) |

Admin-page changes in the mock (WSC, Ivanti connection, active environment) are saved in
`mock-ivanti/data/admin_connections.json` and take precedence over `.env`. Use **Reset to .env defaults** to drop them.

Verify:

```bash
cd mock-ivanti
IVANTI_MODE=real IVANTI_BASE_URL=https://<tenant> IVANTI_API_KEY=<key> python -m app.check_ivanti
# → "SUCCESS: read one Incident"  (or the exact error: 401 key, 404 object/prefix, connection, timeout)
```

## E. Translation settings record (in Ivanti, admin form)

| # | Field | Go-live value |
|---|---|---|
| E1 | MasterEnabled | true |
| E2 | AutoTranslateInbound | true |
| E2b | AutoRetranslateOnUpdate | true (confirm who may edit Summary/Description) |
| E3 | ServiceDeskLanguage | `en` (confirm with the client) |
| E4 | EnabledObjectsFields | `{"Incident":["Subject","Symptom"],"Journal.Email":["EmailBody"]}` |
| E5 | OnDemandEnabled / OutboundEnabled | false (Phase-next) |
| E6 | AsyncThresholdChars | 2000 |

---

## Nothing else changes

- No code edits in `translation-service/` or `mock-ivanti/`.
- No changes to the Docker images. The same image runs in Dev, UAT and Prod.
- Switching engine later (azure ↔ grok) = change `TRANSLATION_ENGINE` and its key, then restart.

## Final sign-off

- [ ] A1–A8 set, `/health` shows the right engine
- [ ] B1–B3 set per environment, WSC test call returns a translation
- [ ] C1–C4 verified against client tenant
- [ ] D1–D6 set, `python -m app.check_ivanti` → SUCCESS
- [ ] E1–E6 set
- [ ] German test email translated end to end; service-down test shows `failed` with the ticket untouched
- [ ] No ticket text in service logs (`docker logs translation-service`: metadata only)
