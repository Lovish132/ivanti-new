/* Configure pages (Admin role): Translation Settings, People & languages, Integrations
   (engine, Web Service Connection, ITSM tenant connection, field mapping), Quick Actions,
   Workflows, Translation Log. These mirror what the client's admin builds in the tenant. */

const toggle = (id, on, extra = "") => `<label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""} ${extra}><span class="slider"></span></label>`;
const verify = `<span class="verify">VERIFY IN TENANT</span>`;
const FALLBACK = { requester_profile: "Requester's PreferredLanguage (Employee / Contact)", ticket_detected: "Language detected on the ticket's inbound email", service_desk: "Service desk language" };

/* ------------------------------------------------------- Translation Settings */
async function renderSettings() {
  const d = await api("/api/admin/settings");
  const s = d.settings;
  const enabled = s.enabled_objects_fields || {};
  let order = [...(s.target_lang_fallback_order || [])];
  Object.keys(FALLBACK).forEach((k) => { if (!order.includes(k)) order.push(k); });
  const row = (label, ctrl, help) => `<div class="form-row"><label>${label}</label><div>${ctrl}${help ? `<div class="help">${help}</div>` : ""}</div></div>`;
  $view.innerHTML = `
    <div class="page-head"><h1>Translation Settings</h1><span class="sub">Business object <b>${esc(d.object_name)}</b> (one record) ${verify}</span></div>
    <div class="info-box">Admin-only form for the settings record. Every flow reads it on each run, so changes apply immediately without code changes.
      In each tenant (Dev, UAT, Prod) this record exists once; in this mock all environments share one tenant database.</div>
    <div class="card"><div class="card-h">General</div><div class="card-b">
      ${row("Master switch", toggle("master", s.master_enabled), "MasterEnabled: OFF stops every flow (A, B and C).")}
      ${row("Auto-translate inbound (A)", toggle("auto", s.auto_translate_inbound), "AutoTranslateInbound: translate incoming emails automatically.")}
      ${row("Re-translate after an edit (A2)", toggle("upd", s.auto_retranslate_on_update), "AutoRetranslateOnUpdate: when Summary or Description is edited, translate the changed field again into the service desk language. OFF: the translation is marked Outdated and the agent uses “Translate updated text”.")}
      ${row("On-demand “Translate” (B)", toggle("od", s.on_demand_enabled), "OnDemandEnabled: the Translate quick action and journal icons.")}
      ${row("Outbound “Reply with translation” (C)", toggle("ob", s.outbound_enabled), "OutboundEnabled: translate agent replies before sending.")}
      ${row("Service desk language", `<select class="inp" id="sdl" style="width:220px">${langOptions(d.languages, s.service_desk_language)}</select>`, "ServiceDeskLanguage: target for inbound translation and the last fallback.")}
      ${row("Request timeout (seconds)", `<input class="inp" id="rto" type="number" min="1" max="120" style="width:120px" value="${esc(s.request_timeout_seconds)}">`, "RequestTimeoutSeconds: per call to the translation service.")}
      ${row("Async threshold (characters)", `<input class="inp" id="thr" type="number" min="100" style="width:120px" value="${esc(s.async_threshold_chars)}">`, "AsyncThresholdChars: longer texts use POST /v1/translate/async and polling.")}
      ${row("Cache / reuse translations", toggle("cache", s.cache_enabled), "CacheEnabled: the same text + target language reuses the saved translation (no service call). Agents can still Re-translate.")}
    </div></div>
    <div class="card"><div class="card-h">Languages</div><div class="card-b">
      ${row("Allowed languages", `<div class="lang-grid">${d.languages.map((l) => `<label class="chk"><input type="checkbox" class="al" value="${l}" ${s.allowed_languages.includes(l) ? "checked" : ""}> ${l.toUpperCase()} · ${esc(langName(l))}</label>`).join("")}</div>`,
        "AllowedLanguages: only these are offered and translated. Text in other languages is marked skipped.")}
      ${row("Target language fallback order (C)", `<ol class="fb-list" id="fbList"></ol>`, "TargetLangFallbackOrder: the first step that gives a language wins. The agent sees which one was used.")}
    </div></div>
    <div class="card"><div class="card-h">Enabled objects &amp; fields <span class="muted" style="font-weight:400">(EnabledObjectsFields, JSON)</span></div><div class="card-b">
      <table class="grid matrix"><thead><tr><th>Business object</th><th>Fields that may be translated</th></tr></thead><tbody>
      ${d.available.map((a) => `<tr><td><b>${esc(a.object)}</b></td><td>${a.fields.map((f) =>
        `<label style="margin-right:18px"><input type="checkbox" class="ef" data-o="${esc(a.object)}" data-f="${esc(f)}" ${(enabled[a.object] || []).includes(f) ? "checked" : ""}> ${esc(f)}</label>`).join("")}</td></tr>`).join("")}
      </tbody></table>
      <div class="help muted" style="margin-top:6px">Applies to all flows. The first email of a new ticket is not translated twice (it is the Description).</div>
    </div></div>
    <div class="card"><div class="card-h">Outbound email (Flow C)</div><div class="card-b">
      ${row("Preview required before send", toggle("prev", s.preview_required), "PreviewRequired: Save is blocked until the agent has previewed the translation.")}
      ${row("Allow editing the translated text", toggle("edit", s.allow_edit_translation), "AllowEditTranslation: the right side of the preview is editable; edits are recorded (Edited = true).")}
      ${row("Include the original text", `${toggle("incl", s.include_original)}
          <select class="inp" id="pos" style="width:200px;margin-left:10px"><option value="below" ${s.include_original_position === "below" ? "selected" : ""}>below the translation</option>
          <option value="above" ${s.include_original_position === "above" ? "selected" : ""}>above the translation</option></select>`, "IncludeOriginal / IncludeOriginalPosition: defaults on the email form.")}
      ${row("Add machine-translation disclaimer", toggle("disc", s.add_disclaimer), "AddDisclaimer: the text below, in the email's target language.")}
      ${row("Disclaimer text per language", `<table class="grid disc"><tbody>${d.languages.map((l) =>
          `<tr><td style="width:120px">${l.toUpperCase()} · ${esc(langName(l))}</td><td><input class="inp dt" data-l="${l}" value="${esc((s.disclaimer_texts || {})[l] || "")}"></td></tr>`).join("")}</tbody></table>`,
        "DisclaimerTexts (JSON). Empty = English text is used.")}
    </div></div>
    <button class="btn primary" id="saveSettings">💾 Save settings</button>`;

  function drawOrder() {
    document.getElementById("fbList").innerHTML = order.map((k, i) => `<li><span>${esc(FALLBACK[k])}</span>
      <button class="btn ghost" data-up="${i}" ${i === 0 ? "disabled" : ""}>▲</button><button class="btn ghost" data-dn="${i}" ${i === order.length - 1 ? "disabled" : ""}>▼</button></li>`).join("");
    document.querySelectorAll("[data-up]").forEach((b) => b.onclick = () => { const i = +b.dataset.up; [order[i - 1], order[i]] = [order[i], order[i - 1]]; drawOrder(); });
    document.querySelectorAll("[data-dn]").forEach((b) => b.onclick = () => { const i = +b.dataset.dn; [order[i + 1], order[i]] = [order[i], order[i + 1]]; drawOrder(); });
  }
  drawOrder();
  document.getElementById("saveSettings").onclick = async () => {
    const ef = {};
    document.querySelectorAll(".ef:checked").forEach((c) => (ef[c.dataset.o] = ef[c.dataset.o] || []).push(c.dataset.f));
    const dt = {};
    document.querySelectorAll(".dt").forEach((i) => { if (i.value.trim()) dt[i.dataset.l] = i.value.trim(); });
    const v = (id) => document.getElementById(id);
    try {
      await api("/api/admin/settings", { method: "PUT", body: {
        master_enabled: v("master").checked, auto_translate_inbound: v("auto").checked,
        auto_retranslate_on_update: v("upd").checked,
        on_demand_enabled: v("od").checked, outbound_enabled: v("ob").checked,
        service_desk_language: v("sdl").value, request_timeout_seconds: parseInt(v("rto").value, 10),
        async_threshold_chars: parseInt(v("thr").value, 10), cache_enabled: v("cache").checked,
        allowed_languages: [...document.querySelectorAll(".al:checked")].map((c) => c.value),
        target_lang_fallback_order: order, enabled_objects_fields: ef,
        preview_required: v("prev").checked, allow_edit_translation: v("edit").checked,
        include_original: v("incl").checked, include_original_position: v("pos").value,
        add_disclaimer: v("disc").checked, disclaimer_texts: dt,
      } });
      toast("Translation settings saved");
      await loadMeta();
    } catch (err) { toast(err.message, true, 6000); }
  };
}

