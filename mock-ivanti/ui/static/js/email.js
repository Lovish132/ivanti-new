/* Email form (Reply / Reply All / Forward / Add > Email) with "Translate before sending" (Flow C).
   Like the ITSM email form: nothing is sent until Save (= Send).
   kind: "note" turns the same form into Add > Note (Journal.Notes): Internal / Visible to customer;
   only customer-visible notes offer "Translate before saving" with the same preview, edit,
   back-translate, disclaimer and fail-safe as emails. Internal notes are never translated. */

async function openEmailForm(obj, d, { mode = "reply", journal = null, quickAction = false, kind = "email", onDone = () => {} } = {}) {
  const t = d.ticket;
  const isNote = kind === "note";
  let draft;
  try {
    draft = isNote
      ? await api(`/api/notes/draft/${obj}/${t.rec_id}`)
      : quickAction
      ? await api(`/api/actions/reply-with-translation/${obj}/${t.rec_id}`, { method: "POST" })
      : await api(`/api/email/draft/${obj}/${t.rec_id}?mode=${encodeURIComponent(mode)}${journal ? `&journal=${encodeURIComponent(journal)}` : ""}`);
  } catch (err) { return toast(err.message, true); }
  if (isNote) Object.assign(draft, { mode: "note", body: "", translate_default: false,
    outbound_disabled_reason: draft.translation_available ? null : draft.translation_unavailable_reason });

  const cfg = draft.settings;
  const canTr = can("reply_with_translation") && !draft.outbound_disabled_reason;
  const noteExtra = isNote ? { log_object: "journal_note" } : {};
  const word = isNote ? { save: "Save note", saving: "Saving…", before: "Translate before saving", orig: "Save the note untranslated" }
                      : { save: "Save (Send)", saving: "Sending…", before: "Translate before sending", orig: "Send original text" };
  const langs = cfg.allowed_languages && cfg.allowed_languages.length ? cfg.allowed_languages : S.meta.languages;
  const title = { reply: "Reply", reply_all: "Reply All", forward: "Forward", new: "New Email", note: "Add Note" }[draft.mode] || "Email";
  const st = { preview: null, previewFor: "", pending: false, jobTimer: null, back: null };

  const body = `
    <div class="mail-form">
      ${isNote ? `
      <div class="mf-row"><label>Visibility</label><div class="vis-row">
        <label class="chk"><input type="radio" name="mVis" value="internal" checked> Internal <span class="muted">(service desk only)</span></label>
        <label class="chk"><input type="radio" name="mVis" value="customer"> Visible to customer</label></div></div>` : `
      <div class="mf-row"><label>From</label><input class="inp" value="${esc(draft.from)}" readonly></div>
      <div class="mf-row"><label>To<i class="req">*</i></label><input class="inp" id="mTo" value="${esc(draft.to)}"></div>
      <div class="mf-row"><label>Cc</label><input class="inp" id="mCc" value="${esc(draft.cc)}"></div>
      <div class="mf-row"><label>Subject<i class="req">*</i></label><input class="inp" id="mSubj" value="${esc(draft.subject)}"></div>`}
      <div class="mf-row top"><label>${isNote ? "Body" : "Message"}<i class="req">*</i></label><div>
        <div class="rte-bar">
          <button type="button" data-cmd="bold" title="Bold"><b>B</b></button>
          <button type="button" data-cmd="italic" title="Italic"><i>I</i></button>
          <button type="button" data-cmd="underline" title="Underline"><u>U</u></button>
          <button type="button" data-cmd="insertUnorderedList" title="Bulleted list">• ≡</button>
          <span class="muted rte-note">${canTr ? `Write in your language (${esc(me().lang.toUpperCase())}). Formatting is kept for untranslated emails; translated emails keep paragraphs and line breaks.` : ""}</span>
        </div>
        <div class="rte" id="mBody" contenteditable="true">${esc(draft.body).replace(/\n/g, "<br>")}</div>
        ${isNote ? "" : `<a class="attach disabled" title="Not part of this demo">📎 Add Attachment</a>`}
      </div></div>
      ${canTr ? `
      <div class="tr-box" id="mTrBox" ${isNote ? "hidden" : ""}>
        <div class="tr-line">
          <label class="chk"><input type="checkbox" id="mTr" ${draft.translate_default ? "checked" : ""}> <b>${word.before}</b></label>
          <span class="tr-target">Target language
            <select class="inp" id="mLang">${langOptions(langs, draft.target_lang)}</select>
            <span class="reason" id="mReason">${esc(draft.target_reason)}</span></span>
        </div>
        <div class="tr-opts" id="mOpts">
          <label class="chk"><input type="checkbox" id="mOrig" ${cfg.include_original ? "checked" : ""}> Include my original text</label>
          <select class="inp small" id="mPos"><option value="below" ${cfg.include_original_position === "below" ? "selected" : ""}>below the translation</option>
            <option value="above" ${cfg.include_original_position === "above" ? "selected" : ""}>above the translation</option></select>
          <label class="chk"><input type="checkbox" id="mDisc" ${cfg.add_disclaimer ? "checked" : ""}> Add machine-translation disclaimer</label>
          <span class="muted" id="mDiscText"></span>
        </div>
        <div class="tr-actions">
          <button class="btn" id="mPrev">▶ Preview translation</button>
          <span id="mState" class="muted"></span>
        </div>
        <div id="mPreview"></div>
      </div>` : (draft.outbound_disabled_reason && can("reply_with_translation")
        ? `<div class="muted" id="mTrOff" style="margin-top:8px" ${isNote ? "hidden" : ""}>Translation not available: ${esc(draft.outbound_disabled_reason)}</div>` : "")}
    </div>`;
  const m = openModal({ title: `${isNote ? "✎" : "✉"} ${title} · ${esc(OBJ[obj].single)} ${esc(t.number)}`, body, wide: true,
    footer: `<span class="muted" id="mFoot"></span><button class="btn" id="mCancel">Cancel</button><button class="btn primary" id="mSend">💾 ${word.save}</button>`,
    onClose: () => clearInterval(st.jobTimer) });
  const $ = (id) => m.el.querySelector("#" + id);
  const text = () => $("mBody").innerText.replace(/ /g, " ").replace(/\n{3,}/g, "\n\n").trim();
  const visible = () => !isNote || (m.el.querySelector("input[name=mVis]:checked") || {}).value === "customer";
  const trOn = () => canTr && visible() && $("mTr") && $("mTr").checked;
  const target = () => ($("mLang") ? $("mLang").value : draft.target_lang);

  m.el.querySelectorAll("[data-cmd]").forEach((b) => b.onclick = () => { document.execCommand(b.dataset.cmd); $("mBody").focus(); });

  function refresh() {
    if (canTr) {
      const on = trOn();
      $("mOpts").style.opacity = on ? 1 : .45;
      $("mPrev").disabled = !on || st.pending;
      $("mLang").disabled = !on;
      const disc = (cfg.disclaimer_texts || {})[target()] || (cfg.disclaimer_texts || {}).en || "";
      $("mDiscText").textContent = disc ? `“${disc}”` : "";
      if (on && target() === me().lang) $("mState").innerHTML = `<span class="warn-t">The target language is your own language – nothing to translate.</span>`;
    }
    let reason = "";
    if (trOn()) {
      if (st.pending) reason = "Translating… Send is disabled until it is done.";
      else if (!st.preview && cfg.preview_required) reason = "Preview the translation before sending (required).";
      else if (st.preview && st.previewFor !== text() + "|" + target()) reason = "Message or language changed since the preview – preview again.";
    }
    $("mSend").disabled = !!reason;
    $("mFoot").textContent = reason;
  }
  $("mBody").addEventListener("input", refresh);
  m.el.querySelectorAll("input[name=mVis]").forEach((r) => r.onchange = () => {   // notes: translation only for customer-visible
    if ($("mTrBox")) $("mTrBox").hidden = !visible();
    if ($("mTrOff")) $("mTrOff").hidden = !visible();
    refresh();
  });
  if (canTr) {
    $("mTr").onchange = refresh;
    $("mLang").onchange = () => { $("mReason").textContent = target() === draft.target_lang ? draft.target_reason : "changed by you"; refresh(); };
    $("mPrev").onclick = () => runPreview();
  }
  $("mCancel").onclick = m.close;

  /* ---------- preview (sync or async job) */
  async function runPreview(force = false) {
    const msg = text();
    if (!msg) return toast("Write the message first", true);
    const lang = target();
    st.pending = true; st.preview = null; st.back = null; clearInterval(st.jobTimer);
    $("mState").innerHTML = `<span class="spinner"></span> Translating to ${esc(langName(lang))}…`;
    $("mPreview").innerHTML = "";
    refresh();
    const r = await apiRaw(`/api/email/preview/${obj}/${t.rec_id}`, { method: "POST", body: { text: msg, target_lang: lang, force: !!force, ...noteExtra } });
    if (r.status === 503) return translationUnavailable(r.data);
    if (r.status >= 400) { st.pending = false; $("mState").innerHTML = `<span class="bad-t">${esc(errText(r.data, r.status))}</span>`; return refresh(); }
    if (r.data.status === "pending") {
      $("mState").innerHTML = `<span class="spinner"></span> Long text (${msg.length} chars) – async job ${esc(r.data.job_id.slice(0, 8))} running… <a href="#" id="mSendOrig">${word.orig} instead</a>`;
      $("mSendOrig").onclick = (e) => { e.preventDefault(); clearInterval(st.jobTimer); send({ sendOriginal: true, errorCode: "AGENT_SKIPPED_ASYNC" }); };
      st.jobTimer = setInterval(async () => {
        if (st.polling) return;                    // previous status check still running: skip this tick
        st.polling = true;
        let j;
        try { j = await apiRaw(`/api/email/preview/${obj}/${t.rec_id}/job/${r.data.job_id}`); }
        finally { st.polling = false; }
        if (!st.jobTimer) return;
        if (j.status === 503) { clearInterval(st.jobTimer); return translationUnavailable(j.data); }
        if (j.data && j.data.status === "done") { clearInterval(st.jobTimer); st.jobTimer = null; showPreview(j.data, msg, lang); }
      }, 1500);
      return;
    }
    showPreview(r.data, msg, lang);
  }

  function showPreview(res, msg, lang) {
    st.pending = false;
    st.preview = res;
    st.previewFor = msg + "|" + lang;
    const editable = cfg.allow_edit_translation;
    $("mState").innerHTML = `✓ ${esc((res.source_lang || "?").toUpperCase())} → ${esc(lang.toUpperCase())} via ${esc(res.engine)} in ${esc(res.latency_ms)} ms
      ${res.pii_masked ? ` · ${esc(res.pii_masked)} personal value(s) masked` : ""}`;
    $("mPreview").innerHTML = `
      <div class="split">
        <div class="sp-col"><h4>Your original ${langTag(res.source_lang || me().lang, true)} <span class="muted">read-only</span></h4>
          <div class="sp-text">${esc(msg)}</div></div>
        <div class="sp-col"><h4>Translation ${langTag(lang)} <span class="muted">${editable ? "you can edit the wording" : "editing disabled in Translation Settings"}</span></h4>
          <textarea class="sp-edit" id="mTrText" ${editable ? "" : "readonly"}>${esc(res.translated_text)}</textarea>
          <div class="sp-acts">
            <button class="btn" id="mBack">⇄ Back-translate to ${esc((res.source_lang || me().lang).toUpperCase())}</button>
            <button class="btn" id="mRetr">⟳ Re-translate</button>
            <span class="chip-edit" id="mEdited" hidden>✎ edited</span>
          </div>
          <div id="mBackOut"></div>
        </div>
      </div>`;
    $("mTrText").oninput = () => { $("mEdited").hidden = $("mTrText").value.trim() === res.translated_text.trim(); };
    $("mRetr").onclick = () => { if (!st.pending) runPreview(true); };   // Re-translate: skip the cache
    $("mBack").onclick = async () => {
      if ($("mBack").disabled) return;                                    // double click: one call
      $("mBack").disabled = true;
      $("mBackOut").innerHTML = `<p><span class="spinner"></span> Back-translating…</p>`;
      const b = await apiRaw(`/api/email/back-translate/${obj}/${t.rec_id}`, { method: "POST",
        body: { text: $("mTrText").value, from_lang: lang, to_lang: res.source_lang || me().lang, ...noteExtra } });
      if ($("mBack")) $("mBack").disabled = false;
      $("mBackOut").innerHTML = b.status >= 400
        ? `<div class="warn-box">Back-translation unavailable: ${esc(errText(b.data, b.status))}</div>`
        : `<div class="back"><div class="muted">Back-translation (${esc((res.source_lang || "").toUpperCase())}) – check the meaning, it is not sent</div>${esc(b.data.translated_text)}</div>`;
    };
    refresh();
  }

  async function translationUnavailable(data) {
    st.pending = false; clearInterval(st.jobTimer);
    const code = (data && data.detail && data.detail.code) || "UNAVAILABLE";
    $("mState").innerHTML = `<span class="bad-t">⚠ Translation unavailable (${esc(code)})</span>`;
    refresh();
    const choice = await choiceDialog("⚠ Translation unavailable",
      `<p>The translation service could not be reached (<span class="mono">${esc(errText(data, 503))}</span>).</p>
       <p>${isNote ? `You can save the note untranslated in your language (${esc(me().lang.toUpperCase())}), or cancel and try again later.`
                   : `You can send your original text (${esc(me().lang.toUpperCase())}) without translation, or cancel and try again later.`}
       Both choices are logged.</p>`,
      [{ label: "Cancel", value: "cancel" }, { label: word.orig, value: "send", primary: true }]);
    if (choice === "send") return send({ sendOriginal: true, errorCode: code });
    await apiRaw(`/api/email/cancel/${obj}/${t.rec_id}`, { method: "POST", body: { error_code: code } });
    toast(isNote ? "Not saved. The note form stays open." : "Not sent. The email form stays open.");
  }

  /* ---------- Save = Send */
  async function send({ sendOriginal = false, errorCode = null } = {}) {
    const msg = text();
    const payload = isNote
      ? { body: msg, customer_visible: visible(), translate: trOn(), send_original: sendOriginal, error_code: errorCode }
      : { to: $("mTo").value.trim(), cc: $("mCc").value.trim() || null, subject: $("mSubj").value.trim(), body: msg,
          translate: trOn(), send_original: sendOriginal, error_code: errorCode,
          reply_to_journal: ["reply", "reply_all"].includes(draft.mode) ? draft.journal_rec_id : null };
    if (isNote ? !msg : (!payload.to || !payload.subject || !msg)) return toast(isNote ? "The note is empty" : "To, Subject and Message are required", true);
    if (trOn() && !sendOriginal) {
      if (!st.preview) {                                  // preview not required: translate now, then send
        $("mState").innerHTML = `<span class="spinner"></span> Translating before sending…`;
        const r = await apiRaw(`/api/email/preview/${obj}/${t.rec_id}`, { method: "POST", body: { text: msg, target_lang: target(), ...noteExtra } });
        if (r.status === 503) return translationUnavailable(r.data);
        if (r.status >= 400) return toast(errText(r.data, r.status), true);
        if (r.data.status === "pending") return toast("Long text – use Preview translation and wait for the async job", true);
        st.preview = r.data; st.previewFor = msg + "|" + target();
      }
      const final = $("mTrText") ? $("mTrText").value : st.preview.translated_text;
      Object.assign(payload, { translated_text: final, machine_text: st.preview.translated_text, target_lang: target(),
        source_lang: st.preview.source_lang, engine: st.preview.engine,
        include_original: $("mOrig").checked, include_original_position: $("mPos").value, add_disclaimer: $("mDisc").checked });
    } else if (trOn()) {
      Object.assign(payload, { target_lang: target(), source_lang: me().lang });
    }
    $("mSend").disabled = true;
    $("mFoot").textContent = word.saving;
    const r = await apiRaw(isNote ? `/api/notes/${obj}/${t.rec_id}` : `/api/email/send/${obj}/${t.rec_id}`, { method: "POST", body: payload });
    if (r.status >= 400) { $("mSend").disabled = false; $("mFoot").textContent = ""; return toast(errText(r.data, r.status), true, 6000); }
    m.close();
    const res = r.data;
    if (isNote) {
      toast(res.saved_untranslated ? "Translation unavailable – the note was saved untranslated"
        : res.same_language ? `✓ Note added as written – it is already in ${langName(res.sent_lang)}, no translation needed`
        : res.translated ? `✓ Note added – translated to ${langName(res.sent_lang)} for the customer (your original is kept)`
          : `✓ Note added (${res.customer_visible ? "visible to customer" : "internal"})`,
        res.saved_untranslated, res.saved_untranslated ? 7000 : 3500);
      return onDone(true);
    }
    if (res.send_status === "Sent")
      toast(res.same_language ? `Email sent as written – it is already in ${langName(res.sent_lang)}, no translation needed`
        : res.translated ? `Email sent in ${langName(res.sent_lang)}${res.edited ? " (translation edited by you)" : ""}` : "Email sent (original text)");
    else toast(`Email saved to the journal, but delivery failed: ${res.smtp_error || "SMTP error"}`, true, 8000);
    onDone(true);
  }
  $("mSend").onclick = () => send();
  refresh();
  $("mBody").focus();
}
