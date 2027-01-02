// This panel also works when a missing image prevents compilation.
function setupAssets() {
  const get = id => document.getElementById(id);
  const button = get("btnAssets"), dialog = get("assetsDialog");
  const list = get("assetList"), status = get("assetStatus");
  const apply = get("applyAssets"), folder = get("assetFolder");
  const move = get("moveAssets"), refresh = get("refreshAssets");
  let source, request = 0, rows = [];

  function changes() {
    return rows.filter(({input, path}) => input.value !== path)
      .map(({input, path}) => [path, input.value]);
  }

  function update() {
    const count = changes().length;
    apply.disabled = !count;
    apply.textContent = count ? "Relink (" + count + ")" : "Relink";
    move.disabled = !rows.length;
  }

  async function send(changes) {
    const id = ++request;
    apply.disabled = move.disabled = refresh.disabled = true;
    status.textContent = changes ? "Checking replacements…" : "Checking image links…";
    list.inert = true;
    try {
      const response = await fetch("/api/assets", {
        method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({source, changes})
      });
      const data = await response.json();
      if (id !== request || !dialog.open) return;
      if (source !== editor.value) throw Error("Source changed. Reopen Linked images.");
      if (!response.ok || !data.ok) throw Error(data.error || "Could not check links.");
      if (changes) {
        dialog.close();
        editor.value = data.source;
        pushHistory(data.source);
        compileViaServerOrOffline();
        return;
      }
      rows = data.links.map(({path, detail, available, count, line}) => {
        const label = document.createElement("label");
        const name = document.createElement("strong");
        const info = document.createElement("span");
        const input = document.createElement("input");
        name.textContent = path || "(empty path)";
        info.textContent = detail + " · " + count + (count === 1 ? " reference" : " references") +
          " · first on line " + line;
        if (!available) info.className = "assetWarning";
        input.value = path;
        input.oninput = update;
        input.setAttribute("aria-label", "Replacement for " + path);
        label.append(name, info, input);
        list.append(label);
        return {path, input};
      });
      const issues = data.links.filter(item => !item.available).length;
      status.textContent = rows.length + " distinct paths · " + issues + " need attention" +
        (data.dynamic ? " · " + data.dynamic + " variable references skipped" : "");
    } catch (e) {
      if (id === request) status.textContent = e.message;
    } finally {
      if (id === request) {
        list.inert = false;
        refresh.disabled = false;
        update();
      }
    }
  }

  function scan() {
    source = editor.value;
    rows = [];
    list.replaceChildren();
    folder.value = "";
    send();
  }
  button.hidden = false;
  button.onclick = () => {
    stopPlayback();
    dialog.showModal();
    scan();
  };
  dialog.addEventListener("keydown", e => e.stopPropagation());
  refresh.onclick = scan;
  move.onclick = () => {
    const dir = folder.value.replace(/\/+$/, "");
    for (const {path, input} of rows) {
      input.value = (dir ? dir + "/" : "") + path.split("/").pop();
    }
    update();
  };
  apply.onclick = () => send(Object.fromEntries(changes()));
}