/* ------------------------------------------------------- People & languages */
async function renderPeople() {
  const d = await api("/api/admin/people");
  $view.innerHTML = `
    <div class="page-head"><h1>People &amp; languages</h1><span class="sub">Employee and Contact records</span></div>
    <div class="info-box"><b>PreferredLanguage</b> (new field on Employee and Contact ${verify}) drives the default target language:
      for agents (Translate dialog) and for requesters (Reply with translation). <b>Roles</b> decide which quick actions an employee sees.
      In the tenant, roles are assigned through the Employee → Role relationship; this mock stores them on the record.</div>
    <div class="searchbar"><input id="pSearch" class="search" type="search" placeholder="Search people"><span class="spacer"></span>
      <label class="chk"><input type="checkbox" id="pStaff"> Service desk staff only</label></div>
    <table class="grid"><thead><tr><th>Name</th><th>Type</th><th>Email</th><th>Department / Company</th><th>PreferredLanguage</th><th>Roles</th><th></th></tr></thead>
      <tbody id="pRows"></tbody></table>`;
  function draw() {
    const q = document.getElementById("pSearch").value.trim().toLowerCase();
    const staff = document.getElementById("pStaff").checked;
    const rows = d.people.filter((p) => (!q || [p.display_name, p.email, p.department].join(" ").toLowerCase().includes(q))
      && (!staff || p.is_agent || p.roles.includes("Admin")));
    document.getElementById("pRows").innerHTML = rows.map((p) => `<tr data-id="${esc(p.rec_id)}" data-k="${esc(p.key)}">
      <td><b>${esc(p.display_name)}</b>${p.is_agent ? ' <span class="pill status-logged">agent</span>' : ""}</td>
      <td>${esc(p.type)}</td><td>${esc(p.email || "")}</td><td>${esc(p.department || "")}</td>
      <td><select class="inp pl" style="width:170px"><option value="">— not set —</option>${langOptions(d.languages, p.preferred_language)}</select></td>
      <td>${p.key === "employee" ? d.roles.map((r) => `<label class="chk sm"><input type="checkbox" class="pr" value="${esc(r)}" ${p.roles.includes(r) ? "checked" : ""}> ${esc(r)}</label>`).join("")
        : `<span class="muted">Contacts have no roles</span>`}</td>
      <td><button class="btn psave">Save</button></td></tr>`).join("");
    document.querySelectorAll(".psave").forEach((b) => b.onclick = async () => {
      const tr = b.closest("tr");
      const body = { preferred_language: tr.querySelector(".pl").value };
      if (tr.dataset.k === "employee") body.roles = [...tr.querySelectorAll(".pr:checked")].map((c) => c.value);
      try {
        await api(`/api/admin/people/${tr.dataset.k}/${tr.dataset.id}`, { method: "PUT", body });
        const p = d.people.find((x) => x.rec_id === tr.dataset.id);
        p.preferred_language = body.preferred_language; if (body.roles) p.roles = body.roles;
        toast(`Saved ${p.display_name}`);
        await loadMeta();
      } catch (err) { toast(err.message, true); }
    });
  }
  document.getElementById("pSearch").oninput = draw;
  document.getElementById("pStaff").onchange = draw;
  draw();
}

