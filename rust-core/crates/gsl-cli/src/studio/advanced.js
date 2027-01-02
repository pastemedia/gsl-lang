// The server indexes the original source. All ranges below refer to one compiled revision.
const advanced = (() => {
  const byId = (id) => document.getElementById(id);
  const wrap = byId("previewWrap");
  const bar = document.createElement("div");
  bar.id = "tools";
  objectPanel.prepend(bar);
  bar.innerHTML = `
    <select id="addShape" aria-label="Insert artwork"><option value="">+ Artwork</option>
      <option>circle</option><option>ellipse</option><option>line</option><option>path</option><option>image</option><option>table</option></select>
    <select id="editAction" aria-label="Edit selection"><option value="">Edit</option>
      <option>Duplicate</option><option>Copy</option><option>Paste</option><option>Delete</option>
      <option>Group</option><option>Ungroup</option><option>Forward</option><option>Backward</option>
      <option>Hide / show</option><option>Lock / unlock</option></select>
    <select id="arrange" aria-label="Arrange selection"><option value="">Arrange</option>
      <option>Left</option><option>Center X</option><option>Right</option><option>Top</option>
      <option>Center Y</option><option>Bottom</option><option>Space X</option><option>Space Y</option></select>
    <button type="button" id="selectMore">Add to selection</button><span id="picked"></span>
    <label><input type="checkbox" id="smart"> Smart guides</label>
    <label><input type="checkbox" id="rulers"> Rulers</label>
    <select id="zoom" aria-label="Zoom"><option value="0">Fit</option><option value=".5">50%</option><option value="1">100%</option><option value="1.5">150%</option><option value="2">200%</option><option value="4">400%</option></select>
    <button id="pan" type="button" aria-pressed="false">Pan</button>
    <select id="layerPick" aria-label="Source layer"></select>
    <select id="layerAction" aria-label="Layer action"><option value="">Layer</option><option>Forward</option><option>Backward</option><option>Hide / show</option><option>Lock / unlock</option></select>
    <button type="button" id="editNodes" aria-pressed="false" disabled>Edit nodes</button>
    <button type="button" id="editRange" disabled>Edit text</button>
    <button type="button" id="masterPagesButton" hidden>Masters</button>
    <button type="button" id="editMaster" hidden>Edit master</button>
    <button type="button" id="sharedStyles">Styles</button>
    <button type="button" id="properties">More options</button>
    <button type="button" id="readingOrder">Reading order</button>
    <select id="spanEdit" aria-label="Edit styled span" hidden></select>
    <button type="button" id="accessibility">Accessibility</button>
    <output id="toolMessage" role="status"></output>`;
  const message = (text) => (byId("toolMessage").textContent = text);
  let blocks = [],
    readingItems = [],
    index = new Map(),
    selected = [],
    clipboard = null,
    pageId,
    source,
    busy = false,
    adding = false;
  const raw = (b, k, s = source) => (b.props[k] ? s.slice(b.props[k][1], b.props[k][2]) : "");
  const authoredId = b => b.authoredId || b.id;
  const nodeText = (b) => source.slice(b.start, b.end);
  const parent = (b) => blocks[b.parent];
  const locked = (b) => !!b && (raw(b, "locked") === "true" || locked(parent(b)));
  const children = (b) => blocks.filter((n) => parent(n) === b);
  const roots = () =>
    selected
      .map((id) => index.get(id))
      .filter(Boolean)
      .sort((a, b) => a.start - b.start);
  const num = (v) => Number(v.toFixed(4));
  const mm = (...vals) => vals.map((v) => num(v) + "mm").join(" ");
  function requireThat(ok, why) {
    if (!ok) throw Error(why);
  }
  function quote(s) {
    requireThat(!s.includes('"') && !s.includes("\0"), "Use text without double quotes.");
    return '"' + s + '"';
  }
  function prop(b, key, val) {
    const p = b.props[key];
    if (val === null) return p ? [p[0], p[3], ""] : [b.open, b.open, ""];
    return p ? [p[1], p[2], val] : [b.open, b.open, " " + key + ": " + val + ";"];
  }
  function replace(s, edits, offset = 0) {
    let last = s.length + offset;
    for (const [a, b, text] of edits.sort((x, y) => y[0] - x[0] || y[1] - x[1])) {
      requireThat(a >= offset && b <= last, "Overlapping edits. Select siblings.");
      s = s.slice(0, a - offset) + text + s.slice(b - offset);
      last = a;
    }
    return s;
  }
  async function commit(edits, ids = selected) {
    requireThat(
      !busy && source === editor.value && renderedSource === source,
      "Wait for the current preview.",
    );
    const candidate = replace(source, edits);
    if (candidate === source) return;
    const revision = previewRequest;
    busy = true;
    try {
      const res = await fetch("/api/compile", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: candidate, page_id: pageId, ...masterContext }),
      });
      const j = await res.json();
      if (revision !== previewRequest || editor.value !== source) return;
      requireThat(j.ok, j.error || "Invalid document");
      editor.value = candidate;
      pushHistory(candidate);
      await compileViaServerOrOffline(j.page, masterContext);
      if (editor.value === candidate && renderedSource === candidate) choose(ids);
    } finally {
      busy = false;
    }
  }
  function run(fn) {
    message("");
    Promise.resolve()
      .then(fn)
      .catch((e) => message(e.message));
  }
  function unique(prefix, used) {
    let n = 1;
    while (used.has(prefix + "_" + n)) n++;
    const name = prefix + "_" + n;
    used.add(name);
    return name;
  }
  const names = () => new Set(source.match(/[\w-]+/g) || []);
  function choose(ids) {
    const list = ids.filter((id) => framePositions.has(id));
    inspectObject(list.at(-1) || "");
    selected = list;
    paintSelection();
  }
  function paintSelection() {
    byId("picked").textContent = selected.length > 1 ? selected.length + " selected" : "";
    canvasFrame
      .querySelectorAll("[id]")
      .forEach((el) => el.classList.toggle("inspected", selected.includes(el.id)));
    if (selected.length > 1) syncNodes();
    if (selected.length > 1) canvasFrame.querySelectorAll(".frameTool").forEach((el) => el.remove());
  }
  function toggle(id) {
    adding = false;
    byId("selectMore").setAttribute("aria-pressed", "false");
    choose(selected.includes(id) ? selected.filter((v) => v !== id) : [...selected, id]);
  }
  function select(id) {
    selected = id ? [id] : [];
    byId("picked").textContent = "";
    const b = index.get(id);
    const isLocked = locked(b);
    syncNodes(b);
    byId("editRange").disabled = b?.kind !== "text" || isLocked;
    byId("properties").disabled = !b || isLocked;
    if (isLocked) {
      objectPanel
        .querySelectorAll("#paintPanel input,#typePanel input,#typePanel textarea,#typePanel select")
        .forEach((e) => (e.disabled = true));
      byId("moveObject").disabled = true;
      byId("objectSize").textContent = "Locked";
    }
  }
  byId("selectMore").onclick = () => {
    adding = !adding;
    byId("selectMore").setAttribute("aria-pressed", String(adding));
    message(adding ? "Choose another object in Layers or on the canvas." : "");
  };
  function selection() {
    const items = roots();
    requireThat(items.length && items.length === selected.length, "Select authored objects.");
    requireThat(
      items.every((b) => b.parent === items[0].parent),
      "Select siblings in one layer.",
    );
    return items;
  }
  function snapshot(items) {
    return items.map((b) => ({
      text: nodeText(b),
      start: b.start,
      parts: blocks.filter((n) => n.start >= b.start && n.end <= b.end),
    }));
  }
  function paste(data, target) {
    requireThat(data && target && !locked(target), "Copy objects and select an unlocked destination.");
    const used = names(),
      remap = new Map();
    for (const item of data) for (const b of item.parts) if (b.id) remap.set(authoredId(b), unique(b.kind, used));
    const copies = data.map((item) => {
      const edits = [];
      for (const b of item.parts) {
        if (b.id) edits.push([b.name, b.nameEnd, remap.get(authoredId(b))]);
        for (const [key, p] of Object.entries(b.props)) {
          if (key === "reading-order") edits.push([p[0], p[3], ""]);
          const value = item.text.slice(p[1] - item.start, p[2] - item.start);
          if (["next-frame", "page-ref", "title-ref", "wrap-around"].includes(key) && remap.has(value))
            edits.push([p[1], p[2], remap.get(value)]);
          if (key === "href" && value.startsWith('"#') && remap.has(value.slice(2, -1)))
            edits.push([p[1], p[2], quote("#" + remap.get(value.slice(2, -1)))]);
        }
      }
      return replace(item.text, edits, item.start);
    });
    const at = target.end - 1;
    return commit(
      [[at, at, "\n    " + copies.join("\n    ") + "\n"]],
      data.map((item) => masterPrefix + remap.get(authoredId(item.parts[0]))),
    );
  }
  function action(cmd, layer = false) {
    if (cmd === "Paste") return paste(clipboard, parent(roots()[0] || {}) || blocks[0]);
    const items = layer ? [index.get(byId("layerPick").value)] : selection();
    const first = items[0];
    requireThat(first, "Choose an explicit layer.");
    if (cmd === "Copy") {
      clipboard = snapshot(items);
      message("Copied to Studio clipboard.");
      return;
    }
    requireThat(
      items.every((b) => !locked(parent(b)) && (cmd === "Lock / unlock" || !locked(b))),
      "Unlock the object or layer first.",
    );
    if (cmd === "Duplicate") return paste(snapshot(items), parent(first));
    if (cmd === "Delete")
      return commit(
        items.map((b) => [b.start, b.end, ""]),
        [],
      );
    if (cmd === "Lock / unlock" || cmd === "Hide / show") {
      const key = cmd.startsWith("Lock") ? "locked" : "visible";
      return commit(
        items.map((b) => prop(b, key, String(key === "visible" ? raw(b, key) === "false" : !locked(b)))),
      );
    }
    const siblings = children(parent(first)).filter((b) => (b.kind === "layer") === layer);
    const start = siblings.indexOf(first);
    requireThat(
      items.every((b, i) => siblings[start + i] === b),
      "Select consecutive siblings.",
    );
    if (cmd === "Group") {
      requireThat(items.length >= 2, "Select at least two objects.");
      const id = unique("group", names());
      return commit(
        [
          [first.start, first.start, "group " + id + " { at: 0mm 0mm;\n"],
          [items.at(-1).end, items.at(-1).end, "\n}"],
        ],
        [masterPrefix + id],
      );
    }
    if (cmd === "Ungroup") {
      requireThat(
        items.length === 1 && first.kind === "group" && Object.keys(first.props).every((k) => k === "at"),
        "Choose a plain group without effects.",
      );
      const inside = children(first),
        offset = framePositions.get(first.id);
      const edits = [
        [first.start, first.open, ""],
        [first.end - 1, first.end, ""],
      ];
      if (first.props.at) {
        requireThat(editable.has(first.id), "Group placement is computed.");
        edits.push(prop(first, "at", null));
        if (offset.x_mm || offset.y_mm)
          for (const b of inside) edits.push(...translate(b, offset.x_mm, offset.y_mm));
      }
      return commit(
        edits,
        inside.map((b) => b.id),
      );
    }
    const forward = cmd === "Forward",
      other = siblings[forward ? start + items.length : start - 1];
    requireThat(other && !locked(other), "No unlocked neighbor in that direction.");
    const end = items.at(-1).end;
    return commit([
      [first.start, end, nodeText(other)],
      [other.start, other.end, source.slice(first.start, end)],
    ]);
  }
  function translate(b, dx, dy) {
    requireThat(editable.has(b.id) && !locked(b), "Select movable objects with literal coordinates.");
    const f = framePositions.get(b.id);
    const edits = [prop(b, "at", mm(f.x_mm + dx, f.y_mm + dy))];
    if (b.kind === "line") {
      const to = raw(b, "to").trim().split(/\s+/);
      requireThat(to.length === 2 && to.every((v) => /^-?[\d.]+mm$/.test(v)), "Line endpoints must use mm.");
      edits.push(prop(b, "to", mm(parseFloat(to[0]) + dx, parseFloat(to[1]) + dy)));
    }
    return edits;
  }
  function arrange(cmd) {
    const horizontal = ["Left", "Right", "Center X", "Space X"].includes(cmd);
    const items = selection()
      .map((b) => {
        const f = framePositions.get(b.id),
          pos = horizontal ? f.x_mm : f.y_mm,
          size = horizontal ? f.w_mm : f.h_mm;
        requireThat(size > 0 && !["path", "circle", "line"].includes(b.kind), "Arrange rectangular frames.");
        return { b, pos, size };
      })
      .sort((a, b) => a.pos - b.pos);
    const space = cmd.startsWith("Space");
    requireThat(
      items.length >= (space ? 3 : 2),
      space ? "Select three or more frames." : "Select two or more frames.",
    );
    const min = items[0].pos,
      max = Math.max(...items.map((i) => i.pos + i.size));
    const gap = (max - min - items.reduce((s, i) => s + i.size, 0)) / (items.length - 1);
    let cursor = min;
    return commit(
      items.flatMap(({ b, pos, size }) => {
        const target = space
          ? cursor
          : cmd.startsWith("Center")
            ? (min + max - size) / 2
            : ["Right", "Bottom"].includes(cmd)
              ? max - size
              : min;
        cursor += gap + size;
        return translate(b, horizontal ? target - pos : 0, horizontal ? 0 : target - pos);
      }),
    );
  }
  function menu(id, fn) {
    const el = byId(id);
    el.onchange = () => {
      const cmd = el.value;
      el.value = "";
      if (cmd) run(() => fn(cmd));
    };
  }
  menu("editAction", (cmd) => action(cmd));
  menu("layerAction", (cmd) => action(cmd, true));
  menu("arrange", arrange);
  const dialog = document.createElement("dialog");
  dialog.id = "studioOptions";
  dialog.innerHTML =
    '<form><h3></h3><section></section><output role="alert"></output><footer><button type="button">Cancel</button> <button class="primary">Apply</button></footer></form>';
  document.body.append(dialog);
  dialog.querySelector("button").onclick = () => dialog.close();
  function options(title, fields, save) {
    dialog.querySelector("h3").textContent = title;
    const body = dialog.querySelector("section"),
      error = dialog.querySelector("output");
    body.replaceChildren();
    error.textContent = "";
    const controls = {};
    for (const [key, label, type, value, min, max] of fields) {
      const row = document.createElement("label");
      row.textContent = label;
      const el = document.createElement(
        Array.isArray(type) ? "select" : type === "textarea" ? "textarea" : "input",
      );
      if (Array.isArray(type)) type.forEach((v) => el.add(new Option(v || "None", v)));
      else if (type !== "textarea") el.type = type;
      if (type === "number") {
        el.min = min;
        el.max = max;
        el.step = "any";
        el.required = true;
      }
      el.name = key;
      el.value = value;
      controls[key] = el;
      row.append(el);
      body.append(row);
    }
    dialog.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const values = Object.fromEntries(Object.entries(controls).map(([k, v]) => [k, v.value]));
      try {
        await save(values);
        dialog.close();
      } catch (err) {
        error.textContent = err.message;
      }
    };
    dialog.showModal();
    body.querySelector("textarea,input,select")?.focus();
  }
  let library, assignedMaster, masterPrefix;
  byId("masterPagesButton").onclick = () => run(() => {
    const snapshot = source, page = pageId;
    const save = edits => {
      requireThat(snapshot === source && page === pageId, "Preview changed. Reopen master pages.");
      return commit(edits, []);
    };
    masterOptions({library, pageId, items:roots(), dialog, options, prop, locked, nodeText, requireThat, save});
  });
  byId("editMaster").onclick = () => {
    if (editor.value !== source || source !== renderedSource) return;
    choose([]);
    const scope = masterContext.edit_master ? {} : {edit_master:assignedMaster, page_id:pageId};
    compileViaServerOrOffline(Number(pageInput.value), scope);
  };
  byId("sharedStyles").onclick = () => run(() => {
    const snapshot = source;
    const items = roots();
    requireThat(items.length === selected.length && !items.some(b => ["instance", "page", "layer"].includes(b.kind)),
      "Select authored artwork or clear the selection to edit shared rules.");
    const save = edits => {
      requireThat(snapshot === source, "Preview changed. Reopen shared styles.");
      return commit(edits);
    };
    openStyles({library, items, dialog, options, raw, prop, quote, locked, requireThat, save});
  });
  const pathField = ["d", "SVG path", "textarea", "M 0 20 Q 12 0 24 20 L 0 20 Z"];
  const tableFields = (data, count, merges = "") => [
    ["rows", "Rows (separate cells with |)", "textarea", data],
    ["merges", "Merges (row column height width)", "text", merges],
    ["limit", "Body rows per page", "number", count, 1, 10000],
  ];
  const fontFields = b => [
    ["font-kerning", "Pair kerning", ["", "auto", "normal", "none"], raw(b, "font-kerning")],
    ["font-variations", "Font axes (wdth=90,wght=550)", "text", raw(b, "font-variations").slice(1, -1)],
    ["font-optical-sizing", "Optical sizing", ["", "none", "auto"], raw(b, "font-optical-sizing")],
  ];
  const assetField = ["src", "Project image path", "text", ""];
  function asset(path) {
    requireThat(
      path && !path.startsWith("/") && !path.split(/[\\/]/).includes(".."),
      "Use a project-relative image path.",
    );
    return "asset(" + quote(path) + ")";
  }
  function insert(kind) {
    const page = blocks[0];
    requireThat(page, "Select an authored page.");
    const id = unique(kind, names()),
      w = trimBox.w_mm,
      h = trimBox.h_mm;
    const at = page.end - 1;
    const add = (props) =>
      commit(
        [[at, at, "\n    " + kind + " " + id + " { at: " + mm(w * 0.3, h * 0.4) + "; " + props + " }\n"]],
        [masterPrefix + id],
      );
    const size = "size: " + mm(w * 0.4, h * 0.2) + "; ";
    if (kind === "table")
      return options("New table", tableFields("Name | Count\nSample | 1", 3), (v) =>
        add("size: " + mm(w * 0.6, h * 0.5) + "; rows-per-page: " + v.limit + "; rows: " + quote(v.rows) + ";" +
          (v.merges.trim() ? " merge-cells: " + quote(v.merges.trim()) + ";" : "")),
      );
    if (kind === "image")
      return options("Place image", [assetField], (v) =>
        add(size + "src: " + asset(v.src) + "; fit: cover;"),
      );
    if (kind === "path")
      return options("Draw path", [pathField], (v) => add("d: " + quote(v.d) + "; fill: #218679;"));
    return add(
      kind === "line"
        ? "to: " + mm(w * 0.7, h * 0.6) + "; stroke: #218679; stroke-width: 1mm;"
        : (kind === "circle" ? "radius: " + num(Math.min(w, h) * 0.1) + "mm; " : size) + "fill: #218679;",
    );
  }
  menu("addShape", insert);
  let allText = [];
  function properties(b) {
    requireThat(b && !locked(b), "Select an unlocked object.");
    if (b.kind === "table") {
      const rows = raw(b, "rows").slice(1, -1);
      return options("Table settings", tableFields(rows, raw(b, "rows-per-page") || 3, raw(b, "merge-cells").slice(1, -1)), (v) =>
        commit([prop(b, "rows", quote(v.rows)), prop(b, "rows-per-page", v.limit),
          prop(b, "merge-cells", v.merges.trim() ? quote(v.merges.trim()) : null)]),
      );
    }
    if (b.kind === "text") {
      const mode = raw(b, "paginate") === "true" ? "Automatic" : b.props["next-frame"] ? "Linked" : "Single";
      const target = raw(b, "next-frame");
      const shapes = children(parent(b)).filter((s) => ["rect", "image", "ellipse", "circle", "path"].includes(s.kind));
      const styled = children(b).some((s) => s.kind === "span");
      const measures = ["baseline-grid", "paragraph-gap", "first-line-indent", "hanging-indent", "wrap-gap"];
      if (styled) measures.push("column-gap");
      const fields = [
        ...(styled ? [["columns", "Columns", "number", raw(b, "columns") || 1, 1, 8]] : []),
        ["direction", "Text direction", ["", "auto", "rtl", "ltr"], raw(b, "direction")],
        ["language", "Text language (auto defaults to en-US)",
          [...new Set(["", "en-US", "en-GB", "ar", "he", "fa", "ur", "fr", "es", "it", "hi", "bn", "ja", "zh-Hans", "zh-Hant", "ko", raw(b, "language").slice(1, -1)])],
          raw(b, "language").slice(1, -1)],
        ...fontFields(b),
        ["optical-margin", "Optical margins", ["", "none", "auto"], raw(b, "optical-margin")],
        ["text-justify", "Justification method", ["", "inter-word", "kashida"], raw(b, "text-justify")],
        ["text-orientation", "Vertical text orientation", ["", "upright", "mixed", "sideways", "sideways-phrase"], raw(b, "text-orientation")],
        ["writing-mode", "Writing mode", ["", "horizontal-tb", "vertical-rl", "vertical-lr"], raw(b, "writing-mode")],
        ["text-wrap", "Line wrapping", ["", "normal", "balance"], raw(b, "text-wrap")],
        ["hyphens", "Hyphenation", ["", "manual", "auto"], raw(b, "hyphens")],
        ["alignment", "Paragraph alignment", ["", "start", "end", "left", "right", "center", "justify"], raw(b, "text-align")],
        ["shape", "Wrap around", ["", ...shapes.map(authoredId)], raw(b, "wrap-around")],
        ...measures.map((key) => [key, key + " (length)", "text", raw(b, key)]),
        ["classes", "Style classes", "text", raw(b, "class").replaceAll('"', "")],
        ["term", "Index term", "text", raw(b, "index-term").slice(1, -1)],
        ["mode", "Text flow", ["Single", "Automatic", "Linked"], mode],
        ["next", "Next frame", ["", ...new Set([...allText, target].filter((v) => v && v !== b.id))], target],
      ];
      if (b.props.href) fields.push(["link-description", "PDF link description", "text", raw(b, "link-description").slice(1, -1)]);
      for (const k of ["widows", "orphans"]) fields.push([k, k, "number", raw(b, k) || 1, 1, 1000]);
      return options("Story settings", fields, (v) => {
        requireThat(v.mode !== "Linked" || v.next, "Choose a destination frame.");
        const changes = [];
        const limits = v.mode !== "Single" || (styled && Number(v.columns) > 1);
        if (styled && v.columns !== (raw(b, "columns") || "1")) {
          changes.push(prop(b, "columns", v.columns === "1" ? null : v.columns));
        }
        if (b.props.href && v["link-description"] !== raw(b, "link-description").slice(1, -1)) {
          const label = v["link-description"].trim();
          changes.push(prop(b, "link-description", label ? linkDescription(label) : null));
        }
        for (const key of measures) {
          const val = v[key].trim();
          if (val === raw(b, key)) continue;
          requireThat(!val || /^(?:\d+)(?:\.\d+)?(?:mm|cm|pt|in|px)$/.test(val), "Enter a length such as 5mm.");
          changes.push(prop(b, key, val || null));
        }
        for (const [key, val] of [
          ["direction", v.direction || null],
          ["language", v.language ? quote(v.language) : null],
          ["font-variations", v["font-variations"].trim() ? quote(v["font-variations"].trim()) : null],
          ["font-optical-sizing", v["font-optical-sizing"] || null],
          ["font-kerning", v["font-kerning"] || null],
          ["optical-margin", v["optical-margin"] || null],
          ["text-justify", v["text-justify"] || null],
          ["text-orientation", v["text-orientation"] || null],
          ["writing-mode", v["writing-mode"] || null],
          ["text-wrap", v["text-wrap"] || null],
          ["hyphens", v.hyphens || null],
          ["text-align", v.alignment || null],
          ["wrap-around", v.shape || null],
          ["class", v.classes.trim() ? quote(v.classes.trim()) : null],
          ["index-term", v.term.trim() ? quote(v.term.trim()) : null],
          ["paginate", v.mode === "Automatic" ? "true" : null],
          ["next-frame", v.mode === "Linked" ? v.next : null],
          ["widows", limits && v.widows !== "1" ? v.widows : null],
          ["orphans", limits && v.orphans !== "1" ? v.orphans : null],
        ]) {
          if (val !== null || b.props[key]) changes.push(prop(b, key, val));
        }
        return commit(changes);
      });
    }
    if (b.kind === "image") {
      const im = objectStyles.get(b.id).image,
        adj = im.adjustments;
      const fields = [
        [...assetField.slice(0, 3), im.src],
        ["alt", "Alternative text", "text", raw(b, "alt").slice(1, -1)],
        ["fit", "Fit", ["cover", "contain", "fill"], im.fit],
        [
          "crop-anchor",
          "Anchor",
          [
            "center",
            "top",
            "bottom",
            "left",
            "right",
            "top-left",
            "top-right",
            "bottom-left",
            "bottom-right",
          ],
          im.crop_anchor,
        ],
        ["brightness", "Brightness", "number", adj.brightness, 0, 3],
        ["contrast", "Contrast", "number", adj.contrast, 0, 3],
        ["grayscale", "Grayscale", ["false", "true"], String(adj.grayscale)],
        ["blur", "Blur (mm)", "number", adj.blur_mm, 0, 100],
        ["clip-radius", "Corner radius (mm)", "number", adj.clip_radius_mm, 0, 1000],
      ];
      return options("Image settings", fields, (v) =>
        commit(
          fields
            .filter(([k, , , old]) => String(old) !== v[k])
            .map(([k]) =>
              prop(
                b,
                k,
                k === "src" ? asset(v[k]) : k === "alt" ? quote(v[k]) : v[k] + (["clip-radius", "blur"].includes(k) ? "mm" : ""),
              ),
            ),
        ),
      );
    }
    if (b.kind === "line") {
      const ends = raw(b, "to").split(/\s+/);
      return options(
        "Line endpoint",
        [
          ["x", "X (mm)", "number", parseFloat(ends[0]), -1e5, 1e5],
          ["y", "Y (mm)", "number", parseFloat(ends[1]), -1e5, 1e5],
        ],
        (v) => commit([prop(b, "to", mm(+v.x, +v.y))]),
      );
    }
    requireThat(["path", "rect", "circle", "ellipse"].includes(b.kind), "Choose text, image or a shape.");
    const style = objectStyles.get(b.id),
      g = style.gradient;
    const hex = (stop) =>
      stop?.color.space === "rgb"
        ? "#" + stop.color.channels.map((c) => Math.round(c).toString(16).padStart(2, "0")).join("")
        : null;
    const fields = [
      [
        "paint",
        "Fill",
        ["Keep", "Solid", "Linear", "Radial"],
        g ? (g.kind === "linear" ? "Linear" : "Radial") : "Keep",
      ],
      ["a", "Start", "color", hex(g?.stops[0]) || style.fill],
      ["b", "End", "color", hex(g?.stops.at(-1)) || "#ffffff"],
      ["angle", "Angle (°)", "number", g?.angle_deg ?? 90, -360, 360],
    ];
    if (b.kind === "path") fields.push([...pathField.slice(0, 3), raw(b, "d").slice(1, -1)]);
    if (b.kind === "circle") fields.push(["r", "Radius (mm)", "number", style.radius, 0.001, 1e5]);
    options("Shape settings", fields, (v) => {
      const edits = [];
      if (v.paint !== "Keep" && fields.slice(0, 4).some(([k, , , old]) => String(old) !== v[k])) {
        const fill =
          v.paint === "Solid"
            ? v.a
            : (v.paint === "Linear" ? "linear-gradient(" + v.angle + "deg, " : "radial-gradient(") +
              v.a +
              ", " +
              v.b +
              ")";
        edits.push(prop(b, "fill", fill));
      }
      if (v.d !== undefined && quote(v.d) !== raw(b, "d")) edits.push(prop(b, "d", quote(v.d)));
      if (v.r && +v.r !== style.radius) edits.push(prop(b, "radius", v.r + "mm"));
      return commit(edits);
    });
  }
  byId("properties").onclick = () => run(() => properties(index.get(objectList.value)));
  function storyMatcher(story, language, boundaries) {
    let locale;
    try { locale = Intl.getCanonicalLocales(language)[0]; }
    catch { /* An unsupported language tag uses browser defaults. */ }
    const turkic = /^(tr|az)(-|$)/i.test(locale || "");
    let matchCase, indexed = "", words;
    const offsets = new Map();
    function key(text) {
      let value = text.normalize();
      if (matchCase) return value;
      // Fold per scalar to handle final sigma and both forms of sharp S.
      // Dotless i stays distinct, with dotted I tailored to Turkish and Azeri.
      if (turkic) value = value.replaceAll("I", "ı").replaceAll("İ", "i");
      return value.replace(/[^ı]/gu, c => c.toLowerCase().toUpperCase()).normalize();
    }
    return (text, sensitive, whole) => {
      if (!text) return [];
      if (matchCase !== sensitive) {
        // Normalization and case expansion can change UTF-16 length. Map
        // only complete graphemes back to positions in the authored story.
        matchCase = sensitive;
        indexed = "";
        offsets.clear();
        offsets.set(0, 0);
        let start = 0;
        for (const end of boundaries) {
          if (end === 0) continue;
          indexed += key(story.slice(start, end));
          offsets.set(indexed.length, end);
          start = end;
        }
      }
      if (whole && !words) {
        words = {starts: new Set(), ends: new Set()};
        const splitter = new Intl.Segmenter(locale, {granularity: "word"});
        for (const {index, segment, isWordLike} of splitter.segment(story)) {
          if (!isWordLike) continue;
          words.starts.add(index);
          words.ends.add(index + segment.length);
        }
      }
      const query = key(text);
      const matches = [];
      for (let i = 0; (i = indexed.indexOf(query, i)) !== -1;) {
        const limit = i + query.length;
        const start = offsets.get(i), end = offsets.get(limit);
        if (start !== undefined && end !== undefined &&
            (!whole || (words.starts.has(start) && words.ends.has(end)))) {
          matches.push({start, end});
          i = limit;
        } else i++;
      }
      return matches;
    };
  }
  // Work in logical UTF-16 offsets, like the outline. Rendered fragments can
  // include generated markers, reordered glyphs and discretionary hyphens.
  function rangeEditor(frame, hit) {
    requireThat(frame?.kind === "text" && !locked(frame), "Select an unlocked text frame.");
    const snapshot = source;
    const spans = children(frame).filter(s => s.kind === "span");
    const plain = !spans.length;
    const parts = plain ? [frame] : spans;
    requireThat(parts.every(literalText), "Choose literal text without substitutions.");
    let story = "";
    const runs = parts.map(b => {
      const start = story.length;
      const text = raw(b, "content").slice(1, -1);
      story += text;
      return { b, start, end: story.length, text };
    });
    requireThat(!story.includes("\r"), "Use LF line endings for range editing.");
    requireThat(typeof Intl.Segmenter === "function", "This browser needs Unicode segmentation support.");
    const boundaries = new Set([0]);
    for (const {index, segment} of new Intl.Segmenter().segment(story))
      boundaries.add(index + segment.length);
    const findMatches = storyMatcher(story, raw(frame, "language").slice(1, -1), boundaries);
    // Preview each grapheme in its first span's style. Keep the original
    // UTF-16 ranges for source edits and lock checks.
    let consumed = 0;
    const displayRuns = runs.map(({ b, end }) => {
      const start = consumed;
      consumed = Math.max(consumed, end);
      while (!boundaries.has(consumed)) consumed++;
      return { b, start, end: consumed };
    }).filter(r => r.start < r.end);

    let start, end, matches = [], current = -1;
    const fields = [
      ["storyRange", "Select text", "textarea", story],
      ["replacement", "Replace selection (uses first style, blank keeps text)", "textarea", ""],
      ["weight", "Weight", ["", "400", "500", "600", "700", "800", "900"], ""],
      ["ink", "Colour (#RRGGBB)", "text", ""],
      ["points", "Size (pt)", "text", ""],
      ["locale", "Language", "text", ""],
    ];
    options("Edit text · " + frame.id, fields, v => {
      requireThat(snapshot === source, "Preview changed. Reopen the story.");
      const all = applyAll.checked && matches.length > 0;
      requireThat(!find.value || matches.length, "No matches in this story.");
      const ranges = all ? matches : [{start, end}];
      requireThat(all || end > start, "Select some text first.");
      requireThat(all || (boundaries.has(start) && boundaries.has(end)), "Select complete characters, including combining marks.");
      const style = {};
      if (v.weight) style["font-weight"] = v.weight;
      if (v.ink) {
        requireThat(/^#[\da-f]{6}$/i.test(v.ink), "Use a six-digit hex colour.");
        style.fill = v.ink;
      }
      if (v.points) {
        requireThat(/^\d+(\.\d+)?$/.test(v.points) && Number(v.points) > 0, "Enter a positive point size.");
        style["font-size"] = v.points + "pt";
      }
      if (v.locale) style.language = languageValue(v.locale);
      const styling = Object.keys(style).length > 0;
      requireThat(styling || v.replacement, "Enter replacement text or choose a style.");
      requireThat(!v.replacement.includes("{{"), "Use literal replacement text.");
      requireThat(ranges.length * v.replacement.length <= 5 * 1024 * 1024, "Replacement exceeds the Studio document limit.");
      // Collect non-overlapping slices per source span. A single span can
      // end one match and start another. Rewrite its declaration only once.
      const affected = new Map();
      let first = 0;
      for (const range of ranges) {
        while (runs[first].end <= range.start) first++;
        const across = v.replacement && runs[first].end < range.end;
        for (let i = first; i < runs.length && runs[i].start < range.end; i++) {
          const r = runs[i];
          if (!r.text) continue;
          requireThat(!locked(r.b), "Unlock the selected spans before editing.");
          if (across) requireThat(!r.b.props.ruby && !r.b.props.href,
            "Edit ruby bases and links separately to keep their annotations.");
          if (!affected.has(r)) affected.set(r, []);
          affected.get(r).push({
            from: Math.max(0, range.start - r.start),
            to: Math.min(r.text.length, range.end - r.start),
            insert: i === first,
          });
        }
      }
      const used = names();
      let runNumber = 0;
      const nextRun = () => {
        while (used.has("run_" + ++runNumber)) {}
        return "run_" + runNumber;
      };
      const edits = [];
      for (const [{b, text}, cuts] of affected) {
        const pieces = [];
        let cursor = 0;
        for (const {from, to, insert} of cuts) {
          if (from > cursor) pieces.push({value: text.slice(cursor, from)});
          if (!v.replacement || insert)
            pieces.push({value: v.replacement || text.slice(from, to), active: true});
          cursor = to;
        }
        if (cursor < text.length) pieces.push({value: text.slice(cursor)});
        const content = pieces.map(p => p.value).join("");
        requireThat(!b.props.footnote || content.trim(), "Keep visible text for each footnote or edit its span separately.");
        if (!content) {
          edits.push([b.start, b.end, ""]);
          continue;
        }
        if (!styling || !pieces.some(p => p.active)) {
          requireThat(!content.includes("{{"), "Use literal replacement text.");
          edits.push(prop(b, "content", quote(content)));
          continue;
        }
        if (plain && pieces.length === 1) {
          for (const [key, val] of Object.entries(style)) edits.push(prop(b, key, val));
          if (v.replacement) edits.push(prop(b, "content", quote(content)));
          continue;
        }
        requireThat(!b.props.ruby || pieces.length === 1, "Select the entire ruby base to style it.");
        // A trailing space or hard break can become a separate span.
        // Keep the note on the last piece that still contains a word.
        const anchor = pieces.findLastIndex(p => p.value.trim());
        if (b.props.footnote) {
          requireThat(anchor >= 0, "Keep visible text for the footnote.");
          if (plain) edits.push(prop(b, "footnote", null));
        }
        const result = pieces.map(({value, active}, i) => {
          const attrs = active ? Object.entries(style) : [];
          if (plain) {
            if (i === anchor && b.props.footnote) attrs.push(["footnote", raw(b, "footnote")]);
            const props = attrs.map(([k, val]) => k + ": " + val + "; ").join("");
            return "span " + nextRun() + " { " + props + "content: " + quote(value) + "; }";
          }
          const changes = [prop(b, "content", quote(value)), ...attrs.map(([k, val]) => prop(b, k, val))];
          if (i) changes.push([b.name, b.nameEnd, nextRun()]);
          if (i !== anchor && b.props.footnote) changes.push(prop(b, "footnote", null));
          return replace(nodeText(b), changes, b.start);
        }).join("\n" + source.slice(source.lastIndexOf("\n", b.start) + 1, b.start).match(/^[ \t]*/)[0]);
        const p = b.props.content;
        edits.push(plain ? [p[0], p[3], result] : [b.start, b.end, result]);
      }
      return commit(edits, [frame.id]);
    });
    const area = dialog.querySelector('[name="storyRange"]');
    area.readOnly = true;
    area.dir = raw(frame, "direction") || "auto";
    const sample = document.createElement("div");
    sample.id = "rangeSample";
    sample.dir = area.dir;
    const expand = document.createElement("button");
    expand.type = "button";
    expand.id = "expandRange";
    expand.textContent = "Expand to whole characters";
    const search = document.createElement("div");
    search.id = "storySearch";
    search.innerHTML = `<input type="search" dir="auto" aria-label="Find in story" placeholder="Find in story">
      <button type="button" disabled>Previous</button><button type="button" disabled>Next</button>
      <span role="status"></span>
      <div class="searchFlags">
        <label><input type="checkbox" checked> Match case</label>
        <label><input type="checkbox"> Whole words</label>
        <label><input type="checkbox" disabled> Apply to all matches</label>
      </div>`;
    const excerpt = document.createElement("div");
    excerpt.id = "matchExcerpt";
    excerpt.dir = area.dir;
    excerpt.hidden = true;
    area.parentElement.before(search, excerpt);
    const find = search.querySelector("input");
    const [prev, next] = search.querySelectorAll("button");
    const status = search.querySelector("span");
    const [matchCase, wholeWords, applyAll] = search.querySelectorAll('[type="checkbox"]');
    area.parentElement.after(expand, sample);
    const controls = dialog.querySelector("form").elements;
    const preview = () => {
      start = area.selectionStart;
      end = area.selectionEnd;
      expand.hidden = start === end || (boundaries.has(start) && boundaries.has(end));
      sample.replaceChildren();
      for (const r of displayRuns) {
        if (r.end <= start || r.start >= end) continue;
        const piece = document.createElement("span");
        piece.textContent = controls.replacement.value || story.slice(Math.max(start, r.start), Math.min(end, r.end));
        const attr = key => raw(r.b, key) || raw(frame, key);
        piece.style.fontWeight = controls.weight.value || attr("font-weight");
        piece.style.color = controls.ink.value || attr("fill");
        piece.style.fontFamily = attr("font-family");
        piece.style.fontSize = controls.points.value ? controls.points.value + "pt" : attr("font-size");
        piece.lang = controls.locale.value || attr("language").slice(1, -1);
        sample.append(piece);
        if (controls.replacement.value) break;
      }
      if (!sample.childNodes.length) sample.textContent = "Select text above to preview formatting.";
    };
    const navigate = step => {
      if (!matches.length) return;
      current = (current + step + matches.length) % matches.length;
      const match = matches[current];
      area.setSelectionRange(match.start, match.end);
      // Inactive textareas hide their selection while the user types.
      // Keep nearby graphemes visible without interpreting source as HTML.
      let left = Math.max(0, match.start - 24);
      let right = Math.min(story.length, match.end + 24);
      while (!boundaries.has(left)) left++;
      while (!boundaries.has(right)) right--;
      const mark = document.createElement("mark");
      mark.textContent = story.slice(match.start, match.end);
      excerpt.replaceChildren(
        (left ? "…" : "") + story.slice(left, match.start),
        mark,
        story.slice(match.end, right) + (right < story.length ? "…" : ""),
      );
      excerpt.hidden = false;
      status.textContent = (current + 1) + " of " + matches.length;
      preview();
    };
    find.oninput = matchCase.onchange = wholeWords.onchange = () => {
      matches = findMatches(find.value, matchCase.checked, wholeWords.checked);
      current = -1;
      dialog.querySelector("output").textContent = "";
      prev.disabled = next.disabled = matches.length < 2;
      applyAll.checked = false;
      applyAll.disabled = !matches.length;
      if (matches.length) navigate(1);
      else {
        excerpt.hidden = true;
        status.textContent = find.value ? "No matches" : "";
        area.setSelectionRange(0, 0);
        preview();
      }
    };
    const searchKeys = e => {
      if (e.isComposing) return;
      if (e.key.toLowerCase() === "f" && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        find.focus();
        find.select();
      } else if (e.target === find && e.key === "Enter") {
        e.preventDefault();
        navigate(e.shiftKey ? -1 : 1);
      }
    };
    for (const el of dialog.querySelectorAll("section input, section textarea, section select")) el.onkeydown = searchKeys;
    prev.onclick = () => navigate(-1);
    next.onclick = () => navigate(1);
    expand.onclick = () => {
      while (start > 0 && !boundaries.has(start)) start--;
      while (end < story.length && !boundaries.has(end)) end++;
      area.focus();
      area.setSelectionRange(start, end);
      dialog.querySelector("output").textContent = "";
      preview();
    };
    const initial = runs.find(r => r.b.id === hit);
    area.setSelectionRange(initial?.start ?? 0, initial?.end ?? story.length);
    area.onselect = () => {
      const match = matches[current];
      if (match && (match.start !== area.selectionStart || match.end !== area.selectionEnd)) {
        excerpt.hidden = true;
        status.textContent = matches.length + (matches.length === 1 ? " match" : " matches");
        applyAll.checked = false;
      }
      preview();
    };
    for (const [key] of fields) controls[key].oninput = preview;
    preview();
  }
  byId("editRange").onclick = () => run(() => rangeEditor(index.get(objectList.value)));
  function direct(id, el, hit) {
    if (index.has(id) && children(index.get(id)).some(s => s.kind === "span"))
      return run(() => rangeEditor(index.get(id), hit));
    const b = index.get(id);
    if (!b || b.kind !== "text" || locked(b) || !typeKeys[id]?.includes("content")) return;
    const box = el.getBoundingClientRect(),
      area = document.createElement("textarea");
    area.id = "inlineText";
    area.dir = raw(b, "direction") || "auto";
    area.value = objectStyles.get(id).content || "";
    Object.assign(area.style, {
      position: "fixed",
      left: Math.max(0, Math.min(box.left, innerWidth - 260)) + "px",
      top: Math.max(0, Math.min(box.top, innerHeight - 100)) + "px",
      width: Math.max(240, box.width) + "px",
      height: Math.max(80, box.height) + "px",
      zIndex: 50,
    });
    const original = area.value,
      st = { id, request: previewRequest, source, revision: renderedRevision };
    area.onblur = () => {
      area.remove();
      if (area.value !== original && st.request === previewRequest) editFrame(st, { content: area.value });
    };
    area.onkeydown = (e) => {
      if (e.key === "Escape") {
        area.value = original;
        area.blur();
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        area.blur();
      }
    };
    document.body.append(area);
    area.focus();
    area.select();
  }
  function keyboard(e) {
    if (objectPanel.hidden || dialog.open || e.target.closest("textarea,input,select,[contenteditable]"))
      return;
    const mod = e.ctrlKey || e.metaKey,
      key = e.key.toLowerCase();
    const cmd = mod
      ? { d: "Duplicate", c: "Copy", v: "Paste", g: e.shiftKey ? "Ungroup" : "Group" }[key]
      : key === "delete"
        ? "Delete"
        : null;
    if (cmd && (selected.length || cmd === "Paste")) {
      e.preventDefault();
      run(() => action(cmd));
    }
    if (mod && key === "z") {
      e.preventDefault();
      byId(e.shiftKey ? "btnRedo" : "btnUndo").click();
    }
    if (key === "escape") choose([]);
    if (key.startsWith("arrow") && selected.length) {
      e.preventDefault();
      const step = e.shiftKey ? 10 : 1;
      run(() =>
        commit(
          selection().flatMap((b) =>
            translate(
              b,
              step * ((key === "arrowright") - (key === "arrowleft")),
              step * ((key === "arrowdown") - (key === "arrowup")),
            ),
          ),
        ),
      );
    }
  }
  document.addEventListener("keydown", keyboard);
  const svg = () => canvasFrame.querySelector("svg");
  const nodeButton = byId("editNodes");
  let nodeMode = false, overlay;
  function syncNodes(b) {
    if (overlay) message("");
    overlay?.remove();
    overlay = null;
    const path = b?.kind === "path" && svg()?.querySelector("path#" + CSS.escape(b.id));
    nodeButton.disabled = !path || locked(b);
    nodeButton.setAttribute("aria-pressed", String(nodeMode && !nodeButton.disabled));
    if (nodeButton.disabled || !nodeMode) return;
    if (!b.segments || raw(b, "d") !== '"' + path.getAttribute("d") + '"') {
      nodeMode = false;
      nodeButton.setAttribute("aria-pressed", "false");
      message("Choose a literal path of up to 512 segments without arcs. Use More options for other paths.");
      return;
    }
    const snapshot = source;
    overlay = pathOverlay(svg(), path, b.segments, (value, focus) => run(async () => {
      requireThat(snapshot === source, "Preview changed. Select the path again.");
      await commit([prop(b, "d", quote(value))], [b.id]);
      overlay?.focus(focus);
    }), message, () => nodeButton.click());
  }
  nodeButton.onclick = () => {
    message("");
    nodeMode = !nodeMode;
    syncNodes(index.get(objectList.value));
    overlay?.focus(0);
  };
  function guidesOff() {
    svg()
      ?.querySelectorAll(".smartGuide")
      .forEach((el) => el.remove());
  }
  function mark(tag, attrs, css, content) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    el.setAttribute("pointer-events", "none");
    el.classList.add(css);
    if (content != null) el.textContent = content;
    svg().append(el);
  }
  function guide(axis, value) {
    mark(
      "line",
      {
        x1: axis ? 0 : value,
        x2: axis ? trimBox.w_mm : value,
        y1: axis ? value : 0,
        y2: axis ? value : trimBox.h_mm,
        stroke: "#ec4899",
        "stroke-width": 0.35,
      },
      "smartGuide",
    );
  }
  function smart(st) {
    guidesOff();
    if (!byId("smart").checked || !topLevel.has(st.id)) return;
    for (const axis of [0, 1]) {
      const key = axis ? "curY" : "curX",
        size = axis ? "h_mm" : "w_mm",
        pos = axis ? "y_mm" : "x_mm";
      const anchors = [0, trimBox[size] / 2, trimBox[size]];
      for (const id of topLevel)
        if (id !== st.id && !selected.includes(id)) {
          const f = framePositions.get(id);
          if (f) for (const t of [0, 0.5, 1]) anchors.push(f[pos] + t * f[size]);
        }
      let best = 1.5,
        hit,
        delta;
      for (const t of [0, 0.5, 1])
        for (const a of anchors) {
          const d = a - st[key] - t * framePositions.get(st.id)[size];
          if (Math.abs(d) < best) {
            hit = a;
            delta = d;
            best = Math.abs(d);
          }
        }
      if (hit !== undefined) {
        st[key] = num(st[key] + delta);
        guide(axis, hit);
      }
    }
  }
  function view() {
    const root = svg();
    if (!root) return;
    const z = Number(byId("zoom").value);
    wrap.classList.toggle("zoomed", !!z);
    root.style.width = z ? ((trimBox.w_mm * 96) / 25.4) * z + "px" : "";
    root.querySelectorAll(".ruler").forEach((el) => el.remove());
    if (byId("rulers").checked) {
      const step = Math.max(10, Math.ceil(Math.max(trimBox.w_mm, trimBox.h_mm) / 800) * 10);
      for (const axis of [0, 1])
        for (let v = step; v < (axis ? trimBox.h_mm : trimBox.w_mm); v += step) {
          mark(
            "line",
            {
              x1: axis ? 0 : v,
              x2: axis ? 2 : v,
              y1: axis ? v : 0,
              y2: axis ? v : 2,
              stroke: "#0284c7",
              "stroke-width": 0.25,
            },
            "ruler",
          );
          mark("text", { x: axis ? 2 : v, y: axis ? v : 4, fill: "#0284c7", "font-size": 2.6 }, "ruler", v);
        }
    }
  }
  byId("zoom").onchange = () => {
    view();
    if (overlay) syncNodes(index.get(objectList.value));
  };
  byId("rulers").onchange = view;
  let panning = false,
    origin,
    lastText;
  // Opening the type inspector can move the canvas between the two clicks.
  wrap.addEventListener(
    "pointerdown",
    (e) => {
      const last = lastText;
      lastText = null;
      if (e.button || panning || e.shiftKey || adding) return;
      const el = e.target.closest("[id]");
      if (
        last &&
        last.el.isConnected &&
        e.timeStamp - last.time < 480 &&
        Math.hypot(e.clientX - last.x, e.clientY - last.y) < 5
      ) {
        e.stopPropagation();
        e.preventDefault();
        direct(last.el.id, last.el, last.hit);
      } else if (el && index.get(el.id)?.kind === "text") {
        const part = Array.from(el.querySelectorAll("[id]")).find(child => {
          const rect = child.getBoundingClientRect();
          return e.clientX >= rect.left && e.clientX <= rect.right && e.clientY >= rect.top && e.clientY <= rect.bottom;
        });
        lastText = { el, hit: part?.id.replace(/__\d+$/, ""), time: e.timeStamp, x: e.clientX, y: e.clientY };
      }
    },
    true,
  );
  byId("pan").onclick = () => {
    panning = !panning;
    byId("pan").setAttribute("aria-pressed", String(panning));
    wrap.style.cursor = panning ? "grab" : "";
  };
  wrap.addEventListener(
    "pointerdown",
    (e) => {
      if (!panning && e.button !== 1) return;
      e.stopPropagation();
      e.preventDefault();
      origin = [e.clientX + wrap.scrollLeft, e.clientY + wrap.scrollTop];
      wrap.setPointerCapture(e.pointerId);
    },
    true,
  );
  wrap.onpointermove = (e) => {
    if (origin) wrap.scrollTo(origin[0] - e.clientX, origin[1] - e.clientY);
  };
  wrap.onpointerup = wrap.onpointercancel = () => {
    origin = null;
  };
  // Conservative sRGB contrast estimates for opaque, rectangular backdrops.
  function contrast(n, behind) {
    const rgb = (node) => node.fill?.space === "rgb" && (node.fill.alpha ?? 1) === 1 &&
      !node.fill_gradient && node.opacity === 1 && node.blend === "normal" && !node.rotate_deg
      ? node.fill.channels : null;
    const fg = rgb(n), a = n.geometry;
    if (!fg || !a.w_mm || !a.h_mm || behind.length > 500) return null;
    let bg = [255, 255, 255];
    for (let i = behind.length - 1; i >= 0; --i) {
      const b = behind[i], g = b.geometry;
      if (b.rotate_deg || !g.w_mm || !g.h_mm || b.shadow || ["circle", "ellipse", "path", "line"].includes(b.kind)) return null;
      if (g.x_mm >= a.x_mm + a.w_mm || g.y_mm >= a.y_mm + a.h_mm ||
          g.x_mm + g.w_mm <= a.x_mm || g.y_mm + g.h_mm <= a.y_mm) continue;
      if (b.kind !== "rect" || b.radius_mm || !rgb(b) || g.x_mm > a.x_mm || g.y_mm > a.y_mm ||
          g.x_mm + g.w_mm < a.x_mm + a.w_mm || g.y_mm + g.h_mm < a.y_mm + a.h_mm) return null;
      bg = rgb(b);
      break;
    }
    const luminance = (color) => color.reduce((sum, channel, i) => {
      const v = channel / 255;
      return sum + [0.2126, 0.7152, 0.0722][i] * (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    }, 0);
    const l = luminance(fg), r = luminance(bg);
    return {
      ratio: (Math.max(l, r) + .05) / (Math.min(l, r) + .05),
      fill: (r + .05) / .05 >= 1.05 / (r + .05) ? "#000000" : "#ffffff",
    };
  }
  const readableLabel = text => /[^\s\p{Cc}\p{Cf}\p{Default_Ignorable_Code_Point}\u2800]/u.test(text || "");
  const literalText = b => b && /^"[^"]*"$/u.test(raw(b, "content")) && !raw(b, "content").includes("{{");
  // Only discard unmatched controls. Leave valid embedded runs and isolates
  // untouched, including matched pairs spanning adjacent styled fragments.
  function repairBidi(text) {
    const chars = Array.from(text), stack = [];
    const flush = () => {
      for (const item of stack) chars[item.index] = "";
      stack.length = 0;
    };
    chars.forEach((c, index) => {
      if (/[\u202a\u202b\u202d\u202e]/u.test(c)) stack.push({index, end:"\u202c"});
      else if (/[\u2066-\u2068]/u.test(c)) stack.push({index, end:"\u2069"});
      else if (/[\u202c\u2069]/u.test(c)) {
        if (stack.at(-1)?.end === c) stack.pop();
        else chars[index] = "";
      } else if (/[\r\n\x85\u2029]/u.test(c)) flush();
    });
    flush();
    return chars;
  }
  function bidiEdits(b) {
    if (!b || b.kind !== "text") return [];
    const parts = literalText(b) ? [b] : children(b).filter(c => c.kind === "span");
    if (!parts.length || parts.some(c => !literalText(c) || locked(c))) return [];
    const strings = parts.map(c => raw(c, "content").slice(1, -1));
    const repaired = repairBidi(strings.join(""));
    let start = 0;
    return parts.flatMap((c, i) => {
      const end = start + Array.from(strings[i]).length;
      const value = repaired.slice(start, end).join("");
      start = end;
      return value === strings[i] ? [] : [prop(c, "content", quote(value))];
    });
  }
  // An unexpected script warrants review. A script alone cannot identify a language.
  const scripts = [
    ["Arab", "Arabic", /\p{Script=Arabic}/u],
    ["Hebr", "Hebrew", /\p{Script=Hebrew}/u],
    ["Deva", "Devanagari", /\p{Script=Devanagari}/u],
    ["Beng", "Bengali", /\p{Script=Bengali}/u],
    ["Cyrl", "Cyrillic", /\p{Script=Cyrillic}/u],
    ["Grek", "Greek", /\p{Script=Greek}/u],
  ];
  function unexpectedScript(text, tag) {
    if (!tag || !Intl.Locale) return null;
    let expected;
    try { expected = new Intl.Locale(tag).maximize().script; }
    catch { return null; }
    if (!expected) return null;
    const letters = (text || "").replace(/[^\p{L}]/gu, "");
    return scripts.find(([code, , pattern]) => code !== expected && pattern.test(letters))?.[1];
  }
  function languageValue(tag) {
    requireThat(/^[a-z]{2,8}(-[a-z0-9]{1,8})*$/i.test(tag) && !/^und(-|$)/i.test(tag),
      "Enter a defined language tag such as ar, he or en-GB.");
    return quote(tag);
  }
  function spanSettings(b) {
    requireThat(b && !locked(b), "Unlock this span before editing.");
    const fields = [
      ["text-orientation", "Vertical orientation (blank inherits)", ["", "upright", "mixed", "sideways", "sideways-phrase"], raw(b, "text-orientation")],
      ["ruby", "Ruby reading (CJK text)", "text", raw(b, "ruby").slice(1, -1)],
      ["footnote", "Footnote (requires a footnotes frame, blank removes)", "text", raw(b, "footnote").slice(1, -1)],
      ["language", "Language (blank inherits)", "text", raw(b, "language").slice(1, -1)],
      ["direction", "Direction", ["", "auto", "ltr", "rtl"], raw(b, "direction")],
      ["hyphens", "Hyphenation (blank inherits)", ["", "manual", "auto"], raw(b, "hyphens")],
      ...fontFields(b),
      ["font-features", "OpenType features", "text", raw(b, "font-features").slice(1, -1)],
      ["font-weight", "Weight (blank inherits)", "text", raw(b, "font-weight")],
      ["font-family", "Font family", "text", raw(b, "font-family").slice(1, -1)],
    ];
    const snapshot = source;
    options("Style span " + b.id, fields, v => {
      requireThat(snapshot === source, "Preview changed. Reopen span settings.");
      const edits = [];
      for (const [key, , , old] of fields) {
        const value = v[key].trim();
        if (value === old) continue;
        if (key === "font-weight" && value)
          requireThat(/^(normal|bold|[1-9]\d{0,2}|1000)$/.test(value), "Use normal, bold or a weight from 1 to 1000.");
        const literal = ["text-orientation", "direction", "font-weight", "hyphens", "font-optical-sizing", "font-kerning"].includes(key) ? value : key === "language" && value ? languageValue(value) : quote(value);
        edits.push(prop(b, key, value ? literal : null));
      }
      if (edits.length) return commit(edits, [parent(b).id]);
    });
  }
  byId("spanEdit").onchange = e => {
    const b = blocks[Number(e.target.value)];
    e.target.value = "";
    run(() => spanSettings(b));
  };
  function linkDescription(text) {
    requireThat(readableLabel(text) && !repairBidi(text).includes(""), "Enter a readable description with balanced controls.");
    return quote(text.trim());
  }
  function fixFinding(b, fix) {
    requireThat(b && !locked(b), "Unlock the object before editing.");
    if (fix === "order") return byId("readingOrder").click();
    if (fix === "table") return properties(b);
    const snapshot = source;
    const save = (key, value) => {
      requireThat(snapshot === source, "Page changed. Reopen accessibility review.");
      return commit([prop(b, key, value)], [b.kind === "span" ? parent(b).id : b.id]);
    };
    if (fix === "bidi") {
      const edits = bidiEdits(b);
      requireThat(edits.length, "Edit generated text in its source.");
      return options("Remove unmatched controls in " + b.id + "?", [], () => {
        requireThat(snapshot === source, "Page changed. Reopen accessibility review.");
        return commit(edits, [b.id]);
      });
    }
    if (fix.startsWith("paragraph ")) return options("Readable paragraph in " + b.id, [
      ["content", "Paragraph text", "text", ""],
    ], v => {
      requireThat(readableLabel(v.content) && !repairBidi(v.content).includes(""), "Enter readable text with balanced controls.");
      const parts = raw(b, "content").slice(1, -1).split(/(\r\n|[\r\n\x85\u2029])/u);
      const pos = 2 * Number(fix.split(" ")[1]);
      requireThat(pos < parts.length && !readableLabel(parts[pos]), "Reopen accessibility review.");
      parts[pos] = v.content;
      return save("content", quote(parts.join("")));
    });
    if (fix === "link") return options("Describe the destination of " + b.id, [
      ["link-description", "PDF link description", "text", raw(b, "link-description").slice(1, -1)],
    ], v => save("link-description", linkDescription(v["link-description"])));
    if (fix === "label") return options("Readable label for " + b.id, [
      ["content", "Label", "textarea", ""],
    ], v => {
      requireThat(readableLabel(v.content), "Enter a visible label.");
      return save("content", quote(v.content));
    });
    if (fix.startsWith("heading ")) return options("Heading level for " + b.id, [
      ["level", "Level", "number", Number(fix.split(" ")[1]), 1, 6],
    ], v => save("heading-level", v.level));
    if (fix === "font") return options("Font coverage for " + b.id, [
      ["family", "Installed font family", "text", ""],
    ], v => {
      requireThat(v.family.trim(), "Enter a font that covers the script.");
      return save("font-family", quote(v.family.trim()));
    });
    if (fix === "alt") return options("Describe " + b.id, [
      ["purpose", "Purpose", ["Informative", "Decorative"], "Informative"],
      ["alt", "Alternative text", "textarea", repairBidi(raw(b, "alt").slice(1, -1)).join("")],
    ], v => {
      const alt = v.alt.trim();
      requireThat(!repairBidi(alt).includes(""), "Close unmatched bidi controls.");
      requireThat(v.purpose === "Decorative" || readableLabel(alt), "Describe the object or select Decorative.");
      requireThat(v.purpose !== "Decorative" || !alt, "Clear the description to mark decorative.");
      return save("alt", quote(alt));
    });
    if (fix === "language") return options("Language of " + b.id, [
      ["language", "Language tag", "text", raw(b, "language").slice(1, -1)],
    ], v => save("language", languageValue(v.language.trim())));
    return options("Improve contrast of " + b.id, [
      ["fill", "Suggested text colour", "color", fix],
    ], v => save("fill", v.fill));
  }
  function accessibility(pages, page) {
    const issues = [], behind = [], ranks = new Set();
    // A fragment in a linked destination still belongs to its original span.
    const authoredSpans = new Map(blocks.filter(b => b.kind === "span" && b.id).map(b => [b.id, b]));
    const add = (n, text, fix, block = index.get(n.id)) => issues.push({ id: n.id, text, fix, block });
    const visible = (n) => n.visible !== false && n.opacity !== 0 && !n.is_plate;
    const nodes = (p) => p.layers.filter(visible).flatMap(l => l.nodes.filter(visible));
    let heading = 0;
    for (let i = 0; i <= page; i++) {
      // Prior pages can have different source blocks. Read their compiled
      // headings so transitions between pages are checked in logical order.
      const headings = (n) => !visible(n) ? [] : n.text?.bookmark_level ? [n] : (n.children || []).flatMap(headings);
      const items = nodes(pages[i]).flatMap(i === page ? readable : headings);
      items.sort((a, b) => (a.reading_order ?? Infinity) - (b.reading_order ?? Infinity));
      for (const n of items) {
        const level = n.text?.bookmark_level;
        if (level && i === page && level > heading + 1) add(n, "Skipped heading level before H" + level, "heading " + (heading + 1));
        if (level) heading = level;
        if (i !== page) continue;
        if (n.reading_order && ranks.has(n.reading_order)) add(n, "Duplicate reading position " + n.reading_order, "order");
        ranks.add(n.reading_order);
        if (["image", "barcode", "qrcode"].includes(n.kind) && n.alt == null)
          add(n, "Add a description or mark decorative with empty alt text.", "alt");
        if (n.alt && !readableLabel(n.alt)) add(n, "Description has no visible characters.", "alt");
        if (n.children?.some(c => c.cell?.[0] === 1 && !readableLabel(c.text?.content)))
          add(n, "Provide a label for each table header.", "table");
        const reading = n.inline_direction ? n.children.map(c => c.reading_text).join("") :
          n.reading_text ?? n.text?.content ?? n.alt ?? "";
        if (n.inline_direction) {
          const frame = index.get(n.id);
          const spans = new Map((frame ? children(frame) : []).filter(b => b.kind === "span").map(b => [b.id, b]));
          // Locate fragments in literal spans in order. This disambiguates
          // repeated invisible characters in neighbouring paragraphs.
          const cursors = new Map();
          const paragraphs = [];
          for (const part of n.children) {
            const span = spans.get(part.id.replace(/__\d+$/, ""));
            if (!paragraphs.length || part.paragraph_direction)
              paragraphs.push({ span, visible: false, fix: null });
            const paragraph = paragraphs.at(-1);
            paragraph.visible ||= readableLabel(part.reading_text);
            if (!span || locked(span)) continue;
            if (!cursors.has(span)) {
              if (!literalText(span)) continue;
              const text = raw(span, "content").slice(1, -1);
              cursors.set(span, { text, parts: text.split(/\r\n|[\r\n\x85\u2029]/u), pos: 0, index: 0 });
            }
            const cursor = cursors.get(span);
            if (!cursor) continue;
            const word = part.discretionary_hyphen ? part.text.content.slice(0, -1) : part.text.content;
            const start = cursor.text.indexOf(word, cursor.pos);
            const gap = cursor.text.slice(cursor.pos, start);
            if (start < 0 || gap.replaceAll("\u00ad", "").trim()) {
              cursors.set(span, null);
              continue;
            }
            cursor.pos = start + word.length;
            cursor.index += gap.split(/\r\n|[\r\n\x85\u2029]/u).length - 1;
            if (!paragraph.visible && !paragraph.fix && !readableLabel(cursor.parts[cursor.index])) {
              paragraph.span = span;
              paragraph.fix = cursor.parts.length === 1 ? "label" : "paragraph " + cursor.index;
            }
          }
          paragraphs.forEach(({ span, visible, fix }, i) => {
            if (!visible) add(n, "Provide readable text in paragraph " + (i + 1) + ".", fix, span || frame);
          });
        }
        if (repairBidi(reading).includes("")) {
          const block = index.get(n.id);
          const fix = n.alt && !n.text ? "alt" : bidiEdits(block).length ? "bidi" : null;
          add(n, "Close unmatched bidi controls within the paragraph.", fix);
        }
        const run = n.text || n.children?.[0]?.text;
        if (!run) continue;
        if (index.get(n.id)?.props.href) {
          const description = run.link_description;
          if (description && (!readableLabel(description) || repairBidi(description).includes("")))
            add(n, "Repair the PDF link description.", "link");
          else if (!description && /^(click here|here|read more|more|learn more|link|https?:\/\/\S+)[.!…]?$/iu.test(run.content.trim()))
            add(n, "Describe the destination of this generic link.", "link");
        }
        if ((run.bookmark_level || run.href || run.link_page) && !readableLabel(run.content))
          add(n, "Provide a readable heading or link label.", literalText(index.get(n.id)) ? "label" : null);
        if (!n.inline_direction && (run.missing_glyphs || n.children?.some(c => c.text?.missing_glyphs)))
          add(n, "Choose a font covering every character.", "font");
        if (/^und(-|$)/i.test(n.language)) add(n, "Set a defined text language.", "language");
        const script = !n.inline_direction && n.text && unexpectedScript(reading, n.language);
        if (script) add(n, "Review " + n.language + " for " + script + " text.", "language");
        if (run.direction === "rtl" && !n.language) add(n, "Check that the document language matches this RTL text.", "language");
      }
    }
    for (const layer of pages[page].layers.filter(visible)) {
      for (const n of layer.nodes.filter(visible)) {
        const t = n.text || (n.reading_text && n.children?.[0]?.text);
        if (t?.content.trim()) {
          const result = contrast(n.text ? n : { ...n, fill: n.children[0].fill }, behind);
          const size = Math.round(t.font_size_pt * 1000) / 1000;
          const minimum = size >= 18 || (t.font_weight >= 700 && size >= 14) ? 3 : 4.5;
          if (!result || layer.opacity < 1 || layer.blend !== "normal")
            add(n, "Check contrast manually on this background.");
          else if (result.ratio < minimum) add(n, "Contrast " + result.ratio.toFixed(2) + "∶1 is below " + minimum + "∶1.", result.fill);
        }
        if (n.inline_direction) {
          const frame = index.get(n.id);
          if (!frame) {
            behind.push(n);
            continue;
          }
          const authored = authoredSpans;
          const seen = new Set(), missing = new Set(), languages = new Set();
          for (const c of n.children) {
            const id = c.id.replace(/__\d+$/, "");
            if (c.text.missing_glyphs && authored.has(id) && !missing.has(id)) {
              add(n, "Choose a font for missing characters in " + id + ".", "font", authored.get(id));
              missing.add(id);
            }
            if (!languages.has(id) && authored.has(id)) {
              const script = unexpectedScript(c.text.content, c.language);
              if (script || /^und(-|$)/i.test(c.language) || (!c.language && c.text.direction === "rtl")) {
                const note = script ? "Review " + c.language + " for " + script + " text in " : "Check the language of span ";
                add(n, note + id + ".", "language", authored.get(id));
                languages.add(id);
              }
            }
            if (seen.has(id)) continue;
            seen.add(id);
            const span = authored.get(id);
            if (!span) continue;
            const result = contrast({ ...n, fill: c.fill }, behind);
            const size = Math.round(c.text.font_size_pt * 1000) / 1000;
            const minimum = size >= 18 || (c.text.font_weight >= 700 && size >= 14) ? 3 : 4.5;
            if (!result || layer.opacity < 1 || layer.blend !== "normal")
              add(n, "Check contrast manually for span " + id + ".");
            else if (result.ratio < minimum)
              add(n, "Low contrast for span " + id + " (" + result.ratio.toFixed(2) + "∶1).", result.fill, span);
          }
        }
        behind.push(layer.opacity < 1 || layer.blend !== "normal" ? { ...n, opacity: 0.5 } : n);
      }
    }
    const button = byId("accessibility");
    button.textContent = "Accessibility (" + issues.length + ")";
    button.onclick = () => {
      options("Page accessibility", [], () => {});
      const body = dialog.querySelector("section");
      body.id = "accessReview";
      const summary = document.createElement("p");
      summary.textContent = (issues.length ? "Select a finding to inspect the object. " : "No automatic findings. ") +
        "Contrast estimates assume white paper. Review reading order, backgrounds and descriptions manually.";
      body.append(summary);
      for (const { id, text, fix, block } of issues.slice(0, 200)) {
        const item = document.createElement("button");
        item.type = "button";
        item.textContent = id + " — " + text;
        item.onclick = () => {
          dialog.close();
          choose([id]);
          const el = Array.from(canvasFrame.querySelectorAll("[id]")).find(el => el.id === id);
          el?.scrollIntoView({ block: "nearest" });
        };
        body.append(item);
        if (fix && block && !locked(block)) {
          const apply = document.createElement("button");
          apply.type = "button";
          apply.className = "accessFix";
          apply.textContent = "Fix " + block.id + (fix.startsWith("#") ? " contrast" : " " + fix);
          apply.onclick = () => {
            body.removeAttribute("id");
            dialog.close();
            run(() => fixFinding(block, fix));
          };
          body.append(apply);
        }
      }
      if (issues.length > 200) summary.textContent += " Showing the first 200 findings.";
      body.querySelector("button")?.focus();
      dialog.addEventListener("close", () => body.removeAttribute("id"), { once: true });
    };
  }
  function readable(n) {
    if (n.visible === false || n.opacity === 0) return [];
    const b = index.get(n.id);
    if (b?.kind === "table" || b?.kind === "text" ||
        (b && (n.alt || (["image", "barcode", "qrcode"].includes(n.kind) && n.alt !== "")))) return [n];
    return (n.children || []).flatMap(readable);
  }
  byId("readingOrder").onclick = () => run(() => {
    requireThat(readingItems.length, "No editable reading items on this page.");
    const original = readingItems.slice(), snapshot = source;
    const items = original.slice().sort((a, b) => (a.reading_order ?? Infinity) - (b.reading_order ?? Infinity));
    const list = document.createElement("select");
    list.id = "readingList";
    list.size = Math.min(10, Math.max(3, items.length));
    list.setAttribute("aria-label", "Objects in PDF reading order");
    list.setAttribute("aria-keyshortcuts", "Alt+ArrowUp Alt+ArrowDown");
    let reset = false;
    options("Reading order", [], () => {
      requireThat(snapshot === source, "Page changed. Reopen reading order.");
      const edits = [];
      items.forEach((n, i) => {
        const b = index.get(n.id), value = reset ? null : String(i + 1);
        if ((value || "") === raw(b, "reading-order")) return;
        requireThat(!locked(b), "Unlock " + n.id + " before changing its position.");
        edits.push(prop(b, "reading-order", value));
      });
      if (edits.length) return commit(edits, [list.value]);
    });
    const body = dialog.querySelector("section");
    const help = document.createElement("p");
    help.textContent = "Move items with Alt + ↑ or ↓. Artwork stays in place.";
    body.append(help, list);
    function button(id, label, fn) {
      const el = document.createElement("button");
      el.type = "button";
      el.id = id;
      el.textContent = label;
      el.onclick = fn;
      body.append(el);
      return el;
    }
    const earlier = button("readEarlier", "Move earlier", () => move(-1));
    const later = button("readLater", "Move later", () => move(1));
    button("readReset", "Use source order", () => {
      reset = true;
      items.splice(0, items.length, ...original);
      render(0);
    });
    let highlighted;
    function highlight() {
      earlier.disabled = list.selectedIndex <= 0;
      later.disabled = list.selectedIndex >= items.length - 1;
      highlighted?.classList.remove("readingFocus");
      highlighted = Array.from(canvasFrame.querySelectorAll("[id]")).find(el => el.id === list.value);
      highlighted?.classList.add("readingFocus");
    }
    function render(i) {
      list.replaceChildren(...items.map((n, j) =>
        new Option((j + 1) + ". " + n.id + "  " + (n.reading_text || n.text?.content || n.alt || "").slice(0, 42), n.id)));
      list.selectedIndex = i;
      highlight();
      list.focus();
    }
    function move(step) {
      const i = list.selectedIndex, j = i + step;
      if (j < 0 || j >= items.length) return;
      reset = false;
      [items[i], items[j]] = [items[j], items[i]];
      render(j);
    }
    list.onchange = highlight;
    list.onkeydown = (e) => {
      if (e.altKey && ["ArrowUp", "ArrowDown"].includes(e.key)) {
        e.preventDefault();
        move(e.key === "ArrowUp" ? -1 : 1);
      }
    };
    dialog.addEventListener("close", () => highlighted?.classList.remove("readingFocus"), { once: true });
    render(0);
  });
  function load(j, pages) {
    blocks = j.blocks || [];
    library = j.styles;
    masterPrefix = j.masterPrefix || "";
    byId("sharedStyles").hidden = library?.insert == null;
    source = renderedSource;
    pageId = j.page_id;
    const sheet = library?.sheets.find(p => p.id === pageId);
    assignedMaster = !sheet?.ambiguous && sheet?.master;
    byId("masterPagesButton").hidden = !sheet || !!j.editingMaster;
    const mode = byId("editMaster");
    mode.hidden = !assignedMaster;
    mode.textContent = j.editingMaster ? "Finish master · " + assignedMaster : "Edit master · " + (assignedMaster || "");
    mode.setAttribute("aria-pressed", String(!!j.editingMaster));
    trimBox = pages[j.page].trim_box;
    adding = false;
    byId("selectMore").setAttribute("aria-pressed", "false");
    index = new Map(blocks.filter((b) => b.id).map((b) => [b.id, b]));
    readingItems = pages[j.page].layers
      .filter(l => l.visible !== false && l.opacity !== 0 && !l.is_plate)
      .flatMap(l => l.nodes.flatMap(readable));
    const spans = byId("spanEdit");
    spans.replaceChildren(new Option("Edit span", ""));
    blocks.forEach((b, i) => {
      if (b.kind === "span" && b.id) spans.add(new Option(parent(b).id + " / " + b.id, String(i)));
    });
    spans.hidden = spans.length === 1;
    accessibility(pages, j.page);
    const layers = blocks.filter((b) => b.kind === "layer" && b.id);
    const picker = byId("layerPick"),
      prev = picker.value;
    picker.replaceChildren(...layers.map((b) => new Option(b.id, b.id)));
    if (layers.some((b) => b.id === prev)) picker.value = prev;
    picker.hidden = byId("layerAction").hidden = !layers.length;
    byId("addShape").disabled = !j.canInsert;
    allText = j.editingMaster ? blocks.filter(b => b.kind === "text").map(authoredId) : pages.flatMap((p) =>
      p.layers.flatMap((l) => l.nodes.filter((n) => n.kind === "text").map((n) => n.id)),
    );
    const fixed = new Set(blocks.filter(locked).map((b) => b.id));
    for (const id of fixed) editable.delete(id);
    j.resizable = j.resizable.filter((id) => !fixed.has(id));
    message(j.editingMaster ? "Editing shared artwork on all assigned pages." : "");
    view();
    for (const el of svg()?.querySelectorAll("[id]") || []) {
      const kind = index.get(el.id)?.kind;
      if (kind === "text" || kind === "table") {
        el.style.pointerEvents = "bounding-box";
        // Generated runs and cells belong to one source object.
        for (const part of el.querySelectorAll("[id]")) part.style.pointerEvents = "none";
      }
    }
    svg()?.addEventListener(
      "pointerdown",
      (e) => {
        const el = e.target.closest("[id]");
        if (!el || !index.has(el.id) || !framePositions.has(el.id)) return;
        if (e.shiftKey || adding) {
          e.stopPropagation();
          toggle(el.id);
        } else if (!editable.has(el.id)) inspectObject(el.id);
      },
      true,
    );
  }
  function moved(st) {
    guidesOff();
    if (selected.length < 2 && index.get(st.id)?.kind !== "line") return false;
    run(() => commit(selection().flatMap((b) => translate(b, st.curX - st.origX, st.curY - st.origY))));
    return true;
  }
  return {
    load,
    select,
    smart,
    guidesOff,
    moved,
    keep: (id) => selected.length > 1 && selected.includes(id),
    pick: (id) => (adding ? toggle(id) : inspectObject(id)),
  };
})();
