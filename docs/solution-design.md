# Dynamic Translation for Ivanti Neurons for ITSM: Solution Design

**Audience:** Client Ivanti administrators and integration owners
**Delivered by:** Kansoft
**Status:** Phase 1 (Flow A, inbound email) implemented. Flows B and C are designed and stubbed (Phase-next).

> Every Ivanti object name, field name and the API path prefix in this document is marked
> **VERIFY IN TENANT**. They come from `mock-ivanti/config/ivanti_mapping.yaml`. If the client's
> tenant uses different names, change them in that file only. No code changes are needed.

---

## 1. Overview

Requesters email the service desk in their own language (DE, FR, ES, NL, PL, ...). Agents work in the
service desk language (default **EN**). The solution translates incoming tickets automatically,
stores each translation **next to** the original (never over it), and keeps working when the
translation service is down.

```mermaid
flowchart LR
    R[Requester<br/>email client] -->|email| EL[Ivanti<br/>Email Listener]
    EL --> INC[Incident +<br/>Journal.Email]
    INC -->|on-create trigger| WF[Ivanti workflow<br/>Translate inbound]
    WF -->|Web Service Connection<br/>X-API-Key, timeout| TS[Translation Service<br/>on client infra]
    TS -->|engine adapter| ENG[(Grok / Azure Translator EU / Mock)]
    WF -->|create/update| TR[DT_Translation<br/>records]
    TR --> UI[Agent form:<br/>Translations tab]
```

| Component | Where it runs | Built by |
|---|---|---|
| Translation Service (`translation-service/`) | Client infrastructure (Docker) | Kansoft (delivered) |
| Business objects, settings, workflows, quick actions, form layouts | The client's Ivanti tenant | The client admin, following `ivanti-admin-config-guide.md` |
| Mock tenant (`mock-ivanti/`) | Demo only | Kansoft. Shows exactly what to build in Ivanti |

---

## 2. Data model

### 2.1 Existing objects (used, not changed, except one new field)

| Object (OData name) | Field | Type | Notes |
|---|---|---|---|
| **Incident** (`incidents`) | RecId | Text(32) | Primary key |
| | IncidentNumber | Number | Auto-number |
| | Subject | Text(500) | **Translated** (default) |
| | Symptom | Text (long) | **Translated** (default), the description |
| | Status, Priority, Category, Service, OwnerTeam, Owner | Text | |
| | Source | Text | `Email` for listener-created tickets (trigger condition) |
| | ProfileLink_RecID / ProfileLink_Category | Link | Customer → Employee or Contact |
| | ProfileFullName, Email | Text | |
| | CreatedDateTime, LastModDateTime | DateTime | |
| **ServiceReq** (`servicereqs`) | RecId, ServiceReqNumber, Subject, Symptom, Status, Urgency, Source, ProfileLink_* | | Same pattern as Incident (translation can be enabled in settings) |
| **Journal.Email** (`journal__emails`) | RecId, Subject, EmailBody, FromAddress, ToAddress, Direction (Incoming/Outgoing) | | EmailBody translated for **follow-up** emails |
| | ParentLink_RecID / ParentLink_Category | Link | Parent Incident/ServiceReq |
| **Journal.Notes** (`journal__notes`) | RecId, Subject, NotesBody, ParentLink_* | | Optional (off by default) |
| **Employee** (`employees`) | RecId, DisplayName, PrimaryEmail, ... | | |
| | **PreferredLanguage** | Text(10), ISO 639-1 | **NEW field**: drives outbound (Flow C) |
| **Contact** (`contacts`) | RecId, DisplayName, PrimaryEmail, OrganizationName | | |
| | **PreferredLanguage** | Text(10), ISO 639-1 | **NEW field** |

All names: **VERIFY IN TENANT**.

### 2.2 NEW business object: `DT_Translation` (OData `dt_translations`)

One record per translated field. **The original record is never modified.**

| Field | Type | Required | Values / notes |
|---|---|---|---|
| RecId | Text(32) | yes | Primary key |
| ParentObject | Text(50) | yes | `Incident`, `ServiceReq`, `Journal.Email`, `Journal.Notes` |
| ParentRecId | Text(32) | yes | RecId of the record that holds the original text (index this) |
| SourceField | Text(100) | yes | Field name of the original, e.g. `Symptom`, `EmailBody` |
| SourceLang | Text(10) | no | ISO 639-1, set after detection |
| TargetLang | Text(10) | yes | ISO 639-1 |
| TranslatedText | Text (long) | no | Empty until `done` |
| Direction | Validated list | yes | `inbound` \| `outbound` \| `on_demand` |
| Status | Validated list | yes | `pending` \| `done` \| `failed` \| `skipped` |
| Engine | Text(30) | no | `grok`, `azure`, `mock` (returned by the service) |
| ErrorCode | Text(50) | no | Set when `failed` (see integration-spec §5) |
| ErrorMessage | Text(500) | no | Never contains ticket text |
| JobId | Text(64) | no | Async job id for long text |
| CharCount | Number | no | Length of the original |
| CreatedOn | DateTime | yes | |
| LastModDateTime | DateTime | yes | |