/* -------------------------------------------------------------- Integrations */
function resultBox(r, okText, badText) {
  return `<div class="result ${r.ok ? "ok" : "bad"}"><div class="r-h">${r.ok ? "✓ " + okText : "✕ " + badText} <span class="muted" style="font-weight:400">(${r.elapsed_ms} ms)</span></div>
    <table>${r.steps.map((s) => `<tr><td class="s">${s.ok ? "✓" : "✕"}</td><td class="mono" style="width:260px">${esc(s.step)}</td><td>${esc(s.detail)}
      ${s.input ? `<div class="muted" style="margin-top:4px">In: ${esc(s.input)}<br>Out: <b>${esc(s.output)}</b></div>` : ""}</td></tr>`).join("")}</table>
    ${r.exchanges && r.exchanges.length ? `<details class="raw"><summary>Raw request / response (${r.exchanges.length} HTTP exchange${r.exchanges.length > 1 ? "s" : ""})</summary>
      ${r.exchanges.map((x) => `<div class="raw-x"><div class="mono"><b>${esc(x.method)} ${esc(x.url)}</b> · attempt ${esc(x.attempt)} · ${esc(x.latency_ms)} ms</div>
        <div class="raw-cols"><div><div class="muted">Request headers (key masked)</div><pre>${esc(JSON.stringify(x.request_headers, null, 2))}</pre>
          <div class="muted">Request body</div><pre>${esc(JSON.stringify(x.request_body, null, 2) || "—")}</pre></div>
          <div><div class="muted">Response ${esc(x.status == null ? "" : "HTTP " + x.status)}</div><pre>${esc(x.error || JSON.stringify(x.response_body, null, 2))}</pre></div></div></div>`).join("")}
    </details>` : ""}</div>`;
}

function envTabs(envs, active, sel, id) {
  return `<div class="env-tabs" id="${id}">${envs.map((e) =>
    `<button data-env="${esc(e)}" class="${e === sel ? "sel" : ""}">${esc(e)}${e === active ? '<span class="act">ACTIVE</span>' : ""}</button>`).join("")}</div>`;
}

/* Write-only secret field: never pre-filled; shows whether a key is stored. */
function keyField(id, label, masked, isSet, help = "") {
  return `<div class="form-row"><label>${label}</label><div>
    <div class="key-wrap">
      <input class="inp" id="${id}" type="password" autocomplete="new-password" spellcheck="false"
        placeholder="${isSet ? "Enter a new key to replace the stored one" : "Paste the API key here"}">
      <button type="button" class="btn ghost eye" data-for="${id}" title="Show / hide">👁</button>
      ${isSet ? `<span class="key-chip ok">✓ Key stored · ${esc(masked)}</span>` : `<span class="key-chip none">✕ No key stored</span>`}
      ${isSet ? `<label class="clear-key"><input type="checkbox" id="${id}Clear"> remove stored key</label>` : ""}
    </div>
    <div class="help">${help || "Write-only: the stored key is never shown again. Leave empty to keep it."}</div></div></div>`;
}
function wireEyes(root) {
  root.querySelectorAll("button.eye").forEach((b) => b.onclick = () => {
    const i = document.getElementById(b.dataset.for);
    i.type = i.type === "password" ? "text" : "password";
  });
}
const keyVal = (id) => (document.getElementById(id).value || "").trim() || null;
const keyClear = (id) => !!(document.getElementById(id + "Clear") || {}).checked;

function sourceNote(d, what) {
  return d.source === "admin"
    ? `<div class="src-note"><span class="pill status-active">Saved</span> ${what} changed on this page${d.updated_at ? " (last saved " + esc(fmtDate(d.updated_at)) + ")" : ""}.
        Saved values survive restarts and take precedence over <code>.env</code>.
        <button class="btn" data-reset>↺ Reset to .env defaults</button></div>`
    : `<div class="src-note"><span class="pill status-other">.env</span> Using the values from <code>.env</code> / YAML. Changes you save here are kept across restarts.</div>`;
}
function wireReset(box, again) {
  const b = box.querySelector("[data-reset]");
  if (b) b.onclick = async () => {
    if (!confirm("Forget all saved connection changes (all environments) and use the .env values again?")) return;
    await api("/api/admin/connections/reset", { method: "POST" });
    toast("Connections reset to .env defaults"); await loadMeta(); again();
  };
}
async function makeActive(env) {
  await api("/api/admin/environment", { method: "PUT", body: { env } });
  toast(`Active environment: ${env}`);
  await loadMeta();
  route();
}

async function renderIntegrations(sub) {
  if (sub === "ivanti") sub = "tenant";
  const subs = [["engine", "Translation engine"], ["wsc", "Web Service Connection"], ["tenant", "ITSM tenant connection"], ["mapping", "Field mapping"]];
  $view.innerHTML = `<div class="page-head"><h1>Integrations</h1></div>
    <div class="subtabs">${subs.map(([k, l]) => `<a href="#/integrations/${k}" class="${k === sub ? "active" : ""}">${l}</a>`).join("")}</div><div id="sub"></div>`;
  const box = document.getElementById("sub");
  if (sub === "engine") return renderEngine(box);
  if (sub === "wsc") return renderWsc(box);
  if (sub === "tenant") return renderTenant(box);
  return renderMapping(box);
}

/* The "grok" engine id is any OpenAI-compatible chat API. Its label follows the Base URL
   (Groq vs xAI Grok); the stored settings and the engine id do not change. */
