/* ITSM Demo Console (Mock) - shell: state, header (user switcher, demo switch), workspace tabs, router.
   Pages live in record.js (list + record form + Translate dialog), email.js (email form, Flow C)
   and admin.js (Configure pages). No build step. */
const $view = document.getElementById("view");
const S = {
  meta: null,
  timers: [],
  section: { hash: "#/incidents", title: "Incidents" },
  recordTabs: [],          // [{hash, title}]
  recTab: {},              // recId -> active bottom tab
  fieldView: {},           // "<recId>:<field>" -> "tr" | "orig"   (inline Show original / Show translation)
  openJournal: {},         // journal RecId -> true when its translation / original is expanded
  busy: {},                // RecId -> true while a Re-translate / Retry send is running (button disabled)
  edit: {},                // ticket RecId -> { subject, symptom, base } while Summary/Description are being edited
  viewLang: {},
  viewLangJ: {},           // journal RecId -> language last requested for that email / note (its card only)            // ticket RecId -> language last requested in the Translate dialog (inline view)
  search: "",
  seen: { incident: null, servicereq: null },
  lists: {},               // obj -> rec ids of the last list view (record X of N)
  saved: { incident: "open", servicereq: "open" },
  wscEnv: null,
  ivEnv: null,
  engineSel: null,
  lastRender: "",
  logFilter: {},
};
const CLOSED = /^(resolved|closed|cancel)/i;
const OBJ = {
  incident: { title: "Incidents", single: "Incident", list: "#/incidents", rec: "#/incident/", prioLabel: "Priority", ico: "⚠" },
  servicereq: { title: "Service Requests", single: "Service Request", list: "#/servicereqs", rec: "#/servicereq/", prioLabel: "Urgency", ico: "🛒" },
};

function clearTimers() { S.timers.forEach(clearInterval); S.timers = []; }
function every(ms, fn) { S.timers.push(setInterval(fn, ms)); }
const me = () => (S.meta && S.meta.user) || { permissions: [], roles: [], lang: "en", name: "" };
const can = (perm) => me().permissions.includes(perm);
const TS = () => (S.meta && S.meta.translation) || {};
const roleLabel = (u) => (u.roles.includes("Service Desk Analyst") ? "Analyst" : "") +
  (u.roles.includes("Admin") ? (u.roles.includes("Service Desk Analyst") ? " + Admin" : "Admin") : "") ||
  (u.roles.includes("Self-Service") ? "Self-Service" : "no role");
