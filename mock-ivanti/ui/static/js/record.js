/* List view, record form (Incident / Service Request) and the "Translate" dialog (Flow B). */

/* ---------------------------------------------------------------- list view */
function langBadge(tr) {
  if (!tr || !tr.badge) return `<span class="muted">—</span>`;
  return `<span class="lang${tr.badge.includes("→") ? "" : " plain"}">${esc(tr.badge)}</span>`;
}
const savedName = (obj) => (S.saved[obj] === "open" ? "All Open " : "All ") + OBJ[obj].title;
const applySaved = (obj, rows) => rows.filter((r) => S.saved[obj] !== "open" || !CLOSED.test(r.status || ""));

async function renderList(obj) {
  const o = OBJ[obj];
  $view.innerHTML = `
    <div class="searchbar">
      <select id="saved" class="saved">
        <option value="open" ${S.saved[obj] === "open" ? "selected" : ""}>All Open ${o.title}</option>
        <option value="all" ${S.saved[obj] === "all" ? "selected" : ""}>All ${o.title}</option>
      </select>
      <span class="muted" id="count"></span>
      <span class="spacer"></span>
      <input id="search" class="search" type="search" placeholder="Search for ${o.single}" value="${esc(S.search)}">
    </div>
    <div class="actbar">
      ${can("create_ticket") ? `<button class="act" id="newTicket" title="Log a ${o.single} for a customer who called or came by (Source = Phone). Emails create tickets through the Email Listener.">＋ New ${o.single}</button>` : ""}
      <button class="act" id="refresh">⟳ Refresh</button>
    </div>
    <table class="grid">
      <thead><tr>
        <th>${o.single} ID</th><th>Summary</th><th>Customer</th><th>Status</th><th>${o.prioLabel}</th>
        <th>Team</th><th>Owner</th><th>Source</th><th>Created On</th><th>Language</th><th>Translation</th>
      </tr></thead>
      <tbody id="rows"><tr><td colspan="11" class="muted">Loading…</td></tr></tbody>
    </table>`;
  document.getElementById("refresh").onclick = () => load(true);
  const nb = document.getElementById("newTicket");
  if (nb) nb.onclick = () => openNewTicketForm(obj);
  document.getElementById("saved").onchange = (e) => { S.saved[obj] = e.target.value; load(true); };
  document.getElementById("search").oninput = (e) => { S.search = e.target.value.trim().toLowerCase(); load(true); };

  async function load(force = false) {
    const rows = await api(`/api/ui/tickets/${obj}`);
    const key = JSON.stringify(rows) + S.search + S.saved[obj];
    if (!force && key === S.lastRender) return;
    S.lastRender = key;
    const prev = S.seen[obj];
    S.seen[obj] = new Set(rows.map((r) => r.rec_id));
    const filtered = applySaved(obj, rows).filter((r) => !S.search ||
      [r.number, r.subject, r.customer_name, r.status].join(" ").toLowerCase().includes(S.search));
    S.lists[obj] = filtered.map((r) => r.rec_id);
    const tbody = document.getElementById("rows");
    if (!tbody) return;
    document.getElementById("count").textContent = `(${filtered.length} records)`;
    tbody.innerHTML = filtered.length ? filtered.map((r) => `
      <tr class="clickable ${prev && !prev.has(r.rec_id) ? "new" : ""}" data-id="${esc(r.rec_id)}">
        <td class="num"><a href="${o.rec}${esc(r.rec_id)}">${esc(r.number)}</a></td>
        <td><div class="ellipsis" title="${esc(r.subject)}">${esc(r.subject)}</div></td>
        <td>${esc(r.customer_name)}</td>
        <td>${esc(r.status)}</td>
        <td>${esc(r.priority)}</td>
        <td>${esc(r.owner_team)}</td>
        <td>${esc(r.owner || "")}</td>
        <td>${esc(r.source)}</td>
        <td>${esc(fmtDate(r.created_on))}</td>
        <td>${langBadge(r.translation)}</td>
        <td>${tstat(r.translation && r.translation.status)}</td>
      </tr>`).join("") : `<tr><td colspan="11" class="muted">No records.</td></tr>`;
    tbody.querySelectorAll("tr.clickable").forEach((tr) => tr.onclick = (e) => {
      if (!e.target.closest("a")) location.hash = o.rec + tr.dataset.id;
    });
  }
  await load(true);
  every(4000, () => load().catch(() => {}));
}

/* ------------------------------------------------------- translation helpers */
const DIR_LABEL = { inbound: "Inbound (auto)", on_demand: "On-demand", outbound: "Outbound reply" };
const current = (trs) => trs.filter((t) => !t.superseded);

/* Language shown inline on a record: the one the agent last asked for in the Translate
   dialog (kept per record until switched back), else the agent's own language. */
const viewLang = (ticketId) => S.viewLang[ticketId] || me().lang;

/* The translation shown inline for a field: newest current record in the view language. */
function pickTranslation(trs, recId, field, lang) {
  const cands = current(trs).filter((t) => t.parent_rec_id === recId && t.source_field === field && t.direction !== "outbound");
  return cands.find((t) => t.target_lang === lang && !t.outdated) || cands.find((t) => t.target_lang === lang) || null;
}

/* "Show in EN" link when the record is viewed in another language than the agent's own. */
function backToMine(ticketId) {
  return viewLang(ticketId) !== me().lang
    ? ` · <a href="#" data-vl="${esc(ticketId)}" title="Show translations in your own language">Show in ${esc(me().lang.toUpperCase())}</a>` : "";
}

/* Fields whose text was edited after the translation shown to this agent was made. */
const outdatedFields = (trs, recId) => ["Subject", "Symptom"].filter((f) => {
  const t = pickTranslation(trs, recId, f, viewLang(recId));
  return t && t.outdated && t.status !== "pending";
});

/* Summary / Description while editing: always the ORIGINAL text, never the translation. */
function editBox(recId, name) {
  const v = S.edit[recId][name];
  return { chip: `<div class="tr-chip editing">✎ Editing the original text</div>`,
    box: name === "subject" ? `<input class="inp" data-ed="subject" maxlength="500" value="${esc(v)}">`
      : `<textarea class="inp" data-ed="symptom" rows="9">${esc(v)}</textarea>` };
}