function llmProvider(baseUrl) {
  const u = (baseUrl || "").toLowerCase();
  if (u.includes("groq.com")) return { t: "Groq", d: "LLM translation via Groq's OpenAI-compatible chat API. Needs a Groq API key (gsk_…).", prefix: "gsk", keyHelp: "console.groq.com → <b>API Keys</b> → Create (starts with <code>gsk_</code>)." };
  if (u.includes("x.ai")) return { t: "Grok (xAI)", d: "LLM translation via xAI's OpenAI-compatible chat API. Needs an xAI API key (xai-…).", prefix: "xai", keyHelp: "console.x.ai → <b>API Keys</b> → Create (starts with <code>xai-</code>)." };
  return { t: "OpenAI-compatible LLM", d: "LLM translation via an OpenAI-compatible chat API at the configured Base URL.", prefix: "", keyHelp: "API key of the provider at the Base URL." };
}
function keyMismatch(provider, maskedKey) {
  const k = (maskedKey || "").toLowerCase();
  if (!k || !provider.prefix) return "";
  const other = k.startsWith("gsk") ? "Groq (gsk_)" : k.startsWith("xai") ? "xAI (xai-)" : "";
  return other && !k.startsWith(provider.prefix)
    ? `The stored key looks like a ${other} key, but the Base URL points to ${provider.t}. Check the key or the Base URL.` : "";
}
const engineList = (grokBaseUrl) => [
  { k: "mock", t: "Mock engine", d: "Offline demo. Uses a small built-in glossary; no key, no internet." },
  { k: "azure", t: "Azure AI Translator (EU)", d: "Microsoft Translator v3 on the EU endpoint. Needs a subscription key and region." },
  { k: "grok", ...llmProvider(grokBaseUrl) },
];

async function renderEngine(box) {
  box.innerHTML = `<p><span class="spinner"></span> Reading engine settings from the translation service…</p>`;
  let d;
  try { d = await api("/api/admin/engine"); if (!box.isConnected) return; }   // user moved to another page meanwhile
  catch (err) {
    if (!box.isConnected) return;
    box.innerHTML = `<div class="result bad"><div class="r-h">✕ Cannot load engine settings</div><div style="padding:8px 10px">${esc(err.message)}</div></div>
      <p class="muted">The engine lives in the translation service. This page reaches it through the active environment's
      <a href="#/integrations/wsc">Web Service Connection</a> base URL.</p><button class="btn" id="eRetry">↻ Retry</button>`;
    document.getElementById("eRetry").onclick = () => renderEngine(box);
    return;
  }
  const ENGINES = engineList(d.grok.base_url);
  const prov = llmProvider(d.grok.base_url);
  const mismatch = keyMismatch(prov, d.grok.api_key_masked);
  const sel = S.engineSel && ENGINES.some((e) => e.k === S.engineSel) ? S.engineSel : d.active;
  const st = (ok) => ok ? `<span class="key-chip ok">✓ ready</span>` : `<span class="key-chip none">key missing</span>`;
  box.innerHTML = `
    <div class="info-box">The <b>Translation Service</b> runs on client infrastructure and does the actual translating. Choose its engine and
      enter that engine's credentials here. They are stored <b>on the service</b> (not in the ITSM tenant), take effect immediately and survive restarts.
      This page reaches the service at <code>${esc(d.service_url)}</code> (${esc(d.wsc_name)}, environment <b>${esc(d.env)}</b>) with the admin key
      <code>TS_ADMIN_API_KEY</code>. Keys are write-only and never sent back to the browser.</div>
    <div class="status-strip">
      <div><span class="muted">Engine in use</span><b>${esc((ENGINES.find((e) => e.k === d.active) || {}).t || d.active)}</b></div>
      <div><span class="muted">Status</span>${d.active_configured ? `<b class="ok-t">✓ Configured</b>` : `<b class="bad-t">✕ Not configured: add the key below</b>`}</div>
      <div><span class="muted">Settings from</span><b>${d.source === "admin" ? "Admin page (saved)" : ".env / service.yaml"}</b>${d.updated_at ? `<span class="muted"> · ${esc(fmtDate(d.updated_at))}</span>` : ""}</div>
    </div>
    <div class="section-title" style="margin:12px 0 8px">1 · Choose the engine</div>
    <div class="engine-cards">${ENGINES.map((e) => `
      <label class="engine-card ${e.k === sel ? "sel" : ""}">
        <input type="radio" name="eng" value="${e.k}" ${e.k === sel ? "checked" : ""}>
        <div class="ec-t">${esc(e.t)} ${e.k === d.active ? '<span class="pill status-active">In use</span>' : ""}</div>
        <div class="ec-d">${esc(e.d)}</div>
        <div class="ec-s">${e.k === "mock" ? `<span class="key-chip ok">✓ no key needed</span>` : st(d[e.k].configured)}</div>
      </label>`).join("")}</div>
    <div class="section-title" style="margin:14px 0 8px">2 · Engine settings</div>
    <div class="card" data-eng="mock" ${sel !== "mock" ? "hidden" : ""}><div class="card-h">Mock engine</div><div class="card-b">
      <p style="margin:0">Nothing to configure. Simulated latency: <b>${esc(d.mock.latency_ms)} ms</b> (<code>MOCK_ENGINE_LATENCY_MS</code>).</p></div></div>
    <div class="card" data-eng="azure" ${sel !== "azure" ? "hidden" : ""}><div class="card-h">Azure AI Translator (EU)</div><div class="card-b">
      <div class="form-row"><label>Endpoint</label><div><input class="inp" id="azEp" value="${esc(d.azure.endpoint)}">
        <div class="help">EU data zone: <code>https://api-eu.cognitive.microsofttranslator.com</code></div></div></div>
      <div class="form-row"><label>Region</label><div><input class="inp" id="azRg" value="${esc(d.azure.region)}" style="width:220px">
        <div class="help">Region of the Translator resource, e.g. <code>westeurope</code></div></div></div>
      ${keyField("azKey", "Subscription key", d.azure.key_masked, d.azure.key_set, "Azure portal → Translator resource → <b>Keys and Endpoint</b> → KEY 1. Write-only.")}
    </div></div>
    <div class="card" data-eng="grok" ${sel !== "grok" ? "hidden" : ""}><div class="card-h"><span id="gkTitle">${esc(prov.t)}</span>
        <span class="muted" style="font-weight:400">engine id <code>grok</code> · OpenAI-compatible</span></div><div class="card-b">
      ${mismatch ? `<div class="warn-box" id="gkWarn">⚠ ${esc(mismatch)}</div>` : ""}
      <div class="form-row"><label>Base URL</label><div><input class="inp" id="gkUrl" value="${esc(d.grok.base_url)}">
        <div class="help">OpenAI-compatible API root: <code>https://api.groq.com/openai/v1</code> (Groq) or <code>https://api.x.ai/v1</code> (xAI Grok). The label follows this URL.</div></div></div>
      <div class="form-row"><label>Model</label><div><input class="inp" id="gkModel" value="${esc(d.grok.model)}" style="width:220px"> <span class="verify">VERIFY</span>
        <div class="help">Confirm the model name available on your account at this provider.</div></div></div>
      ${keyField("gkKey", "API key", d.grok.api_key_masked, d.grok.api_key_set, `<span id="gkKeyHelp">${prov.keyHelp}</span> Write-only.`)}
    </div></div>
    <div class="section-title" style="margin:14px 0 8px">3 · Save and test</div>
    <button class="btn primary" id="eSave">💾 Save &amp; use this engine</button>
    <button class="btn" id="eTest">▶ Test engine</button>
    ${d.source === "admin" ? `<button class="btn" id="eReset">↺ Reset to .env defaults</button>` : ""}
    <div id="eRes"></div>`;
  wireEyes(box);
  box.querySelector("#gkUrl").oninput = (e) => {   // live label while typing the Base URL
    const pv = llmProvider(e.target.value);
    box.querySelector("#gkTitle").textContent = pv.t;
    box.querySelector("#gkKeyHelp").innerHTML = pv.keyHelp;
    const gc = box.querySelector('.engine-card input[value="grok"]');
    if (gc) gc.closest(".engine-card").querySelector(".ec-t").firstChild.textContent = pv.t + " ";
  };
  box.querySelectorAll("input[name=eng]").forEach((r) => r.onchange = () => {
    S.engineSel = r.value;
    box.querySelectorAll(".engine-card").forEach((c) => c.classList.toggle("sel", c.querySelector("input").checked));
    box.querySelectorAll("[data-eng]").forEach((c) => c.hidden = c.dataset.eng !== r.value);
  });
  document.getElementById("eSave").onclick = async () => {
    const active = box.querySelector("input[name=eng]:checked").value;
    const body = { active,
      azure: { endpoint: document.getElementById("azEp").value, region: document.getElementById("azRg").value, key: keyVal("azKey"), clear_key: keyClear("azKey") },
      grok: { base_url: document.getElementById("gkUrl").value, model: document.getElementById("gkModel").value, api_key: keyVal("gkKey"), clear_key: keyClear("gkKey") } };
    try {
      const r = await api("/api/admin/engine", { method: "PUT", body });
      S.engineSel = null;
      toast(r.active_configured ? `Saved: the service now uses ${active}` : `Saved, but ${active} has no key yet`, !r.active_configured);
      await renderEngine(box);
      if (r.active_configured) document.getElementById("eTest").click();
    } catch (err) { toast(err.message, true, 6000); }
  };
  document.getElementById("eTest").onclick = async () => {
    const res = document.getElementById("eRes");
    res.innerHTML = `<p><span class="spinner"></span> Sending a test sentence through ${esc(d.wsc_name)} …</p>`;
    const r = await api(`/api/admin/wsc/${encodeURIComponent(d.env)}/test`, { method: "POST" });
    res.innerHTML = resultBox(r, "Engine works end to end", "Test translation failed");
  };
  const rs = document.getElementById("eReset");
  if (rs) rs.onclick = async () => {
    if (!confirm("Forget the engine settings saved here and use the .env values again?")) return;
    try { await api("/api/admin/engine/reset", { method: "POST" }); S.engineSel = null; toast("Engine settings reset to .env defaults"); renderEngine(box); }
    catch (err) { toast(err.message, true); }
  };
}

