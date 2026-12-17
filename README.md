# Dynamic Translation for Ivanti ITSM: Mock Project

Translates requester emails into the service desk language, stores each translation **beside** the
original, and keeps working when the translation service is down.

There is no Ivanti access yet, so the project ships two apps:

| App | What it is | Port |
|---|---|---|
| `translation-service/` | **The deliverable.** FastAPI service that runs on client infrastructure. Engines: Grok, Azure Translator (EU), Mock. | 8080 |
| `mock-ivanti/` | A faithful mock of an Ivanti Neurons for ITSM tenant: business objects, **the same OData REST API**, Email Listener, workflows, Web Service Connection, plus an agent-console UI ("ITSM Demo Console (Mock)"). It shows the client's admin exactly what to build. | 8090 |

Going live changes **configuration only**. See [docs/go-live-checklist.md](docs/go-live-checklist.md).

## Run it (one command)

```bash
docker compose up --build
```

| Open | URL |
|---|---|
| Agent console | http://localhost:8090 |
| Requester mailbox (simulator) | http://localhost:8090/ui/mailbox.html |
| Translation Service API docs | http://localhost:8080/docs |
| Mock Ivanti API docs | http://localhost:8090/docs |

It runs fully offline (`TRANSLATION_ENGINE=mock`). To change settings, `cp .env.example .env`, edit, and run `docker compose up` again.
Reset the demo data with `docker compose down -v`.

<details><summary>Run without Docker (Python 3.11+)</summary>

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r translation-service/requirements.txt
(cd translation-service && uvicorn app.main:app --port 8080) &
(cd mock-ivanti && uvicorn app.main:app --port 8090)
```
</details>

## 5-minute demo script

Open the **console** and the **mailbox** side by side.

**1. Send a German email (1 min)**
In the mailbox, click **DE · Laptop startet nicht** (from Hans Müller, PreferredLanguage DE) → **Send**.
The right-hand panel shows the Email Listener live: *email received → sender matched to Employee → new Incident #10004
created → Journal.Email linked → translation workflow triggered (background)*, then *language detected 'de' →
Translation records pending → done*.

**2. Incident created (1 min)**
In the console, Incident **10004** appears at the top of the list (it flashes), with Language **DE→EN** and a green
status icon. Open it: customer, preferred language DE, the original German Subject/Description, and the Activity
History with the email.

**3. Translation appears (1 min)**
Open the **Translations** tab: original (DE) and translation (EN) side by side, with Direction = inbound,
Engine, Status and timestamp. Point out:
- the phone number was masked before the engine saw it and restored afterwards (PII masking)
- the original is never modified. Translations are separate `DT_Translation` records.
- *Optional:* send **DE · Long email (async path)** and watch "Translating…" while the async job runs. Send
  **FR · Follow-up on Incident #10002** to show threading: only the new email is translated.

**4. Switch the service off: fail-safe (1 min)**
Turn on **Simulate translation service down** (header). Send **ES · Impresora**. The Incident is still created and
assigned normally, and its Translations tab shows **"Translation unavailable"** (`WSC_UNREACHABLE`) while the Spanish
original stays visible. The listener log shows *FAIL-SAFE … ticket untouched*. Turn the switch off again.

**5. Admin settings (1 min)**
- **Configure → Integrations → Translation engine:** choose Mock / Azure Translator (EU) / Grok, paste that engine's API key,
  **Save & use this engine**. The service switches at once and keeps the setting after restarts. Keys are write-only.
- **Configure → Translation Settings:** master switch, auto-translate, service desk language, enabled objects and fields, and the
  Phase-next flags for on-demand and outbound.
- **Configure → Integrations → Web Service Connection:** Dev/UAT/Prod, masked key, timeout → **Test translation service**.
- **Configure → Integrations → Ivanti connection:** switch Dev to **real** with base URL `http://localhost:8090` → **Test Ivanti
  connection**. The real OData client now drives the console against the mock. Going live = change the URL and key.
- The toolbar buttons **Translate** / **Reply with translation** are visible but marked "coming next" (Phase-next, API returns 501).

**6. Service Request and edited ticket (2 min)**
- In the mailbox send **DE · Neuer Laptop (Service Request)**. It goes to `requests@demo-company.example`, so it creates a
  **Service Request** (any other address creates an Incident) and is translated automatically.
  This is a demo shortcut: real Ivanti may need extra setup to create Service Requests from email (verify in tenant).
- Open it, click **Edit**, change the Description, click **Save**. Only the Description is translated again; the earlier
  translation is kept as *Superseded*.