function fieldBox(recId, field, original, trs, kind) {
  const t = pickTranslation(trs, recId, field, viewLang(recId));
  const key = `${recId}:${field}`;
  if (!t) return { box: fbox(esc(original), kind), chip: viewLang(recId) !== me().lang
    ? `<div class="tr-chip orig">No ${esc(langName(viewLang(recId)))} translation for this field${backToMine(recId)}</div>` : "" };
  if (t.status === "pending")
    return { box: fbox(esc(original), kind), chip: `<div class="tr-chip pending"><span class="spinner"></span> Translating to ${esc(langName(t.target_lang))}…</div>` };
  if (t.outdated)   // the old translation no longer matches: show the new original, never the old translation
    return { box: fbox(esc(original), kind), chip: `<div class="tr-chip outdated">↻ Original was edited – the ${esc(langName(t.target_lang))} translation is outdated${backToMine(recId)}
      ${can("translate") && TS().master_enabled && TS().on_demand_enabled ? `<a href="#" data-upd="${esc(field)}">Translate updated text</a>` : ""}</div>` };
  if (t.status === "failed")
    return { box: fbox(esc(original), kind), chip: `<div class="tr-chip failed">⚠ Translation unavailable – original shown <span class="mono">${esc(t.error_code || "")}</span></div>` };
  if (t.status === "skipped")
    return { box: fbox(esc(original), kind), chip: `<div class="tr-chip skipped">Already in ${esc(langName(t.target_lang))} – no translation needed</div>` };
  const view = S.fieldView[key] || "tr";
  const src = (t.source_lang || "?").toUpperCase(), tgt = (t.target_lang || "?").toUpperCase();
  const who = t.direction === "on_demand" ? ` · ${esc(t.requested_by || "")}` : " · auto";
  const chip = view === "tr"
    ? `<div class="tr-chip done">🌐 <span class="lang">${src}→${tgt}</span> Machine translation${who}${backToMine(recId)} <a href="#" data-fv="${esc(key)}" data-v="orig">Show original</a></div>`
    : `<div class="tr-chip orig">Original <span class="lang plain">${src}</span> · <a href="#" data-fv="${esc(key)}" data-v="tr">Show translation (${tgt})</a></div>`;
  return { box: fbox(esc(view === "tr" ? t.translated_text : original), kind + (view === "tr" ? " tr-on" : "")), chip };
}

function trCard(t) {
  const isOut = t.direction === "outbound";
  // journal emails/notes: translated once is enough - no Re-translate; only a Retry when it failed
  const isJournal = String(t.parent_object || "").startsWith("Journal.");
  const meta = `
    <span class="field-name">${esc(t.parent_label)}</span>
    <span class="dir dir-${esc(t.direction)}">${esc(DIR_LABEL[t.direction] || t.direction)}</span>
    <span>By: <b>${esc(t.requested_by || "System")}</b></span>
    <span>Engine: <b>${esc(t.engine || "—")}</b></span>
    <span>Status: ${tstat(t.status)}</span>
    ${t.edited ? `<span class="chip-edit" title="The agent changed the machine translation before sending">✎ Edited by agent</span>` : ""}
    ${t.superseded ? `<span class="chip-old">Superseded</span>` : ""}
    ${t.outdated ? `<span class="chip-old" title="Summary/Description was edited after this translation">Outdated – original was edited</span>` : ""}
    <span>${esc(fmtDate(t.modified_on || t.created_on))}</span>
    ${t.job_id ? `<span class="mono" title="Async job id">job ${esc(t.job_id.slice(0, 8))}</span>` : ""}
    ${can("translate") && !isOut && !t.superseded && t.status !== "pending" && !(isJournal && t.status !== "failed")
      ? `<button class="act retr" data-retr="${esc(t.rec_id)}" ${S.busy[t.rec_id] ? "disabled" : ""} title="${isJournal ? "Translate again - the service failed last time" : "Translate again (ignores the saved result)"}">${S.busy[t.rec_id] ? '<span class="spinner"></span> Re-translating…' : isJournal ? "⟳ Retry translation" : "⟳ Re-translate"}</button>` : ""}`;
  let right;
  if (t.status === "pending") {
    right = `<div class="tr-state pending"><span class="spinner"></span> Translating…${t.job_id ? " (long text: async job)" : ""}</div>`;
  } else if (t.status === "failed") {
    right = isOut
      ? `<div class="tr-state failed"><b>⚠ Translation unavailable – the agent sent the original text</b><small>${esc(t.error_code || "")}</small></div>`
      : `<div class="tr-state failed"><b>⚠ Translation unavailable</b>
          <span>The original stays visible and the ticket was not changed. The agent can work in the original language.</span>
          <small>${esc(t.error_code || "")} ${esc(t.error_message || "")}</small></div>`;
  } else if (t.status === "skipped") {
    right = `<div class="tr-state skipped">No translation needed: ${esc(t.error_message || `text is already in ${langName(t.target_lang)}`)}.</div>`;
  } else {
    right = `<div class="txt">${esc(t.translated_text)}</div>`;
    if (isOut && t.edited && t.machine_text)
      right += `<details class="machine"><summary>Machine translation before the agent's edit</summary><div class="txt">${esc(t.machine_text)}</div></details>`;
  }
  const leftTitle = isOut ? `Agent's original ${langTag(t.source_lang || "?", true)}` : `Original ${langTag(t.source_lang || "?", true)}`;
  const leftText = isOut ? t.source_text : t.outdated && t.original_text == null ? "(earlier original text not stored)" : t.original_text;
  const rightTitle = isOut ? `Sent to requester ${langTag(t.sent_lang || t.target_lang)}` : `Translation ${langTag(t.target_lang)}`;
  return `<div class="tr-card ${t.superseded ? "old" : ""}">
    <div class="tr-meta">${meta}</div>
    <div class="tr-cols">
      <div class="tr-col"><h4>${leftTitle}</h4><div class="txt">${esc(leftText)}</div></div>
      <div class="tr-col translated"><h4>${rightTitle}</h4>${right}</div>
    </div></div>`;
}

/* -------------------------------------------------------------- record form */
const frow = (label, inner, req = false, cls = "") =>
  `<div class="frow ${cls}"><label>${esc(label)}${req ? '<i class="req">*</i>' : ""}</label><div class="fval">${inner}</div></div>`;
const fbox = (html, kind = "") => `<div class="fbox ${kind}">${html || "&nbsp;"}</div>`;