async function renderWsc(box) {
  const d = await api("/api/admin/wsc");
  if (!box.isConnected) return;
  const sel = S.wscEnv && d.environments.some((e) => e.env === S.wscEnv) ? S.wscEnv : d.active_env;
  const w = d.environments.find((e) => e.env === sel);
  box.innerHTML = `
    <div class="info-box">The tenant's <b>Web Service Connection</b>. <b>All</b> calls to the translation service from all three flows go through it
      (base URL + auth header + timeout + retries), defined per environment. The key is one of the <b>caller keys</b> the service accepts (<code>TS_API_KEYS</code>).</div>
    ${sourceNote(d, "Connections were")}
    ${d.simulate_service_down ? `<div class="warn-box">⚠ <b>Simulate translation service down</b> is ON: the active connection is pointed at an unreachable address.</div>` : ""}
    ${envTabs(d.environments.map((e) => e.env), d.active_env, sel, "wscEnvs")}
    <div class="card"><div class="card-h">${esc(w.name)} ${w.env === d.active_env ? '<span class="pill status-active">Active</span>' : ""}</div><div class="card-b">
      <div class="form-row"><label>Connection name</label><input class="inp" readonly value="${esc(w.name)}"></div>
      <div class="form-row"><label>Base URL</label><div><input class="inp" id="wUrl" value="${esc(w.base_url)}"><div class="help">Translation service root, e.g. https://translation.client.internal</div></div></div>
      <div class="form-row"><label>Auth header name</label><div><input class="inp" id="wHdr" value="${esc(w.auth_header)}" style="width:220px"><div class="help">Header that carries the key (default <code>X-API-Key</code>)</div></div></div>
      ${keyField("wKey", "API key", w.api_key_masked, w.api_key_set, "Must be one of the service's <code>TS_API_KEYS</code> (demo: <code>dev-ts-key-change-me</code>). Write-only.")}
      <div class="form-row"><label>Timeout (seconds)</label><input class="inp" id="wTo" type="number" min="1" max="120" style="width:120px" value="${esc(w.timeout_seconds)}"></div>
      <div class="form-row"><label>Retries</label><div><input class="inp" id="wRe" type="number" min="0" max="5" style="width:120px" value="${esc(w.retries)}"><div class="help">Extra attempts on connection errors, HTTP 429 and 5xx</div></div></div>
    </div></div>
    <button class="btn primary" id="wSave">💾 Save</button>
    <button class="btn" id="wTest">▶ Test translation service</button>
    ${w.env !== d.active_env ? `<button class="btn" id="wAct">Make ${esc(w.env)} the active environment</button>` : ""}
    <div id="wRes"></div>`;
  box.querySelectorAll("#wscEnvs button").forEach((b) => b.onclick = () => { S.wscEnv = b.dataset.env; renderWsc(box); });
  wireEyes(box); wireReset(box, () => renderWsc(box));
  document.getElementById("wSave").onclick = async () => {
    try {
      await api(`/api/admin/wsc/${w.env}`, { method: "PUT", body: { base_url: document.getElementById("wUrl").value,
        auth_header: document.getElementById("wHdr").value.trim() || "X-API-Key", api_key: keyVal("wKey"), clear_key: keyClear("wKey"),
        timeout_seconds: parseFloat(document.getElementById("wTo").value), retries: parseInt(document.getElementById("wRe").value, 10) } });
      toast("Web Service Connection saved (kept across restarts)"); renderWsc(box);
    } catch (err) { toast(err.message, true); }
  };
  document.getElementById("wTest").onclick = async () => {
    const res = document.getElementById("wRes");
    res.innerHTML = `<p><span class="spinner"></span> Calling ${esc(w.base_url)} …</p>`;
    const r = await api(`/api/admin/wsc/${w.env}/test`, { method: "POST" });
    res.innerHTML = resultBox(r, "Translation service reachable", "Translation service call failed");
  };
  const act = document.getElementById("wAct");
  if (act) act.onclick = () => makeActive(w.env);
}

