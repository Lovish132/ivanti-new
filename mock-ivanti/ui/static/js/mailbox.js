/* Requester mailbox simulator: compose + send, then watch the Email Listener live. */
const el = (id) => document.getElementById(id);
let SAMPLES = [];
let SD_ADDRESS = "";         // service desk address: default recipient (new email -> Incident)
let sentCount = 0;
let pollTimer = null;
let replyTo = null;          // Message-ID of the email being answered (In-Reply-To)

async function init() {
  const [people, sm] = await Promise.all([api("/api/ui/people"), api("/api/ui/mailbox/samples")]);
  SAMPLES = sm.samples;
  SD_ADDRESS = sm.service_desk_address;
  el("to").value = SD_ADDRESS;
  el("toList").innerHTML = `<option value="${esc(SD_ADDRESS)}">New email creates an Incident</option>`
    + (sm.service_request_address ? `<option value="${esc(sm.service_request_address)}">New email creates a Service Request</option>` : "");
  el("from").innerHTML = people.map((p) =>
    `<option value="${esc(p.email)}">${esc(p.display_name)} &lt;${esc(p.email)}&gt; · ${esc(p.type)} · ${esc((p.preferred_language || "?").toUpperCase())}</option>`).join("")
    + `<option value="unknown.person@example.org">Unknown Sender &lt;unknown.person@example.org&gt; (not in ITSM)</option>`;
  el("samples").innerHTML = SAMPLES.map((s) =>
    `<div class="sample" data-id="${esc(s.id)}"><div class="s-label">${esc(s.label)}</div><div class="s-from">${esc(s.from)}</div></div>`).join("");
  el("samples").querySelectorAll(".sample").forEach((d) => d.onclick = () => loadSample(d.dataset.id));
  loadSample(SAMPLES[0] && SAMPLES[0].id);
}

function loadSample(id) {
  replyTo = null;
  const s = SAMPLES.find((x) => x.id === id);
  if (!s) return;
  document.querySelectorAll(".sample").forEach((d) => d.classList.toggle("sel", d.dataset.id === id));
  el("from").value = s.from;
  el("to").value = s.to || SD_ADDRESS;
  el("subject").value = s.subject;
  el("body").value = s.body;
  el("draftInfo").textContent = `Draft loaded: ${s.label} (${s.body.length} chars)`;
}

el("newMail").onclick = el("discard").onclick = () => {
  replyTo = null;
  el("to").value = SD_ADDRESS;
  el("subject").value = ""; el("body").value = ""; el("draftInfo").textContent = "";
  document.querySelectorAll(".sample").forEach((d) => d.classList.remove("sel"));
};

el("send").onclick = async () => {
  const mail = { from_address: el("from").value, to_address: el("to").value.trim(),
                 subject: el("subject").value.trim(), body: el("body").value,
                 in_reply_to: replyTo, references: replyTo };
  if (!mail.subject || !mail.body.trim()) return toast("Subject and body are required", true);
  el("send").disabled = true;
  el("steps").innerHTML = "";
  el("outcome").innerHTML = "";
  try {
    const { trace_id } = await api("/api/ui/mailbox/send", { method: "POST", body: mail });
    sentCount += 1;
    el("sentCount").textContent = sentCount;
    el("sent").insertAdjacentHTML("afterbegin",
      `<div class="sent-item">📤 <b>${esc(mail.subject)}</b><span>to ${esc(mail.to_address)}</span><span style="margin-left:auto">${new Date().toLocaleTimeString()}</span></div>`);
    toast("Email sent to the service desk mailbox");
    watch(trace_id);
  } catch (err) {
    toast(err.message, true);
  } finally {
    el("send").disabled = false;
  }
};

function watch(traceId) {
  clearInterval(pollTimer);
  let after = 0;
  let idleTicks = 0;
  let outcomeShown = false;
  const started = Date.now();
  const shown = new Set();      // each log line once, even if two polls return it
  let busy = false;             // never two polls at the same time (slow machine)
  pollTimer = setInterval(async () => {
    if (busy) return;
    busy = true;
    let r;
    try { r = await api(`/api/ui/trace/${traceId}?after=${after}`); } finally { busy = false; }
    r.entries.forEach((e) => {
      after = Math.max(after, e.id);
      if (shown.has(e.id)) return;
      shown.add(e.id);
      el("steps").insertAdjacentHTML("beforeend",
        `<li class="${esc(e.level)}"><span class="stage">${esc(e.stage)}</span>${esc(e.message)}</li>`);
    });
    idleTicks = r.entries.length ? 0 : idleTicks + 1;
    if (r.result && !outcomeShown) {
      outcomeShown = true;
      const res = r.result;
      const label = res.ticket_label || "Incident";
      el("outcome").innerHTML = res.status === "processed"
        ? `<div class="outcome">✓ ${res.created ? "New" : "Existing"} <b>${esc(label)} #${esc(res.incident_number)}</b>.
             Translation continues in the background.<br>
             <a href="console.html#/${esc(res.ticket_obj || "incident")}/${esc(res.incident_rec_id)}" target="itsmconsole">Open ${esc(label)} #${esc(res.incident_number)} in the console ↗</a></div>`
        : `<div class="outcome bad">✕ Email ${esc(res.status)}. See the log above.</div>`;
    }
    // stop once the workflow has gone quiet (or after 3 minutes)
    if ((r.result && idleTicks > 12) || Date.now() - started > 180000) clearInterval(pollTimer);
  }, 500);
}