function journalCard(j, d, byParent) {
  const t = d.ticket;
  const email = j.kind === "email";
  const note = j.kind === "note";
  const notesOn = enabledFields(S.meta.display_names.journal_note).includes("NotesBody");
  const outgoing = email && (j.direction || "").toLowerCase() === "outgoing";
  const jt = current(byParent[j.rec_id] || []);
  const outTr = jt.find((x) => x.direction === "outbound");
  const mine = jt.filter((x) => x.direction !== "outbound" && x.target_lang === (S.viewLangJ[j.rec_id] || viewLang(t.rec_id)))[0];
  const sym = (s) => (s || "").replace(/\s+/g, " ").trim();
  const open = S.openJournal[j.rec_id];
  let extra = "";
  let bodyHtml = esc(j.body);
  let trOn = false;
  if ((outgoing || note) && outTr) {
    extra = `<div class="j-tr">${outTr.status === "done"
        ? `<span class="badge-out">🌐 translated ${esc((outTr.source_lang || "?").toUpperCase())} → ${esc((outTr.target_lang || "?").toUpperCase())}</span>`
        : `<span class="badge-out failed">⚠ translation unavailable – ${note ? "saved" : "sent"} in ${esc((outTr.sent_lang || "?").toUpperCase())}</span>`}
      ${outTr.edited ? `<span class="chip-edit">✎ edited by ${esc(outTr.requested_by || "agent")}</span>` : ""}
      <a href="#" data-oj="${esc(j.rec_id)}">${open ? "Hide original" : "View original"}</a></div>
      ${open ? `<div class="j-orig"><div class="muted">Agent's original (${esc((outTr.source_lang || "?").toUpperCase())}) · ${esc(outTr.requested_by || "")}</div>${esc(outTr.source_text || "")}</div>` : ""}`;
  } else if (mine && mine.status === "done") {
    // Same pattern as Summary/Description: the translation is shown, "Show original" switches back.
    const key = `${j.rec_id}:body`;
    const view = S.fieldView[key] || "tr";
    const src = esc((mine.source_lang || "?").toUpperCase()), tgt = esc(mine.target_lang.toUpperCase());
    const partial = mine.source_text && sym(mine.source_text) !== sym(j.body);
    const who = mine.direction === "on_demand" ? esc(mine.requested_by || "") : "auto";
    extra = view === "tr"
      ? `<div class="tr-chip done j-chip">🌐 <span class="lang">${src}→${tgt}</span> Machine translation · ${who}
          ${partial ? `<span class="muted">· new text only, quoted history not translated</span>` : ""}
          <a href="#" data-fv="${esc(key)}" data-v="orig">Show original</a></div>`
      : `<div class="tr-chip orig j-chip">Original <span class="lang plain">${src}</span> · <a href="#" data-fv="${esc(key)}" data-v="tr">Show translation (${tgt})</a></div>`;
    if (view === "tr") bodyHtml = esc(mine.translated_text);
    trOn = view === "tr";
  } else if (mine) {
    const label = mine.status === "pending" ? `<span class="spinner"></span> Translating…`
      : mine.status === "failed" ? `⚠ Translation unavailable – original shown <span class="mono">${esc(mine.error_code || "")}</span>` : "No translation needed";
    extra = `<div class="j-tr">${label}</div>`;
  } else if (email && !outgoing && sym(j.body) === sym(t.symptom) && current(byParent[t.rec_id] || []).length) {
    extra = `<div class="j-tr muted">Initial email – translated with the ${esc(d.display_name)} description above</div>`;
  }
  const acts = [];
  if (outgoing && j.send_status === "Failed" && can("email"))
    acts.push(`<button class="jact" data-retry="${esc(j.rec_id)}" ${S.busy[j.rec_id] ? "disabled" : ""} title="Resend the saved text (no new translation)">↻ Retry send</button>`);
  if (can("translate") && TS().on_demand_enabled && (!note || notesOn))
    acts.push(`<a class="jact" href="#/${email ? "email" : "note"}/${esc(j.rec_id)}" data-jopen="${esc(j.rec_id)}" title="${email ? "Open email" : "Open note"} · Translate">🌐</a>`);
  if (email && !outgoing && can("email")) {
    acts.push(`<button class="jact" data-mail="reply" data-j="${esc(j.rec_id)}" title="Reply">↩ Reply</button>`);
    acts.push(`<button class="jact" data-mail="reply_all" data-j="${esc(j.rec_id)}" title="Reply All">↩↩ Reply All</button>`);
    acts.push(`<button class="jact" data-mail="forward" data-j="${esc(j.rec_id)}" title="Forward">➦ Forward</button>`);
  }
  return `<div class="jcard ${esc(j.kind)} ${outgoing ? "outgoing" : ""}">
    <div class="j-ico">${email ? (outgoing ? "➤" : "✉") : "✎"}</div>
    <div class="j-main">
      <div class="j-head">
        <div class="j-acts">${acts.join("")}</div>
        ${email ? `<div>From <b>${esc(j.from_address || "")}</b> to <b>${esc(j.to_address || "")}</b>${j.cc_address ? ` · Cc ${esc(j.cc_address)}` : ""}</div>`
                : `<div>By <b>${esc(j.created_by || "")}</b></div>`}
        <div>On ${esc(fmtDate(j.created_on))}${outgoing ? ` · by ${esc(j.created_by || "")}` : ""}</div>
        <div>Category : ${email ? `${esc(j.direction || "")} Email` : `Note <span class="note-vis ${j.customer_visible ? "pub" : ""}">${j.customer_visible ? "Visible to customer" : "Internal"}</span>`}
          ${outgoing ? `<span class="send-st ${esc((j.send_status || "").toLowerCase())}">${esc(j.send_status || "")}</span>` : ""}</div>
      </div>
      ${extra}
      <div class="j-text ${trOn ? "tr-on" : ""}"><a class="j-subj" href="#/${email ? "email" : "note"}/${esc(j.rec_id)}" title="Open ${email ? "email" : "note"}"><b>${esc(j.subject)}</b></a>\n${bodyHtml}</div>
    </div></div>`;
}

