/* Start the console once every page module is loaded. */
(async () => {
  try { await loadMeta(); } catch (err) { toast("Could not load console metadata: " + err.message, true); }
  route();
  setInterval(() => loadMeta().catch(() => {}), 10000);
})();