const initialsOf = (n) => (n || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
const displayToKey = (display) => {
  const dn = (S.meta && S.meta.display_names) || {};
  return Object.keys(dn).find((k) => dn[k] === display);
};

/* ------------------------------------------------------------------ top bar */
async function loadMeta() {
  S.meta = await api("/api/ui/meta");
  const m = S.meta;
  const u = m.user;
  document.getElementById("envPill").textContent = `${roleLabel(u)} · ${u.lang.toUpperCase()} · ${m.active_env} · tenant ${m.ivanti_mode}`;
  document.getElementById("avatar").textContent = initialsOf(u.name);
  const sel = document.getElementById("userSel");
  sel.innerHTML = m.users.map((x) => `<option value="${esc(x.rec_id)}" ${x.rec_id === u.rec_id ? "selected" : ""}>
      ${esc(x.name)} · ${esc(roleLabel(x))} (${esc(x.lang.toUpperCase())})</option>`).join("");
  document.getElementById("demoDown").checked = m.simulate_service_down;
  document.getElementById("demoSwitch").classList.toggle("on", m.simulate_service_down);
  document.getElementById("configure").hidden = !u.permissions.includes("configure");
  const mp = document.getElementById("mailpitLink");
  mp.hidden = !m.mailpit_url;
  if (m.mailpit_url) mp.href = m.mailpit_url;
}
document.getElementById("demoDown").addEventListener("change", async (e) => {
  try {
    await api("/api/admin/demo", { method: "PUT", body: { simulate_service_down: e.target.checked } });
    toast(e.target.checked ? "Translation service is now DOWN (simulated): every flow takes the fail-safe path"
                           : "Translation service restored", e.target.checked);
    await loadMeta();
  } catch (err) { toast(err.message, true); }
});
document.getElementById("userSel").addEventListener("change", async (e) => {
  try {
    const u = await api("/api/ui/session", { method: "POST", body: { rec_id: e.target.value } });
    toast(`Logged in as ${u.name} (${u.lang.toUpperCase()})`);
    S.edit = {};
    S.viewLang = {};
    S.viewLangJ = {};
    await loadMeta();
    const adminPage = /^#\/(admin|integrations|settings)/.test(location.hash);
    if (adminPage && !can("configure")) location.hash = "#/incidents"; else route();
  } catch (err) { toast(err.message, true); }
});

/* ------------------------------------------------------------ workspace tabs */
function renderTabs() {
  const cur = location.hash || "#/incidents";
  const tabs = [{ hash: S.section.hash, title: S.section.title, fixed: true }, ...S.recordTabs];
  document.getElementById("wstabs").innerHTML = tabs.map((t) =>
    `<div class="wstab ${t.hash === cur || (!t.fixed && cur.startsWith(t.hash + "/")) || (t.fixed && cur.startsWith(t.hash)) ? "active" : ""}" data-h="${esc(t.hash)}">
       ${esc(t.title)}${t.fixed ? "" : ` <span class="x" data-close="${esc(t.hash)}">✕</span>`}</div>`).join("");
}
document.getElementById("wstabs").addEventListener("click", (e) => {
  const close = e.target.closest("[data-close]");
  if (close) {
    S.recordTabs = S.recordTabs.filter((t) => t.hash !== close.dataset.close);
    if (location.hash.startsWith(close.dataset.close)) location.hash = S.section.hash; else renderTabs();
    return;
  }
  const tab = e.target.closest(".wstab");
  if (tab) location.hash = tab.dataset.h;
});
function openRecordTab(hash, title) {
  const t = S.recordTabs.find((x) => x.hash === hash);
  if (t) t.title = title; else S.recordTabs.push({ hash, title });
  if (S.recordTabs.length > 6) S.recordTabs.shift();
}

/* ------------------------------------------------------------------- router */
const ADMIN_PAGES = {
  settings: ["Translation Settings", () => renderSettings()],
  people: ["People & languages", () => renderPeople()],
  "quick-actions": ["Quick Actions", () => renderQuickActions()],
  workflows: ["Workflows", () => renderWorkflows()],
  log: ["Translation Log", () => renderTranslationLog()],
};

async function route() {
  clearTimers();
  S.lastRender = "";
  let hash = location.hash || "#/incidents";
  if (hash === "#/settings") hash = "#/admin/settings";
  const [, page, a, b] = hash.split("/");
  const objOfPage = { incidents: "incident", incident: "incident", servicereqs: "servicereq", servicereq: "servicereq" }[page || "incidents"];
  document.querySelectorAll("#menu a").forEach((el) => el.classList.toggle("active", el.dataset.nav === objOfPage));
  try {
    if ((page === "admin" || page === "integrations") && !can("configure")) {
      $view.innerHTML = `<div class="warn-box" style="margin-top:12px"><b>Configure is for the Admin role.</b>
        ${esc(me().name)} has: ${esc(me().roles.join(", ") || "no role")}. Switch user in the header ("Logged in as").</div>`;
      return;
    }
    if (page === "incidents" || !page) { S.section = { hash: "#/incidents", title: "Incidents" }; renderTabs(); await renderList("incident"); }
    else if (page === "servicereqs") { S.section = { hash: "#/servicereqs", title: "Service Requests" }; renderTabs(); await renderList("servicereq"); }
    else if (page === "incident" && a) await renderRecord("incident", a, b);
    else if (page === "servicereq" && a) await renderRecord("servicereq", a, b);
    else if ((page === "email" || page === "note") && a) await renderJournalRecord(page, a);
    else if (page === "admin" && ADMIN_PAGES[a]) {
      S.section = { hash: `#/admin/${a}`, title: ADMIN_PAGES[a][0] }; renderTabs(); await ADMIN_PAGES[a][1]();
    }
    else if (page === "integrations") { S.section = { hash: "#/integrations/" + (a || "engine"), title: "Integrations" }; renderTabs(); await renderIntegrations(a || "engine"); }
    else location.hash = "#/incidents";
  } catch (err) {
    $view.innerHTML = `<div class="warn-box" style="margin-top:12px"><b>Could not load this page.</b><br>${esc(err.message)}</div>
      <p class="muted">If the tenant connection is in real mode, check Configure → Integrations → ITSM tenant connection.</p>`;
  }
}
window.addEventListener("hashchange", route);