async function renderRecord(obj, recId, tabName) {
  const o = OBJ[obj];
  S.section = { hash: o.list, title: o.title };
  S.recTab[recId] = tabName || S.recTab[recId] || "details";
  if (!S.lists[obj]) {
    try { S.lists[obj] = applySaved(obj, await api(`/api/ui/tickets/${obj}`)).map((r) => r.rec_id); } catch (_) { S.lists[obj] = []; }
  }

  async function load(force = false) {
    if (S.edit[recId] && !force) return;                 // no auto-refresh while the agent is typing
    const d = await api(`/api/ui/tickets/${obj}/${recId}`);
    if (S.edit[recId] && !force) return;                 // edit started while this request was running
    const key = JSON.stringify(d) + S.recTab[recId] + JSON.stringify(S.meta) + JSON.stringify(S.fieldView) + JSON.stringify(S.openJournal) + JSON.stringify(S.viewLang) + JSON.stringify(S.viewLangJ) + JSON.stringify(S.busy);
    if (!force && key === S.lastRender) return d;
    S.lastRender = key;
    const t = d.ticket;
    openRecordTab(o.rec + recId, `${o.single}: ${t.number}`);
    renderTabs();
    const scroll = $view.scrollTop;
    const c = d.customer || {};
    const trs = d.translations;
    const byParent = {};
    trs.forEach((x) => (byParent[x.parent_rec_id] = byParent[x.parent_rec_id] || []).push(x));
    const tab = S.recTab[recId];
    const ids = S.lists[obj] || [];
    const pos = ids.indexOf(recId);
    const ts = TS();
    const ed = S.edit[recId];
    const subj = ed ? editBox(recId, "subject") : fieldBox(t.rec_id, "Subject", t.subject, trs, "lookup");
    const desc = ed ? editBox(recId, "symptom") : fieldBox(t.rec_id, "Symptom", t.symptom, trs, "multi");
    const outdated = ed ? [] : outdatedFields(trs, recId);

    const visible = trs.filter((x) => !x.superseded);
    const superseded = trs.length - visible.length;
    const showOld = S.recTab[recId + ":old"];
    const translations = trs.length
      ? `<div class="info-box">Translations are separate <b>${esc(S.meta.display_names.translation)}</b> records linked to the original
           (ParentObject / ParentRecId / SourceField). <b>Originals are never modified.</b>
           ${trs.some((x) => x.status === "pending") ? `<span class="spinner"></span> auto-refreshing…` : ""}
           ${superseded ? `<a href="#" id="toggleOld" style="margin-left:8px">${showOld ? "Hide" : "Show"} superseded (${superseded})</a>` : ""}</div>
         ${(showOld ? trs : visible).map(trCard).join("")}`
      : `<div class="empty">No translations for this record.</div>`;

    // toolbar: role hides, settings disable (with the reason)
    const offB = ed ? "Save or cancel your changes first" : !ts.master_enabled ? "Translation master switch is OFF" : !ts.on_demand_enabled ? "On-demand translation is OFF (Translation Settings)" : "";
    const offC = !ts.master_enabled ? "Translation master switch is OFF" : !ts.outbound_enabled ? "Outbound translation is OFF (Translation Settings)" : "";
    const custName = t.customer_name || c.display_name || "";
    $view.innerHTML = `
      <div class="searchbar">
        <a class="saved-link" href="${o.list}">${esc(savedName(obj))} ▾</a>
        ${pos >= 0 ? `<span class="muted">(record ${pos + 1} of ${ids.length} search records)</span>` : ""}
        <button class="navbtn" data-go="-1" ${pos <= 0 ? "disabled" : ""} title="Previous record">‹</button>
        <button class="navbtn" data-go="1" ${pos < 0 || pos >= ids.length - 1 ? "disabled" : ""} title="Next record">›</button>
      </div>
      <div class="actbar">
        <a class="act" href="${o.list}">← To List View</a>
        ${can("edit_ticket") && !ed ? `<button class="act" id="recEdit" title="Edit the original Summary and Description">✎ Edit</button>` : ""}
        <button class="act save" id="recSave" ${ed ? "" : "disabled"}>💾 Save</button>
        ${ed ? `<button class="act" id="recCancel">✕ Cancel</button>` : ""}
        <button class="act" id="recRefresh">⟳ Refresh Form</button>
        ${can("translate") || can("reply_with_translation") || can("email") ? `<span class="sep"></span>` : ""}
        ${can("translate") ? `<button class="act" id="qaTranslate" ${offB ? `disabled title="${esc(offB)}"` : 'title="Quick action: Translate (Web Request → Web Service Connection)"'}>🌐 Translate</button>` : ""}
        ${can("translate") && outdated.length ? `<button class="act warn" id="qaUpdated" ${offB || S.busy[recId] ? "disabled" : ""} title="${esc(offB || "Quick action: translate the edited Summary / Description again")}">${S.busy[recId] ? '<span class="spinner"></span>' : "↻"} Translate updated text</button>` : ""}
        ${can("reply_with_translation") ? `<button class="act" id="qaReply" ${offC ? `disabled title="${esc(offC)}"` : 'title="Quick action: reply to the requester in their language"'}>↩ Reply with Translation</button>` : ""}
        ${can("email") ? `<div class="add-menu"><button class="act" id="addBtn">＋ Add ▾</button>
            <div class="dropdown" id="addMenu" hidden>
              <a href="#" id="addEmail">✉ Email</a>
              <a href="#" id="addNote">✎ Note</a>
            </div></div>` : ""}
      </div>
      <div class="rec-head">
        <div class="rec-ico">${o.ico}</div>
        <div class="rec-title">
          <h1>${esc(o.single)}: ${esc(t.number)} <span class="st">(${esc(t.status)})</span></h1>
          <span class="prio-pill">${esc(o.prioLabel)} ${esc(t.priority || "-")}</span>
        </div>
        <div class="rec-dates">Created ${esc(fmtDate(t.created_on))}<br>Modified ${esc(fmtDate(t.modified_on))}</div>
        <div class="rec-tr">${d.translation_summary.badge ? `<span class="lang">${esc(d.translation_summary.badge)}</span>` : ""} ${tstat(d.translation_summary.status)}</div>
      </div>
      <div class="cust">
        <div class="cust-av">${esc(initialsOf(custName))}</div>
        <div><div class="cust-n">${esc(custName)}</div><div class="cust-s">${esc(t.subject)}</div></div>
      </div>
      <div class="sect">Customer &amp; Ownership</div>
      <div class="form3">
        <div class="col">
          ${frow("Customer", `${fbox(esc(custName), "lookup")}<div class="sub">${esc(t.customer_email || c.email || "")}<br>${esc(c.department || c.company || "")}${c.type ? ` · ${esc(c.type)}` : ""}</div>`, true)}
          ${frow("Preferred Language", fbox(c.preferred_language ? langTag(c.preferred_language) + " " + esc(langName(c.preferred_language)) : '<span class="muted">not set</span>', "select"))}
          ${frow("Summary", subj.chip + subj.box, true)}
          ${frow("Description", desc.chip + desc.box, true)}
        </div>
        <div class="col">
          ${frow("Service", fbox(esc(t.service), "select"), true)}
          ${obj === "incident" ? frow("Category", fbox(esc(t.category), "select"), true) : ""}
          ${frow(o.prioLabel, `<span class="prio-pill">${esc(t.priority || "-")}</span>`)}
        </div>
        <div class="col">
          ${frow("Status", fbox(esc(t.status), "select"), true)}
          ${frow("Team", fbox(esc(t.owner_team), "select"), true)}
          ${frow("Owner", fbox(esc(t.owner || ""), "select"))}
          ${frow("Source", fbox(esc(t.source), "select"))}
        </div>
      </div>
      <div class="btabs" id="rtabs">
        <div class="btab ${tab === "details" ? "active" : ""}" data-tab="details">Details</div>
        <div class="btab ${tab === "translations" ? "active" : ""}" data-tab="translations">Translations (${visible.length}) ${visible.length ? tstat(d.translation_summary.status) : ""}</div>
      </div>
      <div class="tabpanel">${tab === "translations" ? translations
        : `<div class="journal"><div class="j-title">Activity History · Journal <span class="muted">(${d.journal.length})</span></div>
            ${d.journal.length ? d.journal.map((j) => journalCard(j, d, byParent)).join("") : `<div class="empty">No journal entries.</div>`}</div>`}</div>`;
    $view.scrollTop = scroll;

    document.getElementById("recRefresh").onclick = () => load(true);
    $view.querySelectorAll("[data-go]").forEach((b) => b.onclick = () => {
      const next = ids[pos + parseInt(b.dataset.go, 10)];
      if (next) location.hash = o.rec + next;
    });
    $view.querySelectorAll("[data-tab]").forEach((el) => el.onclick = (e) => {
      e.preventDefault();
      S.recTab[recId] = el.dataset.tab;
      load(true);
    });
    $view.querySelectorAll("[data-fv]").forEach((a) => a.onclick = (e) => {
      e.preventDefault(); S.fieldView[a.dataset.fv] = a.dataset.v; load(true);
    });
    $view.querySelectorAll("[data-vl]").forEach((a) => a.onclick = (e) => {
      e.preventDefault(); delete S.viewLang[a.dataset.vl]; load(true);
    });
    $view.querySelectorAll("[data-oj]").forEach((a) => a.onclick = (e) => {
      e.preventDefault();
      const id = a.dataset.oj;
      S.openJournal[id] = S.openJournal[id] === undefined ? !a.textContent.startsWith("Hide") : !S.openJournal[id];
      load(true);
    });
    const old = document.getElementById("toggleOld");
    if (old) old.onclick = (e) => { e.preventDefault(); S.recTab[recId + ":old"] = !showOld; load(true); };
    const by = (id) => document.getElementById(id);
    if (by("recEdit")) by("recEdit").onclick = () => {
      S.edit[recId] = { subject: t.subject || "", symptom: t.symptom || "", base: { subject: t.subject || "", symptom: t.symptom || "" } };
      load(true);
    };
    if (by("recCancel")) by("recCancel").onclick = () => { delete S.edit[recId]; load(true); };
    $view.querySelectorAll("[data-ed]").forEach((i) => i.oninput = () => { S.edit[recId][i.dataset.ed] = i.value; });
    by("recSave").onclick = () => saveEdit(obj, recId, load);
    if (by("qaUpdated")) by("qaUpdated").onclick = () => translateUpdated(obj, recId, outdated, load);
    $view.querySelectorAll("[data-upd]").forEach((a) => a.onclick = (e) => {
      e.preventDefault(); translateUpdated(obj, recId, [a.dataset.upd], load);
    });
    const qaT = document.getElementById("qaTranslate");
    if (qaT) qaT.onclick = () => openTranslateDialog(obj, d, null, load);
    $view.querySelectorAll("[data-retr]").forEach((b) => b.onclick = () => retranslate(obj, d, trs.find((x) => x.rec_id === b.dataset.retr), load));
    $view.querySelectorAll("[data-retry]").forEach((b) => b.onclick = async () => {
      const jid = b.dataset.retry;
      if (S.busy[jid]) return;
      S.busy[jid] = true; load(true);
      try {
        const r = await api(`/api/email/retry/${obj}/${recId}/${jid}`, { method: "POST" });
        toast(r.send_status === "Sent" ? "Email sent (saved text, no new translation)" : `Delivery failed again: ${r.smtp_error || "SMTP error"}`, r.send_status !== "Sent", 7000);
      } catch (err) { toast(err.message, true); }
      finally { delete S.busy[jid]; load(true); }
    });
    const qaR = document.getElementById("qaReply");
    if (qaR) qaR.onclick = () => openEmailForm(obj, d, { quickAction: true, onDone: load });
    $view.querySelectorAll("[data-mail]").forEach((b) => b.onclick = () =>
      openEmailForm(obj, d, { mode: b.dataset.mail, journal: b.dataset.j, onDone: load }));
    const addBtn = document.getElementById("addBtn");
    if (addBtn) {
      const menu = document.getElementById("addMenu");
      addBtn.onclick = (e) => { e.stopPropagation(); menu.hidden = !menu.hidden; };
      document.addEventListener("click", () => { menu.hidden = true; }, { once: true });
      document.getElementById("addEmail").onclick = (e) => { e.preventDefault(); menu.hidden = true; openEmailForm(obj, d, { mode: "new", onDone: load }); };
      document.getElementById("addNote").onclick = (e) => { e.preventDefault(); menu.hidden = true; openEmailForm(obj, d, { kind: "note", onDone: load }); };
    }
    return d;
  }
  await load(true);
  every(2000, () => load().catch(() => {}));
}

