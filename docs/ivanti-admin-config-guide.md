# Ivanti Admin Configuration Guide: Dynamic Translation

**Audience:** Client Ivanti administrator building the solution in the **Dev** tenant
**Time needed:** about 1–2 days in Dev, then promotion
**Before you start:**
- The Translation Service is running and reachable from the tenant over HTTPS (ask client infra for the URL).
- You have one service API key per environment.
- You have an Ivanti REST API key for testing (`Authorization: rest_api_key=...`).
- The mock (`docker compose up`, then http://localhost:8090) is open beside you. Every step names the
  mock screen that shows the expected result.

> Names in this guide are the defaults from `ivanti_mapping.yaml`. **VERIFY IN TENANT.** If you choose
> different names, write them into `ivanti_mapping.yaml` (see `go-live-checklist.md`).

Follow the steps in order. Each step ends with a check.

---

## Step 1: Data model (Configuration Console → Business Objects)

### 1a. Create business object `DT_Translation`

| Field | Type | Size | Required | Notes |
|---|---|---|---|---|
| ParentObject | Text | 50 | yes | Validated list: Incident, ServiceReq, Journal.Email, Journal.Notes |
| ParentRecId | Text | 32 | yes | **Add an index** |
| SourceField | Text | 100 | yes | |
| SourceLang | Text | 10 | | |
| TargetLang | Text | 10 | yes | |
| TranslatedText | Text (unlimited) | – | | |
| Direction | Text + validation list | 20 | yes | inbound, outbound, on_demand |
| Status | Text + validation list | 20 | yes | pending, done, failed, skipped |
| Engine | Text | 30 | | |
| ErrorCode | Text | 50 | | |
| ErrorMessage | Text | 500 | | |
| JobId | Text | 64 | | |
| CharCount | Number | – | | |
| CreatedOn | DateTime | – | yes | default: current date/time |

Relationships: **Incident 1 → N DT_Translation** (Incident.RecId = ParentRecId), and the same for ServiceReq,
Journal.Email and Journal.Notes. Original records are **never** written by the translation workflow.

### 1b. Create business object `DT_TranslationSettings` (one record only)

| Field | Type | Default |
|---|---|---|
| MasterEnabled | Boolean | true |
| AutoTranslateInbound | Boolean | true |
| AutoRetranslateOnUpdate | Boolean | true |
| ServiceDeskLanguage | Text(10) | en |
| EnabledObjectsFields | Text (unlimited) | `{"Incident":["Subject","Symptom"],"Journal.Email":["EmailBody"]}` |
| OnDemandEnabled | Boolean | false |
| OutboundEnabled | Boolean | false |
| AsyncThresholdChars | Number | 2000 |

Create **one** record with the defaults. Restrict edit rights to the admin role.

### 1c. Add `PreferredLanguage` to Employee and Contact

Text(10), validation list of ISO codes: en, de, fr, it, es, nl, pt, pl, sv, da, fi. Add it to the
Employee and Contact forms. Optionally fill it via your HR/identity import.

### 1d. REST access

Give the REST API key role read/write on `DT_Translation` and `DT_TranslationSettings`, and read on
Incident, ServiceReq, Journal.Email, Journal.Notes, Employee and Contact.
Only if the demo console is pointed at the tenant (real mode) and agents use its **New Incident** / **New Service
Request** form: the key also needs create on Incident and ServiceReq. In the tenant itself, agents use the standard
New Incident / New Service Request forms with their own role rights.

**Check:** `GET {tenant}/api/odata/businessobject/dt_translations?$top=1` returns `200` with `"value": []`.
If you get 404, try the `/HEAT` prefix and note which one works.

**Mock screen:** *Integrations → Field mapping* (every object/field with its OData path) and
*Configure → Translation Settings* (the settings record as a form).

---

## Step 2: Email Listener check

No change is needed. Only confirm the current behaviour matches what the workflow expects:

1. Inbound mailbox creates an **Incident** with `Source = Email`, Subject = email subject, Symptom = email body.
2. The sender is matched to **Employee**, else **Contact** (Customer = ProfileLink).
3. Replies with `Incident #12345` in the subject are appended to that incident.
4. Every email is stored as **Journal.Email** with `Direction = Incoming` (note the exact field/value used in your tenant).

Tickets an agent logs by hand (the customer phoned or came by) are not created by the listener. They have
`Source = Phone` and no Journal.Email. The Step 5 workflows translate them too.

**Check:** send a test email in German and confirm 1–4 in the tenant.

**Mock screen:** open *Requester mailbox* (top-right link) → pick *DE · Laptop startet nicht* → **Send**. The right-hand
panel shows each listener step live. Then send *FR · Follow-up on Incident #10002* to see threading.

---

## Step 3: Web Service Connection in Dev + test call

Create a Web Service Connection:

| Setting | Value |
|---|---|
| Name | `WSC_Translation_Dev` |
| Base URL | Dev URL of the Translation Service |
| Header | `X-API-Key` = Dev key (store as a secret / encrypted value) |
| Content-Type | `application/json` |
| Timeout | 15 seconds |

Define the operations: `POST /v1/detect`, `POST /v1/translate`, `POST /v1/translate/async`, `GET /v1/jobs/{id}`, `GET /health`.
Request/response samples are in `integration-spec.md` §3.

**Check (test call):** run `/v1/translate` with
`{"text":"Guten Morgen, mein Drucker funktioniert nicht.","target_lang":"en"}` and expect
`translated_text` plus `source_lang = "de"`.

**Mock screen:** *Integrations → Web Service Connection* → Dev → **Test translation service**
(shows `/health` and a real translation with latency).

**Engine choice (client infra, not Ivanti):** the engine (Azure EU or Grok) and its key are set on the Translation
Service, in `.env` or on the mock page *Integrations → Translation engine*. Ivanti only needs the WSC.

---

## Step 4: Quick actions (create now, keep disabled)

Create two quick actions on the Incident (and ServiceReq) workspace toolbar:

| Quick action | Calls | Enabled when |
|---|---|---|
| **Translate** | Flow B workflow (on-demand) | `DT_TranslationSettings.OnDemandEnabled = true` |
| **Reply with translation** | Flow C workflow (outbound) | `DT_TranslationSettings.OutboundEnabled = true` |

Both settings are `false` in Phase 1, so the buttons stay hidden or disabled.

**Mock screen:** any Incident → toolbar buttons **Translate** and **Reply with translation**, shown disabled
with "coming next". Their API routes return `501 Phase-next`.

---

## Step 5: Workflows

Create three **asynchronous, on-create** workflows. The agent must never wait.

| Workflow | Object | Condition |
|---|---|---|
| WF_Translate_Inbound_Incident | Incident | `Source = 'Email' OR Source = 'Phone'` |
| WF_Translate_Inbound_ServiceReq | ServiceReq | `Source = 'Email' OR Source = 'Phone'` (optional) |
| WF_Translate_Inbound_JournalEmail | Journal.Email | `Direction = 'Incoming'` |

`Email` = created by the Email Listener. `Phone` = logged by an agent with **New Incident** / **New Service Request**
(the customer phoned or came by and the agent typed the text, in any language). Both use the same workflow body;
there is no second translation path. **VERIFY IN TENANT:** the exact values in the `Source` validation list. Add another
channel only if its text can be in a foreign language. The mock reads this list from `workflow.translate_sources` in
`mock-ivanti/config/app.yaml` (env `WORKFLOW_TRANSLATE_SOURCES`, default `Email,Phone`).

Workflow body (same for all three):

1. **Read settings:** stop if `MasterEnabled = false` or `AutoTranslateInbound = false`, or if the object is not in `EnabledObjectsFields`.
2. **Journal.Email only:** if the body equals the parent's Symptom (the email that created the ticket), stop. It is already translated.
3. For each enabled field with text: **create `DT_Translation`** (`Status = pending`, `Direction = inbound`,
   `TargetLang = ServiceDeskLanguage`, ParentObject/ParentRecId/SourceField, CharCount).
4. **Call WSC `/v1/detect`** once on the longest text → `source_lang`.
5. If `source_lang = TargetLang`: update records to `Status = skipped`. Done.
6. For each record: if CharCount > `AsyncThresholdChars`, call `/v1/translate/async`, store `JobId` and poll
   `/v1/jobs/{id}` (wait 1–2 s between polls, max 3 min). Otherwise call `/v1/translate`.
7. On success: update `Status = done`, `TranslatedText`, `SourceLang`, `Engine`.
8. **On any error branch** (timeout, non-2xx, exception): update `Status = failed`, `ErrorCode`, `ErrorMessage`.
   **Do not touch the Incident.** Do not retry in a loop.

### 5b. Workflow `WF_Retranslate_On_Update` (Incident and ServiceReq)

**VERIFY IN TENANT:** trigger options and field-change conditions depend on the Ivanti version.

| Setting | Value |
|---|---|
| Trigger | Updated → Specific fields updated: `Subject` OR `Symptom` |
| Condition | `Source = 'Email' OR Source = 'Phone'` (same list as the on-create workflows) |

1. Stop if `MasterEnabled`, `AutoTranslateInbound` or `AutoRetranslateOnUpdate` is false.
2. For the changed field only: create a new `DT_Translation` from the current text (with `SourceText` and `SourceHash`),
   then set `Superseded = true` on the earlier record of the same field and language.
3. Continue with steps 4-8 above.
4. Quick action **Translate updated text** (form toolbar) does the same on request, in the agent's language. Show it when
   the current `DT_Translation.SourceHash` no longer matches the field. If the tenant cannot calculate a hash in an
   expression, compare `SourceText` with the field instead.

**Do not** create any trigger on `DT_Translation` or `DT_TranslationSettings` (loop guard).

**Check:** send a German test email → within seconds two `DT_Translation` records exist (`done`).
Log an Incident by hand with a German Summary and Description (`Source = Phone`) → the same two records appear;
in English they are `skipped`. Switch the WSC base URL to an invalid host, send again → records become `failed` and the Incident is unchanged.
Restore the URL afterwards.

**Mock screens:** *Integrations → Workflows & processing log* (triggers, loop guard, flow registry, live log).
For the fail-safe, use the header switch **Simulate translation service down**.

---

## Step 6: Form layouts (Translations tab / panel)

1. **Incident form:** add a **Translations** tab (child panel on the DT_Translation relationship) with the columns
   SourceField, SourceLang → TargetLang, Status, Direction, Engine, CreatedOn and a read-only TranslatedText.
   To include journal translations, add a second panel on Journal.Email → DT_Translation, or use a saved
   search `ParentRecId in (Incident.RecId, its Journal RecIds)`.
2. Show the **original next to the translation**: original field (read-only) on the left, TranslatedText on the right.
3. Display rules:
   - `Status = pending` → label "Translating…"
   - `Status = failed` → label "Translation unavailable" + ErrorCode. The original stays visible.
   - `Status = skipped` → "No translation needed"
4. Incident list (saved search): add a calculated **Language** column (e.g. `DE→EN`) and a translation status icon.
5. Employee/Contact forms: show **PreferredLanguage**; also show it on the Incident customer section.

**Mock screens:** Incident list (Language badge + status icon columns), any Incident → **Translations** tab
(side by side, Direction/Engine/Status/timestamp, auto-refresh while pending), Incident 10011-style failure card.

---

## Step 7: Kansoft review (Dev)

Book a 1-hour session with Kansoft and demo in Dev:

- [ ] German email → Incident → translation `done` within seconds
- [ ] Follow-up email (`Incident #…`) → only the new Journal.Email is translated
- [ ] English email → `skipped`
- [ ] Long email (> 2,000 chars) → async path → `done`
- [ ] Service unreachable → `failed`, Incident untouched, "Translation unavailable" shown
- [ ] MasterEnabled = false → nothing created
- [ ] No ticket text in Ivanti workflow logs or service logs
- [ ] `python -m app.check_ivanti` (with `IVANTI_MODE=real`) succeeds against the Dev tenant

Kansoft confirms the field names; update `ivanti_mapping.yaml` if any differ.

---

## Step 8: Promote to UAT, then Prod

1. Package the business objects, settings record, workflows, quick actions and layouts (Ivanti package/promotion).
2. In UAT: create `WSC_Translation_UAT` with the UAT URL and **UAT key** (never reuse the Dev key).
3. Run the Step 7 checklist in UAT with business users (DE, FR, ES, NL, PL samples).
4. Prod: `WSC_Translation_Prod` (timeout 10 s), Prod key, `TRANSLATION_ENGINE` as agreed (`azure` EU or `grok`).
5. Exactly which values change per environment: see `go-live-checklist.md`.

**Mock screen:** *Integrations → Web Service Connection / Ivanti connection*. Use the Dev / UAT / Prod tabs and
"Make active environment" to show that only configuration differs between environments.

---

## Appendix: mock screen map

| Step | Mock screen (http://localhost:8090) |
|---|---|
| 1 Data model | Configure → Integrations → Field mapping · Configure → Translation Settings |
| 2 Email Listener | Requester mailbox (`/ui/mailbox.html`), live processing log |
| 3 WSC + test | Integrations → Web Service Connection → Test translation service |
| 4 Quick actions | Incident form toolbar (disabled, "coming next") |
| 5 Workflows | Integrations → Workflows & processing log · header switch "Simulate translation service down" · Incidents / Service Requests list → **+ New Incident** / **+ New Service Request** (Source = Phone, role Service Desk Analyst) |
| 6 Form layouts | Incident list · Incident form → Translations tab |
| 7 Review | All of the above, plus `python -m app.check_ivanti` |
| 8 Promote | Integrations → environment tabs Dev / UAT / Prod |