**Relationship:** polymorphic on `ParentObject` + `ParentRecId`. On the form, the Incident's
Translations tab lists records where `ParentRecId` is the Incident **or** one of its journal
entries. In Ivanti this is two relationships (Incident ↔ DT_Translation and Journal ↔ DT_Translation),
or a single relationship plus a saved search. See the admin guide, step 6.

**Status lifecycle**

```mermaid
stateDiagram-v2
    [*] --> pending: workflow creates record
    pending --> done: service returned translation
    pending --> skipped: source language = target language
    pending --> failed: service error / timeout / unreachable
    failed --> [*]
    done --> [*]
    skipped --> [*]
```

### 2.3 NEW business object: `DT_TranslationSettings` (singleton, OData `dt_translationsettings`)

| Field | Type | Default | Meaning |
|---|---|---|---|
| RecId | Text(32) | | |
| MasterEnabled | Boolean | true | OFF stops every flow |
| AutoTranslateInbound | Boolean | true | Flow A on/off |
| AutoRetranslateOnUpdate | Boolean | true | Summary/Description edited: translate the changed field again (needs AutoTranslateInbound) |
| ServiceDeskLanguage | Text(10) | `en` | Target for inbound and on-demand |
| EnabledObjectsFields | Text (long, JSON) | `{"Incident":["Subject","Symptom"],"Journal.Email":["EmailBody"]}` | Which objects and fields are translated |
| OnDemandEnabled | Boolean | false | Flow B (Phase-next) |
| OutboundEnabled | Boolean | false | Flow C (Phase-next) |
| AsyncThresholdChars | Number | 2000 | Texts longer than this use the async API |
| LastModDateTime | DateTime | | |

The workflow reads this record **on every run**, so changes apply immediately.

---

## 3. Triggers (Ivanti workflows)

| # | Object | Event | Condition | Action |
|---|---|---|---|---|
| T1 | Incident | On create | `Source = 'Email'` | Flow A on Incident fields |
| T2 | ServiceReq | On create | `Source = 'Email'` | Flow A (only if enabled in settings) |
| T3 | Journal.Email | On create | `Direction = 'Incoming'` | Flow A on Journal.Email fields |

**Rules for every trigger**

- **Run in the background** (asynchronous workflow). The agent and the Email Listener never wait.
- **Loop guard:** `DT_Translation` and `DT_TranslationSettings` have **no** translation triggers.
  Outgoing emails (Direction = Outgoing) never trigger inbound translation.
- **No double translation:** when an email *creates* a ticket, its body equals the Incident's
  Symptom. T3 detects this and skips the Journal.Email copy. Follow-up emails *are* translated.

---

## 4. Flows

All flows share one interface (flow registry, `mock-ivanti/app/flows/base.py`):

1. Load TranslationSettings and check that the flow is enabled
2. Collect the fields to translate (flow-specific)
3. **Resolve target language** (flow-specific)
4. Create `DT_Translation` records with `Status = pending`. The form shows "Translating…"
5. **Call the service** via the Web Service Connection: `POST /v1/detect`, then `POST /v1/translate`
   (or `/v1/translate/async` + `GET /v1/jobs/{id}` when the text is longer than AsyncThresholdChars)
6. **Store** the result: `done` (or `skipped` when already in the target language)
7. **Fail-safe** on any error: `Status = failed`, ErrorCode/ErrorMessage set, logged. The ticket is untouched.

### 4.1 Flow A: Inbound email (IMPLEMENTED)

Target language = `TranslationSettings.ServiceDeskLanguage`.

```mermaid
sequenceDiagram
    autonumber
    actor Req as Requester
    participant EL as Email Listener
    participant ISM as Ivanti (Incident / Journal)
    participant WF as Workflow (background)
    participant WSC as Web Service Connection
    participant TS as Translation Service
    participant TR as DT_Translation

    Req->>EL: Email (DE) to servicedesk@
    EL->>ISM: Match sender (Employee, else Contact)
    alt Subject contains "Incident #12345"
        EL->>ISM: Find existing Incident 12345
    else new
        EL->>ISM: Create Incident (Subject, Symptom, Source=Email)
    end
    EL->>ISM: Create Journal.Email (Incoming, ParentLink → Incident)
    ISM-->>WF: On-create trigger (async)
    Note over EL,ISM: Agent sees the ticket immediately
    WF->>ISM: Read DT_TranslationSettings
    WF->>TR: Create records (Status=pending)
    WF->>WSC: POST /v1/detect
    WSC->>TS: X-API-Key, timeout
    TS-->>WF: {"language":"de"}
    loop each enabled field
        WF->>WSC: POST /v1/translate {text, source_lang:de, target_lang:en}
        TS-->>WF: translated_text, engine
        WF->>TR: Update (Status=done, TranslatedText, Engine)
    end
```

**Fail-safe path**