/* ---------------------------------------- edit Summary / Description + translate updated text */
async function saveEdit(obj, recId, reload) {
  const e = S.edit[recId];
  if (!e || e.saving) return;
  const body = {};
  ["subject", "symptom"].forEach((k) => { if (e[k] !== e.base[k]) body[k] = e[k]; });   // only what this agent changed
  if (!Object.keys(body).length) { delete S.edit[recId]; toast("No changes to save"); return reload(true); }
  e.saving = true;
  try {
    const r = await api(`/api/ui/tickets/${obj}/${recId}`, { method: "PATCH", body });
    delete S.edit[recId];
    ["Subject", "Symptom"].forEach((f) => delete S.fieldView[`${recId}:${f}`]);
    const label = { Subject: "Summary", Symptom: "Description" };
    toast(r.retranslate.length ? `Saved – translating the updated ${r.retranslate.map((f) => label[f] || f).join(" and ")}…` : "Saved");
    await new Promise((ok) => setTimeout(ok, 300));       // let the on-update workflow create its pending record
    reload(true);
  } catch (err) { e.saving = false; toast(err.message, true, 6000); }
}

async function translateUpdated(obj, recId, fields, reload) {
  if (S.busy[recId] || !fields.length) return;            // double click: one request only
  const lang = viewLang(recId);
  S.busy[recId] = true;
  reload(true);
  try {
    const r = await api(`/api/actions/translate/${obj}/${recId}`, { method: "POST", body: {
      target_lang: lang, fields: fields.map((field) => ({ obj, rec_id: recId, field })) } });
    fields.forEach((f) => { S.fieldView[`${recId}:${f}`] = "tr"; });
    if (r.status === "failed") toast(`Translation service unavailable – original shown (${r.error_code || "error"})`, true, 6000);
    else if (r.status === "disabled") toast(r.message, true);
    else toast(r.status === "pending" ? "Long text – translating in the background…" : `Updated text translated to ${langName(lang)}`);
  } catch (err) { toast(err.message, true); }
  finally { delete S.busy[recId]; reload(true); }
}

/* ------------------------------------- New Incident / New Service Request (agent form) */
/* One form for both ticket types. Source = Phone, no Journal.Email. The agent may type in any
   language: the on-create workflow translates in the background, saving never waits for it. */