init().catch((err) => toast("Could not load mailbox: " + err.message, true));

/* ---------------------------------------------------------------- Inbox (Flow C replies) */
const QUICK_REPLY = {
  de: "Vielen Dank, der Laptop startet wieder.\nDas Problem ist gelöst.",
  fr: "Merci, le problème est résolu.",
  it: "Grazie, il portatile si avvia di nuovo.",
};
const QUOTE_INTRO = { de: "Am", fr: "Le", it: "Il giorno" };
const QUOTE_WROTE = { de: "schrieb:", fr: "a écrit :", it: "ha scritto:" };
const seenMail = new Set(JSON.parse(localStorage.getItem("mbSeen") || "[]"));
let inboxRows = [];

function showFolder(f) {
  el("inboxPane").hidden = f !== "inbox";
  el("composePane").hidden = f === "inbox";
  document.querySelectorAll(".folder").forEach((d) => d.classList.toggle("sel", d.dataset.f === f && (f === "inbox" ? d.id === "fInbox" : d.id === "fDrafts")));
  if (f === "inbox") loadInbox();
}
document.querySelectorAll(".folder").forEach((d) => d.onclick = () => showFolder(d.dataset.f));
el("inboxRefresh").onclick = () => loadInbox();
el("from").addEventListener("change", () => { if (!el("inboxPane").hidden) loadInbox(); else countInbox(); });

async function countInbox() {
  try {
    inboxRows = await api(`/api/ui/mailbox/inbox?address=${encodeURIComponent(el("from").value)}`);
    const unread = inboxRows.filter((r) => !seenMail.has(r.rec_id)).length;
    el("inboxCount").textContent = unread ? `${unread} new` : inboxRows.length;
  } catch (_) { /* ignore */ }
}

async function loadInbox() {
  await countInbox();
  el("inboxWho").textContent = `· ${el("from").selectedOptions[0] ? el("from").selectedOptions[0].textContent : ""}`;
  el("inList").innerHTML = inboxRows.length ? inboxRows.map((r) => `
    <div class="in-item ${seenMail.has(r.rec_id) ? "" : "unread"}" data-id="${esc(r.rec_id)}">
      <span class="in-from">${esc(r.from_address)}</span><span class="muted">${esc(fmtDate(r.created_on))}</span>
      <span class="in-subj">${esc(r.subject)}</span></div>`).join("")
    : `<div class="muted" style="padding:12px">No mail yet. When an agent replies to this requester in the console, it appears here (and in Mailpit).</div>`;
  el("inList").querySelectorAll(".in-item").forEach((d) => d.onclick = () => openMail(d.dataset.id));
  if (inboxRows.length && !el("inRead").dataset.id) openMail(inboxRows[0].rec_id);
}

function openMail(id) {
  const r = inboxRows.find((x) => x.rec_id === id);
  if (!r) return;
  seenMail.add(id);
  localStorage.setItem("mbSeen", JSON.stringify([...seenMail]));
  el("inRead").dataset.id = id;
  document.querySelectorAll(".in-item").forEach((d) => d.classList.toggle("sel", d.dataset.id === id));
  el("inRead").innerHTML = `<h2>${esc(r.subject)}</h2>
    <div class="in-meta">From <b>${esc(r.from_address)}</b> · to ${esc(r.to_address)}${r.cc_address ? ` · cc ${esc(r.cc_address)}` : ""} · ${esc(fmtDate(r.created_on))}</div>
    <div class="in-acts"><button class="btn primary" id="replyBtn">↩ Reply</button></div>
    <div class="in-body">${esc(r.body)}</div>`;
  el("replyBtn").onclick = () => {
    const p = el("from").selectedOptions[0];
    const lang = ((p && p.textContent.match(/· (\w\w)$/)) || [])[1];
    el("to").value = SD_ADDRESS;
    el("subject").value = /^re:/i.test(r.subject) ? r.subject : "RE: " + r.subject;
    // like a mail client: new text on top, the agent's message quoted below, In-Reply-To set
    const lc = (lang || "").toLowerCase();
    const quoted = (r.body || "").split("\n").map((l) => "> " + l).join("\n");
    const intro = `${QUOTE_INTRO[lc] || "On"} ${fmtDate(r.created_on)} ${r.from_address} ${QUOTE_WROTE[lc] || "wrote:"}`;
    el("body").value = (QUICK_REPLY[lc] || "") + "\n\n" + intro + "\n" + quoted;
    replyTo = r.message_id || null;
    el("draftInfo").textContent = "Reply: In-Reply-To and the ticket reference in the subject link it to the same ticket; only your new text is translated.";
    document.querySelectorAll(".sample").forEach((d) => d.classList.remove("sel"));
    showFolder("compose");
    el("body").focus();
  };
  countInbox();
}
setInterval(countInbox, 5000);
setTimeout(countInbox, 800);