```mermaid
sequenceDiagram
    autonumber
    participant WF as Workflow
    participant WSC as Web Service Connection
    participant TR as DT_Translation
    participant ISM as Incident
    WF->>TR: Create (Status=pending)
    WF-xWSC: POST /v1/translate (timeout / connection refused / 5xx)
    WSC-->>WF: error (no hang: bounded by WSC timeout)
    WF->>TR: Update Status=failed, ErrorCode=WSC_UNREACHABLE
    Note over ISM: Incident unchanged. Original text stays visible.<br/>Form shows "Translation unavailable".
```

### 4.2 Flow B: On-demand "Translate" quick action (PHASE-NEXT)

Agent clicks **Translate** on an Incident. The record's enabled fields and its journal entries are
translated into `ServiceDeskLanguage` (or a language the agent picks). Direction = `on_demand`.

```mermaid
sequenceDiagram
    autonumber
    actor Ag as Agent
    participant QA as Quick action "Translate"
    participant WF as Workflow
    participant TS as Translation Service (via WSC)
    participant TR as DT_Translation
    Ag->>QA: Click on Incident form
    QA->>WF: Run (async) if OnDemandEnabled
    WF->>TR: Create pending records (Incident + journals)
    WF->>TS: detect + translate per field
    TS-->>WF: results
    WF->>TR: Update done / failed
```

**Status:** route `POST /api/actions/translate/{object}/{RecId}`, button, settings flag and flow class
exist. The handler returns **501 Phase-next**.

### 4.3 Flow C: Outbound "Reply with translation" (PHASE-NEXT)

Agent writes a reply in EN. It is translated into the requester's language and sent as an
outgoing Journal.Email. The agent's original text is kept as well.

**Target language** = requester `PreferredLanguage` (Employee/Contact); if empty → detected ticket language.

```mermaid
sequenceDiagram
    autonumber
    actor Ag as Agent
    participant QA as Quick action "Reply with translation"
    participant ISM as Ivanti
    participant TS as Translation Service (via WSC)
    participant TR as DT_Translation
    Ag->>QA: Write reply (EN)
    QA->>ISM: Read Customer.PreferredLanguage
    alt PreferredLanguage empty
        QA->>TS: POST /v1/detect (ticket Subject+Symptom)
    end
    QA->>TS: POST /v1/translate {target_lang: requester language}
    TS-->>QA: translated reply
    QA->>TR: Create record (Direction=outbound, done)
    QA->>ISM: Send Journal.Email (Direction=Outgoing). No inbound trigger fires.
    Note over QA: On failure: do not send. Show the error and let the agent<br/>send the EN reply manually.
```

**Status:** route `POST /api/actions/reply-with-translation/{object}/{RecId}`, button, settings flag
and flow class exist. The handler returns **501 Phase-next**.

---

## 5. Fail-safe behaviour

| Situation | Behaviour |
|---|---|
| Service unreachable / DNS / TLS | WSC error after connect timeout → `failed`, `WSC_UNREACHABLE` |
| Service slow | WSC timeout (per environment, default 15 s Dev/UAT, 10 s Prod) → `failed`, `WSC_TIMEOUT` |
| Engine down or throttled | Service retries (configurable), then `503 ENGINE_UNAVAILABLE` → `failed` |
| Engine credentials wrong | `502 ENGINE_AUTH_FAILED` → `failed` (not retryable) |
| Unsupported language | `400 UNSUPPORTED_LANGUAGE` → `failed` |
| Long text job exceeds max wait | `failed`, `ASYNC_TIMEOUT` |
| Translation settings OFF | Flow not run, nothing created |

In every case: **the ticket is saved and assigned normally, the original text stays visible, nothing
hangs, and the failure is logged and visible on the record.** Agents can always work in the original language.

---

## 6. Security

| Topic | Design |
|---|---|
| Authentication (Ivanti → service) | `X-API-Key` header. A separate key per environment, stored in the Ivanti WSC. Keys are listed in `TS_API_KEYS` and compared in constant time. |
| Authentication (client → Ivanti REST) | `Authorization: rest_api_key=<key>` (Ivanti REST API key). Grant the key's role only the objects listed in §2. |
| Transport | HTTPS between Ivanti and the service (terminate TLS at the client's ingress/reverse proxy). |
| Data residency | Azure Translator via the **EU endpoint** `api-eu.cognitive.microsofttranslator.com`. Grok is configurable (`GROK_BASE_URL`). |
| PII minimisation | Before any engine call, the service replaces emails, phone numbers, IBAN and account numbers with `[[PII_n]]`, and restores them afterwards. The engine never sees them. Patterns are configurable. |
| Logging | **Metadata only:** request id, client_ref, languages, char count, latency, engine, status, error code. Text is never logged (enforced by a key whitelist in `logging_setup.py`). Validation errors never echo the input. |
| Data retention | Sync requests: nothing stored. Async jobs: the result is kept in the service's SQLite for `TS_JOB_TTL_SECONDS` (default 1 h), then purged. The input is held in memory only. |
| Least privilege | The service has no access to Ivanti. Ivanti calls the service, never the other way round. |
| Secrets | Only in `.env` / secret store / Ivanti WSC. Never in code or YAML defaults for UAT/Prod. |
| Container | Runs as a non-root user. Health check on `/health`. |