async function openNewTicketForm(obj) {
  const o = OBJ[obj];
  let f;
  try { f = await api(`/api/ui/ticket-form/${obj}`); } catch (err) { return toast(err.message, true, 6000); }
  const ts = TS();
  const types = [...new Set(f.customers.map((p) => p.type))];
  const custOpts = types.map((type) => `<optgroup label="${esc(type)}">${f.customers.filter((p) => p.type === type).map((p) =>
    `<option value="${esc(p.rec_id)}">${esc(p.display_name)} · ${esc(p.email || "")}</option>`).join("")}</optgroup>`).join("");
  const list = (id, vals) => `<datalist id="${id}">${(vals || []).map((v) => `<option value="${esc(v)}">`).join("")}</datalist>`;
  const opt = (id, key, label) => `<div class="dlg-row"><label for="${id}">${esc(label)}</label><div>
      <input class="inp" id="${id}" list="${id}List" maxlength="100" value="${esc(f.defaults[key] || "")}" placeholder="${esc(f.defaults[key] || "")}">
      ${list(id + "List", f.suggestions[key])}</div></div>`;
  const req = (id, label, input, key) => `<div class="dlg-row ${key === "symptom" ? "top" : ""}"><label for="${id}">${esc(label)}<i class="req">*</i></label>
      <div>${input}<div class="nt-err" data-err="${key}" hidden></div></div></div>`;
  const hint = ts.master_enabled
    ? `Type in any language. Summary and Description are translated to ${esc(langName(ts.service_desk_language))} in the background after saving.`
    : "Type in any language. Translation is switched off (Translation Settings).";
  const body = `<div class="nt-form">
    ${req("ntCustomer", "Customer", `<select class="inp" id="ntCustomer"><option value="">– Select an Employee or Contact –</option>${custOpts}</select>
      <div class="sub muted" id="ntCustInfo"></div>`, "customer")}
    ${req("ntSubject", "Summary", `<input class="inp" id="ntSubject" maxlength="500">`, "subject")}
    ${req("ntSymptom", "Description", `<textarea class="inp" id="ntSymptom" rows="7" maxlength="32000"></textarea>`, "symptom")}
    ${opt("ntService", "service", "Service")}
    ${opt("ntPriority", "priority", o.prioLabel)}
    ${opt("ntTeam", "owner_team", "Team")}
    <div class="dlg-row"><label></label><div class="muted">${hint}<br>Source = ${esc(f.source)} (no email was received).</div></div>
    <div id="ntMsg"></div></div>`;
  const m = openModal({ title: `＋ New ${esc(o.single)}`, body,
    footer: `<span class="muted"><i class="req">*</i> required</span><button class="btn" id="ntCancel">Cancel</button><button class="btn primary" id="ntSave">💾 Save</button>` });
  const $ = (id) => m.el.querySelector("#" + id);
  const inputs = { customer: "ntCustomer", subject: "ntSubject", symptom: "ntSymptom" };
  const showErr = (key, msg) => {
    const el = m.el.querySelector(`[data-err="${key}"]`);
    el.textContent = msg || "";
    el.hidden = !msg;
    $(inputs[key]).classList.toggle("invalid", !!msg);
  };
  Object.entries(inputs).forEach(([key, id]) => $(id).addEventListener("input", () => showErr(key, "")));
  $("ntCustomer").onchange = () => {
    showErr("customer", "");
    const p = f.customers.find((x) => x.rec_id === $("ntCustomer").value);
    $("ntCustInfo").innerHTML = p ? `${esc(p.type)} · Preferred language ${p.preferred_language
      ? langTag(p.preferred_language) + " " + esc(langName(p.preferred_language)) : "not set"}` : "";
  };
  $("ntCancel").onclick = m.close;
  $("ntCustomer").focus();
  let saving = false;
  $("ntSave").onclick = async () => {
    if (saving) return;                                    // double click: one ticket only
    const v = { customer_rec_id: $("ntCustomer").value, subject: $("ntSubject").value.trim(), symptom: $("ntSymptom").value.trim(),
      service: $("ntService").value.trim(), priority: $("ntPriority").value.trim(), owner_team: $("ntTeam").value.trim() };
    const missing = { customer: !v.customer_rec_id && "Select the customer.", subject: !v.subject && "Enter a summary.",
      symptom: !v.symptom && "Enter a description." };
    Object.entries(missing).forEach(([key, msg]) => showErr(key, msg));
    const first = Object.keys(missing).find((key) => missing[key]);
    if (first) {
      $("ntMsg").innerHTML = `<div class="warn-box">Fill in the required fields marked <i class="req">*</i>.</div>`;
      return $(inputs[first]).focus();
    }
    saving = true;
    $("ntSave").disabled = true;
    $("ntSave").innerHTML = `<span class="spinner"></span> Saving…`;
    $("ntMsg").innerHTML = "";
    try {
      const r = await api(`/api/ui/tickets/${obj}`, { method: "POST", body: v });
      m.close();
      toast(r.translate ? `${r.label} #${r.number} created – translating in the background…` : `${r.label} #${r.number} created`);
      location.hash = o.rec + r.rec_id;
    } catch (err) {                                        // the form stays open with everything the agent typed
      saving = false;
      $("ntSave").disabled = false;
      $("ntSave").innerHTML = "💾 Save";
      $("ntMsg").innerHTML = `<div class="warn-box"><b>Not saved.</b> ${esc(err.message)}<br>Your text is kept: correct it and click Save again.</div>`;
    }
  };
}

/* ------------------------------------------------- Flow B: Translate dialog */
function enabledFields(display) { return (TS().enabled_objects_fields || {})[display] || []; }