async function renderTenant(box) {
  const d = await api("/api/admin/ivanti");
  if (!box.isConnected) return;
  const sel = S.ivEnv && d.environments.some((e) => e.env === S.ivEnv) ? S.ivEnv : d.active_env;
  const v = d.environments.find((e) => e.env === sel);
  box.innerHTML = `
    <div class="info-box"><b>Going live = configuration only:</b> mode <b>real</b> + the tenant's base URL + its REST API key.
      The real client uses the tenant's OData REST API (<code>${esc(v.auth_header)}: ${esc(v.auth_value_example)}</code>).
      It already works against this mock: set mode <b>real</b> with base URL <code>http://localhost:8090</code>.</div>
    ${sourceNote(d, "Connections were")}
    ${envTabs(d.environments.map((e) => e.env), d.active_env, sel, "ivEnvs")}
    <div class="card"><div class="card-h">ITSM tenant connection · ${esc(v.env)} ${v.env === d.active_env ? '<span class="pill status-active">Active</span>' : ""}</div><div class="card-b">
      <div class="form-row"><label>Mode</label><div>
        <label><input type="radio" name="ivMode" value="mock" ${v.mode === "mock" ? "checked" : ""}> mock: local mock tenant, no HTTP</label>&nbsp;&nbsp;
        <label><input type="radio" name="ivMode" value="real" ${v.mode === "real" ? "checked" : ""}> real: OData REST API</label></div></div>
      <div class="form-row"><label>Base URL</label><input class="inp" id="ivUrl" value="${esc(v.base_url)}"></div>
      <div class="form-row"><label>Tenant</label><div><input class="inp" id="ivTenant" value="${esc(v.tenant)}"> ${verify}</div></div>
      ${keyField("ivKey", "REST API key", v.api_key_masked, v.api_key_set, "Sent as <code>Authorization: rest_api_key=…</code>. Against this mock: the demo key from <code>.env</code>. Write-only.")}
      <div class="form-row"><label>API path prefix</label><div><input class="inp" readonly value="${esc(v.path_prefix || "(none)")}"> ${verify}
        <div class="help">Some tenants use <code>/HEAT</code>; set in the field-mapping configuration. The mock serves both.</div></div></div>
      <div class="form-row"><label>Resolved Incidents URL</label><input class="inp mono" readonly value="${esc(v.incidents_url)}"></div>
    </div></div>
    <button class="btn primary" id="ivSave">💾 Save</button>
    <button class="btn" id="ivTest">▶ Test tenant connection</button>
    ${v.env !== d.active_env ? `<button class="btn" id="ivAct">Make ${esc(v.env)} the active environment</button>` : ""}
    <div id="ivRes"></div>`;
  box.querySelectorAll("#ivEnvs button").forEach((b) => b.onclick = () => { S.ivEnv = b.dataset.env; renderTenant(box); });
  wireEyes(box); wireReset(box, () => renderTenant(box));
  document.getElementById("ivSave").onclick = async () => {
    try {
      await api(`/api/admin/ivanti/${v.env}`, { method: "PUT", body: {
        mode: document.querySelector("input[name=ivMode]:checked").value, base_url: document.getElementById("ivUrl").value,
        tenant: document.getElementById("ivTenant").value, api_key: keyVal("ivKey"), clear_key: keyClear("ivKey") } });
      toast("Tenant connection saved (kept across restarts)"); await loadMeta(); renderTenant(box);
    } catch (err) { toast(err.message, true); }
  };
  document.getElementById("ivTest").onclick = async () => {
    const res = document.getElementById("ivRes");
    res.innerHTML = `<p><span class="spinner"></span> Reading one Incident…</p>`;
    const r = await api(`/api/admin/ivanti/${v.env}/test`, { method: "POST" });
    res.innerHTML = resultBox(r, "Tenant connection OK: read one Incident", "Tenant connection failed");
  };
  const act = document.getElementById("ivAct");
  if (act) act.onclick = () => makeActive(v.env);
}