- Turn off **Configure → Translation Settings → Re-translate after an edit** and edit again: the translation is shown as
  **Outdated** until the agent clicks **Translate updated text**.

**7. Ticket logged by an agent (1 min)**
- A customer phones the service desk. In **Incidents** click **+ New Incident** (or **+ New Service Request** in Service
  Requests). Pick the customer and type the Summary and Description in any language, for example German. Service,
  Priority/Urgency and Team are pre-filled from `new_incident_defaults` / `new_service_request_defaults` in `app.yaml`.
  Click **Save**: the new ticket opens at once with `Source = Phone` and no Journal.Email (no email was received).
- The same on-create workflow translates it in the background: **DE→EN** a moment later. English text shows
  **Not needed** (skipped). With **Simulate translation service down** ON the ticket is still saved; its translation is **Failed**.
- **Edit** works as in step 6: only the changed field is translated again.
- Only the **Service Desk Analyst** role sees the button (permission `create_ticket`; the server also returns 403).

## Project layout

```
docker-compose.yml   .env.example   README.md
docs/                solution-design · integration-spec · ivanti-admin-config-guide · go-live-checklist · openapi.json
translation-service/
  config/service.yaml           all settings (env-interpolated) · mock_glossary.yaml (offline engine)
  app/api/routes.py             /v1/detect /v1/translate /v1/translate/async /v1/jobs/{id} /health
  app/pipeline/                 pipeline (detect→mask→chunk→translate→unmask) · pii · chunker
  app/engines/                  base (adapter interface) · grok · azure · mock · factory
  app/jobs/store.py             async jobs (SQLite, TTL purge)
  scripts/export_openapi.py
mock-ivanti/
  config/ivanti_mapping.yaml    object/field names: all VERIFY IN TENANT
  config/environments.yaml      Dev/UAT/Prod: WSC + Ivanti connection
  config/app.yaml · seed.yaml   app settings · seed data (employees, tickets, sample emails)
  app/odata/                    mock OData REST API (same paths/auth/JSON as Ivanti) + query engine
  app/ivanti_client/            IvantiClient interface · MockIvantiClient · RealIvantiClient · factory
  app/wsc/connection.py         Web Service Connection: the only path to the translation service
  app/email_listener/           Email Listener simulation
  app/workflow/                 on-create trigger engine (background, loop guard) · trigger registrations
  app/flows/                    flow registry: inbound (A, implemented) · on_demand (B) · outbound (C) Phase-next
  app/api/                      console, admin and quick-action APIs
  app/check_ivanti.py           python -m app.check_ivanti
  ui/static/                    console.html · mailbox.html (plain HTML/CSS/JS, no build step)
```

## Key switches

| Want to… | Set |
|---|---|
| Set the engine and its key from the UI | Console → **Integrations → Translation engine** (needs the same `TS_ADMIN_API_KEY` on both services) |
| Use Azure Translator (EU) | `TRANSLATION_ENGINE=azure`, `AZURE_TRANSLATOR_KEY`, `AZURE_TRANSLATOR_REGION` |
| Use Grok | `TRANSLATION_ENGINE=grok`, `GROK_API_KEY` (`GROK_BASE_URL`, `GROK_MODEL`) |
| Change the Grok prompts | `translation-service/config/service.yaml` → `grok.prompts` (restart the service) |
| Talk to a real Ivanti tenant | `IVANTI_MODE=real`, `IVANTI_BASE_URL`, `IVANTI_API_KEY` (`IVANTI_TENANT`, `IVANTI_API_PREFIX`) |
| Choose which ticket sources are auto-translated | `WORKFLOW_TRANSLATE_SOURCES` (default `Email,Phone`; `workflow.translate_sources` in `mock-ivanti/config/app.yaml`) |
| Check Ivanti connectivity | `docker compose exec mock-ivanti python -m app.check_ivanti` |
| Regenerate `docs/openapi.json` | `cd translation-service && python -m scripts.export_openapi` |

## Notes

- No automated tests in this phase. All flows were verified end to end by hand (see the demo script).
- Settings saved on the admin pages survive restarts and override `.env`: engine settings in
  `translation-service/data/engine_settings.json`, connections in `mock-ivanti/data/admin_connections.json`.
  Each page has **Reset to .env defaults**. `docker compose down -v` also clears them.
- Logs contain metadata only (ids, languages, char count, latency, engine, status). Ticket text is never logged.
- The UI copies the layout of an ITSM agent console only. It uses no vendor logos or branding.