function openTranslateDialog(obj, d, journal, reload) {
  const t = d.ticket;
  const ts = TS();
  const dn = S.meta.display_names;
  const langs = ts.allowed_languages && ts.allowed_languages.length ? ts.allowed_languages : S.meta.languages;
  const def = langs.includes(me().lang) ? me().lang : ts.service_desk_language;
  const opts = [
    { obj, rec_id: t.rec_id, field: "Subject", label: "Summary (Subject)", text: t.subject, display: dn[obj] },
    { obj, rec_id: t.rec_id, field: "Symptom", label: "Description (Symptom)", text: t.symptom, display: dn[obj] },
  ];
  if (journal) {
    const jobj = journal.kind === "email" ? "journal_email" : "journal_note";
    opts.push({ obj: jobj, rec_id: journal.rec_id, field: journal.kind === "email" ? "EmailBody" : "NotesBody",
      label: `Selected ${journal.kind === "email" ? "email" : "note"}: “${(journal.subject || "").slice(0, 60)}” (${fmtDate(journal.created_on)})`,
      text: journal.body, display: dn[jobj], selected: true });
  }
  // Optional: every note on the record (unticked by default; hidden when Journal.Notes is not enabled).
  const notes = !journal && enabledFields(dn.journal_note).includes("NotesBody")
    ? d.journal.filter((j) => j.kind === "note" && (j.body || "").trim()) : [];
  const noteOpts = notes.map((j) => ({ obj: "journal_note", rec_id: j.rec_id, field: "NotesBody", text: j.body, display: dn.journal_note }));
  // Optional: individual emails (collapsed, all unticked; hidden when Journal.Email is not enabled).
  const sym = (x) => (x || "").replace(/\s+/g, " ").trim();
  const emails = !journal && enabledFields(dn.journal_email).includes("EmailBody")
    ? d.journal.filter((j) => j.kind === "email" && (j.body || "").trim()) : [];
  const emailOpts = emails.map((j) => ({ obj: "journal_email", rec_id: j.rec_id, field: "EmailBody", text: j.body,
    display: dn.journal_email, j, initial: sym(j.body) === sym(t.symptom),
    incoming: (j.direction || "").toLowerCase() === "incoming" }));
  const body = `
    <div class="dlg-row"><label>Target language</label><div><select class="inp" id="tdLang" style="width:240px">${langOptions(langs, def)}</select>
      <span class="muted" style="margin-left:8px">default: your language (${esc(me().lang.toUpperCase())})</span></div></div>
    <div class="dlg-row top"><label>Fields to translate</label><div id="tdFields">
      ${opts.map((f, i) => {
        const on = enabledFields(f.display).includes(f.field);
        const checked = on && f.text && (journal ? f.selected : true);
        return `<label class="chk ${on ? "" : "off"}"><input type="checkbox" data-i="${i}" ${checked ? "checked" : ""} ${on && f.text ? "" : "disabled"}>
          ${esc(f.label)} <span class="muted">${f.text ? `${f.text.length} chars` : "empty"}</span>
          ${on ? "" : `<span class="muted">– not enabled in Translation Settings</span>`}</label>`;
      }).join("")}
      ${notes.length ? `<label class="chk"><input type="checkbox" id="tdNotes"> Notes <span class="muted">(${notes.length} on this record)</span></label>` : ""}
      ${emailOpts.length ? `<details class="td-emails" id="tdEmails"><summary>Emails (${emailOpts.length}) <span class="muted">optional</span></summary>
        <div class="td-em-bar"><a href="#" id="tdAllIn">Select all incoming</a> <span class="muted">· the email that created the ticket is skipped (same as Description)</span></div>
        ${emailOpts.map((e, i) => `<label class="chk em-row"><input type="checkbox" class="tdEm" data-e="${i}">
          <span class="em-dir" title="${esc(e.j.direction || "")}">${e.incoming ? "✉" : "➤"}</span>
          <span class="mono em-date">${esc(fmtDate(e.j.created_on))}</span>
          <span class="em-from">${esc(e.j.from_address || "")}</span>
          <span class="em-subj">${esc((e.j.subject || "").slice(0, 60))}</span>
          <span class="muted">${e.text.length} chars</span>
          ${e.initial ? `<span class="muted">· same as Description</span>` : ""}
          <span class="em-has" data-has="${i}"></span></label>`).join("")}
      </details>` : ""}
    </div></div>
    <div class="dlg-row"><label></label><div id="tdCache" class="muted"></div></div>
    <div class="dlg-row"><label></label><label class="chk"><input type="checkbox" id="tdForce"> Re-translate (ignore saved translations)</label></div>
    <div id="tdMsg"></div>`;
  const m = openModal({ title: "🌐 Translate", body,
    footer: `<button class="btn" id="tdCancel">Cancel</button><button class="btn primary" id="tdGo">Translate</button>` });
  const $ = (id) => m.el.querySelector("#" + id);
  const sel = () => [...m.el.querySelectorAll("#tdFields input[data-i]:checked")].map((c) => opts[+c.dataset.i])
    .concat($("tdNotes") && $("tdNotes").checked ? noteOpts : [])
    .concat([...m.el.querySelectorAll(".tdEm:checked")].map((c) => emailOpts[+c.dataset.e]));
  const cacheHint = () => {
    const lang = $("tdLang").value;
    const hits = sel().filter((f) => current(d.translations).some((x) => x.parent_rec_id === f.rec_id && x.source_field === f.field
      && x.target_lang === lang && x.status === "done" && !x.outdated));
    m.el.querySelectorAll("[data-has]").forEach((b) => {           // badge: translation in this language exists
      const e = emailOpts[+b.dataset.has];
      const has = current(d.translations).some((x) => x.parent_rec_id === e.rec_id && x.target_lang === lang && x.status === "done");
      b.innerHTML = has ? `<span class="em-badge">✓ ${esc(lang.toUpperCase())} exists</span>` : "";
    });
    $("tdCache").innerHTML = hits.length && TS().cache_enabled
      ? `♻ ${hits.length} of ${sel().length} field(s) already translated to ${esc(lang.toUpperCase())} – reused without calling the service (unless Re-translate).`
      : "";
  };
  m.el.querySelectorAll("#tdFields input, #tdLang").forEach((x) => x.onchange = cacheHint);
  if ($("tdAllIn")) $("tdAllIn").onclick = (e) => {
    e.preventDefault();
    m.el.querySelectorAll(".tdEm").forEach((c) => { const o = emailOpts[+c.dataset.e]; c.checked = o.incoming && !o.initial; });
    cacheHint();
  };
  cacheHint();
  $("tdCancel").onclick = m.close;
  $("tdGo").onclick = async () => {
    if ($("tdGo").disabled) return;                       // double click: one request only
    const fields = sel();
    if (!fields.length) return toast("Pick at least one field", true);
    const lang = $("tdLang").value;
    $("tdGo").disabled = true;
    $("tdMsg").innerHTML = `<p><span class="spinner"></span> Translating ${fields.length} field(s) to ${esc(langName(lang))}…</p>`;
    try {
      const r = await api(`/api/actions/translate/${obj}/${t.rec_id}`, { method: "POST", body: {
        target_lang: lang, force: $("tdForce").checked,
        fields: fields.map((f) => ({ obj: f.obj, rec_id: f.rec_id, field: f.field })) } });
      fields.forEach((f) => {
        S.fieldView[`${f.rec_id}:${f.field}`] = "tr";
        if (f.obj !== obj) {                         // an email / note: shown in that language on its own card only
          S.openJournal[f.rec_id] = true;
          if (lang === me().lang) delete S.viewLangJ[f.rec_id]; else S.viewLangJ[f.rec_id] = lang;
        }
      });
      if (fields.some((f) => f.obj === obj)) {       // Summary/Description switch only when they were translated
        if (lang === me().lang) delete S.viewLang[t.rec_id]; else S.viewLang[t.rec_id] = lang;
      }
      m.close();
      if (r.status === "failed") toast(`Translation service unavailable – original shown (${r.error_code || "error"})`, true, 6000);
      else if (r.status === "pending") toast("Long text – translating in the background (async job). The field shows “Translating…”.");
      else if (r.status === "disabled") toast(r.message, true);
      else toast(`Translated to ${langName(lang)}${r.reused ? ` · ${r.reused} reused from saved translations` : ""}`);
      reload(true);
    } catch (err) {
      $("tdGo").disabled = false;
      $("tdMsg").innerHTML = `<div class="warn-box">${esc(err.message)}</div>`;
    }
  };
}

