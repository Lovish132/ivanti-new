/* Shared helpers for the console and mailbox pages. */
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty */ }
  if (!res.ok && !opts.allowError) {
    const msg = (data && (data.detail || data.message)) || `HTTP ${res.status}`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return opts.allowError ? { status: res.status, data } : data;
}

function toast(msg, isErr = false, ms = 3500) {
  const el = document.createElement("div");
  el.className = "toast" + (isErr ? " err" : "");
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), ms);
}

function fmtDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return iso;
  return d.toLocaleString(undefined, { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function statusPill(s) {
  const k = (s || "").toLowerCase();
  const cls = k.startsWith("logged") || k === "submitted" ? "logged" : k.startsWith("active") ? "active"
    : k.startsWith("waiting") ? "waiting" : k.startsWith("resolved") ? "resolved" : k.startsWith("closed") ? "closed" : "other";
  return `<span class="pill status-${cls}">${esc(s || "-")}</span>`;
}

function prio(p) {
  const n = String(p || "").match(/\d/);
  return `<span class="prio ${n ? "p" + n[0] : ""}">${esc(p || "-")}</span>`;
}

const T_ICON = { outdated: "↻", done: "✓", failed: "!", pending: "…", skipped: "–" };
const T_LABEL = { outdated: "Outdated", done: "Translated", failed: "Failed", pending: "Translating…", skipped: "Not needed" };
function tstat(status) {
  if (!status) return `<span class="tstat none">—</span>`;
  return `<span class="tstat ${esc(status)}" title="Translation status: ${esc(status)}"><span class="dot">${T_ICON[status] || "?"}</span>${esc(T_LABEL[status] || status)}</span>`;
}

const langTag = (l, plain = false) => (l ? `<span class="lang${plain ? " plain" : ""}">${esc(String(l).toUpperCase())}</span>` : "");

/* ---------------------------------------------------------------- languages */
const LANG_NAMES = { en: "English", de: "German", fr: "French", it: "Italian", es: "Spanish", nl: "Dutch",
  pt: "Portuguese", pl: "Polish", sv: "Swedish", da: "Danish", fi: "Finnish" };
const langName = (l) => LANG_NAMES[(l || "").toLowerCase()] || (l || "?").toUpperCase();
function langOptions(langs, selected) {
  return langs.map((l) => `<option value="${esc(l)}" ${l === selected ? "selected" : ""}>${esc(l.toUpperCase())} · ${esc(langName(l))}</option>`).join("");
}

/* -------------------------------------------------------------------- modal */
/* openModal({title, body, footer, wide}) -> {el, close}. body/footer are HTML strings. */
function openModal({ title, body, footer = "", wide = false, onClose = null }) {
  const wrap = document.createElement("div");
  wrap.className = "modal-back";
  wrap.innerHTML = `<div class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true">
      <div class="modal-h"><span>${title}</span><button class="modal-x" title="Close">✕</button></div>
      <div class="modal-b">${body}</div>
      ${footer ? `<div class="modal-f">${footer}</div>` : ""}
    </div>`;
  document.body.appendChild(wrap);
  const close = () => { wrap.remove(); document.removeEventListener("keydown", onKey); if (onClose) onClose(); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  wrap.querySelector(".modal-x").onclick = close;
  return { el: wrap.querySelector(".modal"), close };
}

/* Small confirm-style dialog with custom buttons. Resolves with the clicked button's value. */
function choiceDialog(title, html, buttons) {
  return new Promise((resolve) => {
    const m = openModal({ title, body: html,
      footer: buttons.map((b) => `<button class="btn ${b.primary ? "primary" : ""}" data-v="${esc(b.value)}">${esc(b.label)}</button>`).join(""),
      onClose: () => resolve(null) });
    m.el.querySelectorAll("[data-v]").forEach((btn) => btn.onclick = () => { const v = btn.dataset.v; m.close(); resolve(v); });
  });
}

/* api() variant that returns {status, data} for 503 "translation unavailable" handling */
async function apiRaw(path, opts = {}) { return api(path, { ...opts, allowError: true }); }
const errText = (data, status) => {
  const d = data && data.detail;
  if (d && typeof d === "object") return `${d.code || ""}: ${d.message || ""}`;
  return (d || (data && data.message) || `HTTP ${status}`);
};
