// One browser-local record per project and template. Re-read before writing so
// an open tab doesn't routinely replace another tab's newer snapshots.
function projectHistory(project, initial) {
  const byId = id => document.getElementById(id);
  const button = byId("btnHistory"), dialog = byId("historyDialog");
  const auto = byId("historyAuto"), versions = byId("historyVersions");
  const preview = byId("historyPreview"), restore = byId("historyRestore");
  const status = byId("historyStatus");
  let key, timer, pending, entries = [], writeFailed = false;

  function read() {
    const raw = localStorage.getItem(key);
    if (raw === null) return {auto:false, entries:[]};
    const data = JSON.parse(raw);
    if (typeof data.auto !== "boolean" || !Array.isArray(data.entries) ||
        !data.entries.every(e => typeof e?.source === "string" && Number.isFinite(e.time)))
      throw Error("Invalid history");
    return data;
  }

  function showVersion() {
    const item = entries[versions.selectedIndex];
    preview.value = item?.source ?? "";
    restore.disabled = !item || item.source === editor.value;
  }

  function refresh(message = "") {
    try {
      const data = read();
      entries = data.entries;
      auto.checked = data.auto;
      const different = entries.length && entries[0].source !== editor.value;
      button.textContent = different ? "Recover draft" : data.auto ? "History · Auto" : "History";
      versions.replaceChildren(...entries.map((e,i) =>
        new Option((i === 0 ? "Latest · " : "") + new Date(e.time).toLocaleString() +
          " · " + e.source.length + " chars", i)));
      versions.disabled = !entries.length;
      showVersion();
      if (writeFailed) return failed();
      status.textContent = message || (entries.length ? "Choose a snapshot to preview." : "No snapshots yet.");
    } catch {
      entries = [];
      auto.checked = false;
      versions.replaceChildren();
      showVersion();
      failed();
    }
  }

  function failed() {
    button.textContent = "History unavailable";
    status.textContent = "Cannot access history. Check browser storage or download the source to keep it.";
  }

  function save({source, enabled, manual = false}) {
    try {
      const data = read();
      if (enabled !== undefined) data.auto = enabled;
      if (source !== undefined && !data.auto && !manual) return;
      if (source !== undefined) {
        data.entries = data.entries.filter(e => e.source !== source);
        data.entries.unshift({source, time:Date.now()});
      }
      data.entries.length = Math.min(12, data.entries.length);
      let raw = JSON.stringify(data);
      while (raw.length > 1500000 && data.entries.length > 1) {
        data.entries.pop();
        raw = JSON.stringify(data);
      }
      if (raw.length > 1500000) throw Error("Too large");
      localStorage.setItem(key, raw);
      writeFailed = false;
      refresh("History updated in this browser.");
    } catch {
      writeFailed = true;
      refresh();
    }
  }

  function flush() {
    clearTimeout(timer);
    if (pending !== undefined) save({source:pending});
    pending = undefined;
  }

  function select(name) {
    flush();
    writeFailed = false;
    key = "gsl.history.v1." + project + "." + name;
    byId("historyTitle").textContent = name + " history";
    refresh();
  }

  function change(source) {
    if (!auto.checked) return;
    pending = source;
    clearTimeout(timer);
    timer = setTimeout(flush, 700);
  }

  button.hidden = false;
  button.onclick = () => {
    flush();
    refresh();
    dialog.showModal();
  };
  dialog.addEventListener("keydown", e => e.stopPropagation());
  versions.onchange = showVersion;
  auto.onchange = () => save({enabled:auto.checked, source:auto.checked ? editor.value : undefined});
  byId("historySave").onclick = () => save({source:editor.value, manual:true});
  byId("historyClear").onclick = () => {
    if (!confirm("Delete all snapshots here and turn off autosave for this template?")) return;
    try {
      localStorage.removeItem(key);
      writeFailed = false;
      refresh();
    } catch { failed(); }
  };
  restore.onclick = () => {
    const source = entries[versions.selectedIndex].source;
    dialog.close();
    resetArtboard();
    editor.value = source;
    pushHistory(source);
    compileViaServerOrOffline();
  };
  window.addEventListener("pagehide", flush);
  document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });
  window.addEventListener("storage", e => {
    if (e.key === key || e.key === null) {
      if (dialog.open) dialog.close();
      refresh();
    }
  });
  select(initial);
  return {select, change};
}