async function renderMapping(box) {
  const d = await api("/api/admin/mapping");
  if (!box.isConnected) return;
  box.innerHTML = `
    <div class="warn-box"><b>Every object name, field name and the API path prefix must be verified in the client's tenant.</b>
      They come from the field-mapping configuration file. The code uses only the logical names on the left.</div>
    <div class="card"><div class="card-h">REST API</div><div class="card-b">
      <table class="grid"><tbody>
        <tr><td style="width:220px">Path prefix</td><td class="mono">${esc(d.api.path_prefix || "(none)")}</td><td>${verify}</td></tr>
        <tr><td>OData root</td><td class="mono">${esc(d.api.odata_root)}</td><td>${verify}</td></tr>
        <tr><td>Auth header</td><td class="mono">${esc(d.api.auth_header)}: ${esc(d.api.auth_value)}</td><td>${verify}</td></tr>
      </tbody></table></div></div>
    ${d.objects.map((o) => `<div class="card"><div class="card-h">${esc(o.display_name)} <span class="mono muted" style="font-weight:400">${esc(o.url_path)}</span>
        <span class="verify" style="margin-left:auto">VERIFY IN TENANT</span></div><div class="card-b">
      <table class="grid"><thead><tr><th style="width:220px">Logical name (code)</th><th>Tenant field</th><th></th></tr></thead><tbody>
      ${Object.entries(o.fields).map(([k, f]) => `<tr><td class="mono">${esc(o.key)}.${esc(k)}</td><td class="mono"><b>${esc(f)}</b></td><td><span class="verify">VERIFY</span></td></tr>`).join("")}
      </tbody></table></div></div>`).join("")}`;
}

/* ------------------------------------------------- Quick Actions (designer view) */
function kvTable(obj) {
  if (!obj || typeof obj !== "object") return `<span class="mono">${esc(obj ?? "")}</span>`;
  return `<table class="kv">${Object.entries(obj).map(([k, v]) => `<tr><td class="mono">${esc(k)}</td><td class="mono">${
    v && typeof v === "object" ? kvTable(v) : esc(v)}</td></tr>`).join("")}</table>`;
}

async function renderQuickActions() {
  const d = await api("/api/admin/quick-actions");
  $view.innerHTML = `
    <div class="page-head"><h1>Quick Actions</h1><span class="sub">Read-only designer view · Web Service Connection <b>${esc(d.wsc_name)}</b> (${esc(d.environment)})</span>
      <a class="btn" style="margin-left:auto" href="/api/admin/quick-actions/export" download="quick_actions.json">⬇ Export as JSON</a></div>
    <div class="info-box">What the client's admin builds in the tenant's Quick Action editor. Each action is a <b>Web Request</b> through the
      Web Service Connection; the response is mapped into a <b>DT_Translation</b> record. Expressions use the tenant syntax <code>$(Field)</code>. All names ${verify}</div>
    ${d.quick_actions.map((q) => `
      <div class="card qa"><div class="card-h"><span class="qa-label">${esc(q.label)}</span> <span class="mono muted">${esc(q.id)}</span>
          <span class="pill status-logged" style="margin-left:auto">Flow ${esc(q.flow)}</span></div><div class="card-b">
        <table class="kv top"><tbody>
          <tr><td>Business objects</td><td>${esc((q.business_objects || []).join(", "))}</td></tr>
          <tr><td>Placement</td><td>${esc((q.placement || []).join(" · "))}</td></tr>
          <tr><td>Roles</td><td>${esc((q.roles || []).join(", "))}</td></tr>
          <tr><td>Visible when</td><td class="mono">${esc(q.visible_when || "")}</td></tr>
          ${q.opens ? `<tr><td>Opens</td><td>${esc(q.opens)}</td></tr>` : ""}
          ${q.prompts ? `<tr><td>Prompts</td><td>${q.prompts.map((p) => `<div><b>${esc(p.name)}</b> · ${esc(p.type)}${p.default ? ` · default <span class="mono">${esc(p.default)}</span>` : ""}</div>`).join("")}</td></tr>` : ""}
          ${q.target_language ? `<tr><td>Target language</td><td>${kvTable(q.target_language)}</td></tr>` : ""}
        </tbody></table>
        ${(q.steps || []).map((s, i) => `<div class="qa-step"><div class="qa-step-h">${i + 1}. ${esc(s.name)} <span class="pill status-other">${esc(s.type)}</span></div>
          ${s.method ? `<div class="mono qa-url"><b>${esc(s.method)}</b> ${esc(s.url || "")}</div>` : ""}
          ${s.url_when_long_text ? `<div class="muted">Long text: <span class="mono">${esc(s.url_when_long_text)}</span></div>` : ""}
          ${s.web_service_connection ? `<div class="muted">Connection: <span class="mono">${esc(s.web_service_connection)}</span>${s.timeout_seconds ? ` · timeout <span class="mono">${esc(s.timeout_seconds)}</span>` : ""}</div>` : ""}
          ${s.condition ? `<div class="muted">Condition: <span class="mono">${esc(s.condition)}</span></div>` : ""}
          ${s.search ? `<div class="muted">Search: <span class="mono">${esc(s.search)}</span></div>` : ""}
          ${s.action ? `<div class="muted">${esc(s.action)}</div>` : ""}
          <div class="qa-cols">
            ${s.headers ? `<div><div class="qa-sub">Headers</div>${kvTable(s.headers)}</div>` : ""}
            ${s.body_template ? `<div><div class="qa-sub">Body template</div><pre>${esc(s.body_template)}</pre></div>` : ""}
            ${s.response_mapping ? `<div><div class="qa-sub">Response → field mapping</div>${kvTable(s.response_mapping)}</div>` : ""}
            ${s.creates ? `<div><div class="qa-sub">Creates</div>${kvTable(s.creates)}</div>` : ""}
            ${s.on_error ? `<div><div class="qa-sub">On error</div>${kvTable(s.on_error)}</div>` : ""}
          </div>
          ${s.on_translation_error ? `<div class="muted">On translation error: ${esc(s.on_translation_error)}</div>` : ""}
          ${s.on_found ? `<div class="muted">If found: ${esc(s.on_found)}</div>` : ""}
        </div>`).join("")}
      </div></div>`).join("")}`;
}