async function retranslate(obj, d, tr, reload) {
  if (!tr || S.busy[tr.rec_id]) return;            // a second click while running does nothing
  const key = displayToKey(tr.parent_object);
  if (!key) return toast("Unknown object " + tr.parent_object, true);
  S.busy[tr.rec_id] = true;
  reload(true);
  try {
    const r = await api(`/api/actions/translate/${obj}/${d.ticket.rec_id}`, { method: "POST", body: {
      target_lang: tr.target_lang, force: true, fields: [{ obj: key, rec_id: tr.parent_rec_id, field: tr.source_field }] } });
    toast(r.status === "failed" ? `Translation service unavailable – previous result kept as Superseded (${r.error_code || ""})`
      : r.status === "pending" ? "Re-translating in the background…" : "Re-translated – the previous result is marked Superseded", r.status === "failed");
  } catch (err) { toast(err.message, true); }
  finally { delete S.busy[tr.rec_id]; reload(true); }
}


/* ----------------------------------------- Journal.Email / Journal.Notes record view */
/* In the ITSM tool an Activity History entry is its own record: the agent opens it and runs
   quick actions from its toolbar. Read-only fields + its Translations; nothing is ever added
   to the journal by translating. */
async function renderJournalRecord(kind, jid) {
  const email = kind === "email";
  async function parentDetail(p) { return api(`/api/ui/tickets/${p.obj}/${p.rec_id}`); }

  async function load(force = false) {
    const r = await api(`/api/ui/journal/${kind}/${jid}`);
    const p = r.parent;
    const o = OBJ[p.obj] || OBJ.incident;
    S.section = { hash: o.list, title: o.title };
    const key = JSON.stringify(r) + JSON.stringify(S.meta) + JSON.stringify(S.busy);
    if (!force && key === S.lastRender) return r;
    S.lastRender = key;
    const j = r.record;
    const out = email && (j.direction || "").toLowerCase() === "outgoing";
    openRecordTab(`#/${kind}/${jid}`, `${email ? "Email" : "Note"}: ${(j.subject || "").slice(0, 32)}`);
    renderTabs();
    const ts = TS();
    const dn = S.meta.display_names;
    const fieldOn = enabledFields(email ? dn.journal_email : dn.journal_note).includes(email ? "EmailBody" : "NotesBody");
    const offB = !ts.master_enabled ? "Translation master switch is OFF" : !ts.on_demand_enabled ? "On-demand translation is OFF (Translation Settings)"
      : !fieldOn ? `${email ? "Journal.Email" : "Journal.Notes"} is not enabled for translation (Translation Settings)` : "";
    const offC = !ts.master_enabled ? "Translation master switch is OFF" : !ts.outbound_enabled ? "Outbound translation is OFF (Translation Settings)" : "";
    const trs = r.translations;
    const parentLink = `<a href="${o.rec}${esc(p.rec_id)}">${esc(o.single)} #${esc(p.number)}</a> <span class="muted">${esc(p.subject || "")}</span>`;
    const scroll = $view.scrollTop;
    $view.innerHTML = `
      <div class="actbar">
        <a class="act" href="${o.rec}${esc(p.rec_id)}">← Back to ${esc(o.single)} #${esc(p.number)}</a>
        <button class="act save" disabled>💾 Save</button>
        ${can("translate") ? `<button class="act" id="jrTranslate" ${offB ? `disabled title="${esc(offB)}"` : 'title="Quick action: Translate this entry"'}>🌐 Translate</button>` : ""}
        ${email && can("reply_with_translation") ? `<button class="act" id="jrReply" ${offC ? `disabled title="${esc(offC)}"` : 'title="Quick action: reply in the requester\'s language"'}>↩ Reply with Translation</button>` : ""}
        <button class="act" id="jrRefresh">⟳ Refresh</button>
      </div>
      <div class="rec-head">
        <div class="rec-ico">${email ? (out ? "➤" : "✉") : "✎"}</div>
        <div class="rec-title"><h1>${email ? "Email" : "Note"}: ${esc(j.subject || "")}</h1>
          ${email ? `<span class="pill status-${out ? "active" : "logged"}">${esc(j.direction || "")} Email</span>`
                  : `<span class="note-vis ${j.customer_visible ? "pub" : ""}">${j.customer_visible ? "Visible to customer" : "Internal"}</span>`}
          ${out && j.send_status ? `<span class="send-st ${esc((j.send_status || "").toLowerCase())}">${esc(j.send_status)}</span>` : ""}</div>
        <div class="rec-dates">${email ? "Sent on" : "Created"} ${esc(fmtDate(j.created_on))}<br>by ${esc(j.created_by || "")}</div>
      </div>
      <div class="sect">${email ? "Email" : "Note"} · ${esc(r.display_name)} <span class="muted" style="font-weight:400;text-transform:none">read-only</span></div>
      <div class="form3 jr-form">
        <div class="col">
          ${email ? frow("From", fbox(esc(j.from_address || ""))) + frow("To", fbox(esc(j.to_address || ""))) + frow("Cc", fbox(esc(j.cc_address || "")))
                  : frow("Created by", fbox(esc(j.created_by || ""))) + frow("Visibility", fbox(j.customer_visible ? "Visible to customer" : "Internal"))}
          ${frow(email ? "Sent on" : "Created on", fbox(esc(fmtDate(j.created_on))))}
        </div>
        <div class="col">
          ${frow("Category", fbox(email ? `${esc(j.direction || "")} Email` : "Note"))}
          ${frow("Parent", fbox(parentLink))}
        </div>
      </div>
      <div class="jr-body">
        ${frow("Subject", fbox(esc(j.subject || "")))}
        ${frow("Body", fbox(esc(j.body || ""), "multi jr-text"))}
      </div>
      <div class="btabs"><div class="btab active">Translations (${trs.length})</div></div>
      <div class="tabpanel">${trs.length ? `<div class="info-box">Translations of this ${email ? "email" : "note"} are separate
          <b>${esc(S.meta.display_names.translation)}</b> records (ParentObject = ${esc(r.display_name)}). The original is never modified.
          ${trs.some((x) => x.status === "pending") ? `<span class="spinner"></span> auto-refreshing…` : ""}</div>${trs.map(trCard).join("")}`
        : `<div class="empty">No translations for this ${email ? "email" : "note"} yet. Use 🌐 Translate.</div>`}</div>`;
    $view.scrollTop = scroll;
    document.getElementById("jrRefresh").onclick = () => load(true);
    const tb = document.getElementById("jrTranslate");
    if (tb) tb.onclick = async () => {
      const d = await parentDetail(p);
      openTranslateDialog(p.obj, d, d.journal.find((x) => x.rec_id === jid), load);
    };
    const rb = document.getElementById("jrReply");
    if (rb) rb.onclick = async () => openEmailForm(p.obj, await parentDetail(p), { mode: "reply", journal: jid, onDone: load });
    $view.querySelectorAll("[data-retr]").forEach((b) => b.onclick = async () =>
      retranslate(p.obj, await parentDetail(p), trs.find((x) => x.rec_id === b.dataset.retr), load));
    return r;
  }
  await load(true);
  every(2000, () => load().catch(() => {}));
}