/* ------------------------------------------------------ Workflows (read-only) */
async function renderWorkflows() {
  const d = await api("/api/admin/workflows");
  $view.innerHTML = `
    <div class="page-head"><h1>Workflows</h1><span class="sub">Read-only view of what the client's admin configures</span></div>
    <div class="info-box"><b>Loop guard:</b> ${esc(d.loop_guard)} Excluded objects: <b>${d.excluded_objects.map(esc).join(", ")}</b>.</div>
    <div class="card"><div class="card-h">Triggers registered in this mock's workflow engine</div><div class="card-b">
      <table class="grid"><thead><tr><th>Trigger</th><th>Business object</th><th>Event</th></tr></thead><tbody>
      ${d.registered_triggers.map((t) => `<tr><td>${esc(t.name)}</td><td>${esc(t.object)}</td><td>${esc(t.event)}</td></tr>`).join("")}</tbody></table></div></div>
    ${d.workflows.map((w) => `<div class="card"><div class="card-h"><span class="mono">${esc(w.id)}</span>
        <span class="pill status-logged" style="margin-left:auto">Flow ${esc(w.flow)}</span></div><div class="card-b">
      <table class="kv top"><tbody>
        <tr><td>Business object</td><td>${esc(w.business_object)}</td></tr>
        <tr><td>Trigger</td><td>${esc(w.trigger)}</td></tr>
        <tr><td>Condition</td><td class="mono">${esc(w.condition)}</td></tr>
      </tbody></table>
      <ol class="wf-steps">${w.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol></div></div>`).join("")}
    ${(d.future_options || []).map((f) => `<div class="card future"><div class="card-h"><span class="mono">${esc(f.id)}</span>
        <span class="phase-next" style="margin-left:auto">FUTURE OPTION · NOT BUILT</span></div><div class="card-b">
      <table class="kv top"><tbody><tr><td>Trigger</td><td>${esc(f.trigger)}</td></tr><tr><td>Condition</td><td class="mono">${esc(f.condition)}</td></tr></tbody></table>
      <ol class="wf-steps">${f.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol></div></div>`).join("")}
    <div class="card"><div class="card-h">Processing log (metadata only, newest first) <span class="muted" style="font-weight:400;margin-left:auto">auto-refresh</span></div><div class="card-b">
      <table class="grid log-table"><thead><tr><th style="width:150px">Time</th><th style="width:90px">Stage</th><th style="width:50px">Level</th><th>Message</th></tr></thead><tbody id="logRows"></tbody></table>
    </div></div>`;
  async function load() {
    const rows = await api("/api/ui/log?limit=150");
    const el = document.getElementById("logRows");
    if (el) el.innerHTML = rows.map((r) => `<tr><td class="mono">${esc(fmtDate(r.ts))}</td><td>${esc(r.stage)}</td><td class="lvl-${esc(r.level)}">${esc(r.level)}</td><td>${esc(r.message)}</td></tr>`).join("")
      || `<tr><td colspan="4" class="muted">No entries yet.</td></tr>`;
  }
  await load();
  every(3000, () => load().catch(() => {}));
}

/* ------------------------------------------------------------ Translation Log */
async function renderTranslationLog() {
  $view.innerHTML = `
    <div class="page-head"><h1>Translation Log</h1><span class="sub">Object <b>DT_TranslationLog</b> (optional) ${verify} · one row per call · <b>no text content</b></span></div>
    <div class="searchbar log-filters" id="lf"></div>
    <table class="grid"><thead><tr><th>Time</th><th>Flow</th><th>Operation</th><th>Object</th><th>Record</th><th>Languages</th>
      <th>Chars</th><th>Engine</th><th>Status</th><th>Error</th><th>Latency</th><th>User</th><th>Env</th></tr></thead>
      <tbody id="lRows"><tr><td colspan="13" class="muted">Loading…</td></tr></tbody></table>`;
  const F = S.logFilter;
  const sel = (k, label, values) => `<label>${label} <select class="inp small" data-f="${k}"><option value="">All</option>${values.map((v) =>
    `<option ${F[k] === v ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>`;
  async function load(force = false) {
    const qs = new URLSearchParams(Object.entries(F).filter(([, v]) => v)).toString();
    const d = await api("/api/admin/translation-log" + (qs ? "?" + qs : ""));
    const key = JSON.stringify(d) + qs;
    if (!force && key === S.lastRender) return;
    S.lastRender = key;
    const lf = document.getElementById("lf");
    if (!lf) return;
    if (force || !lf.dataset.drawn) {
      lf.dataset.drawn = "1";
      lf.innerHTML = `${sel("flow", "Flow", d.facets.flow)}${sel("status", "Status", d.facets.status)}${sel("engine", "Engine", d.facets.engine)}
        ${sel("user", "User", d.facets.requested_by)}${sel("obj", "Object", d.facets.parent_object)}
        <label>Record <input class="inp small" data-f="rec" value="${esc(F.rec || "")}" placeholder="RecId starts with…"></label>
        <span class="spacer"></span><span class="muted">${d.rows.length} row(s) · auto-refresh</span>`;
      lf.querySelectorAll("[data-f]").forEach((x) => x.onchange = () => { F[x.dataset.f] = x.value.trim(); load(true); });
    }
    document.getElementById("lRows").innerHTML = d.rows.map((r) => `<tr>
      <td class="mono">${esc(fmtDate(r.created_on))}</td><td><span class="dir dir-${esc(r.flow)}">${esc(r.flow)}</span></td><td>${esc(r.operation)}</td>
      <td>${esc(r.parent_object || "")}</td><td class="mono">${esc((r.parent_rec_id || "").slice(0, 8))}</td>
      <td>${r.source_lang || r.target_lang ? `${esc((r.source_lang || "?").toUpperCase())}→${esc((r.target_lang || "?").toUpperCase())}` : ""}</td>
      <td>${esc(r.char_count ?? "")}</td><td>${esc(r.engine || "")}</td>
      <td class="${r.status === "failed" ? "bad-t" : r.status === "ok" ? "ok-t" : ""}">${esc(r.status)}</td><td class="mono">${esc(r.error_code || "")}</td>
      <td>${r.latency_ms != null ? esc(r.latency_ms) + " ms" : ""}</td><td>${esc(r.requested_by || "")}</td><td>${esc(r.environment || "")}</td></tr>`).join("")
      || `<tr><td colspan="13" class="muted">No calls logged yet.</td></tr>`;
  }
  await load(true);
  every(4000, () => load().catch(() => {}));
}
