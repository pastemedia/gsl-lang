// Build edits against the compiler's UTF-16 ranges. Source order matters for
// repeated rules, while the order of names in a class attribute does not.
function openStyles({library, items, dialog, options, raw, prop, quote, locked, requireThat, save}) {
  const {rules, insert} = library;
  const names = [...new Set(rules.filter(r => r.selector.startsWith(".")).map(r => r.selector.slice(1)))];
  const modes = [];
  if (items.length && names.length) modes.push("Apply class", "Remove class");
  if (rules.length) modes.push("Edit rule");
  modes.push("New class");
  const colour = v => /^#[\da-f]{6}$/i.test(v);
  const range = (min, max) => v => /^-?\d+(?:\.\d+)?$/.test(v) && +v >= min && +v <= max;
  const fields = [
    ["fill", "Fill", colour, "#RRGGBB"],
    ["stroke", "Stroke", v => v === "none" || colour(v), "#RRGGBB or none"],
    ["stroke-width", "Stroke width", v => range(0,10000)(v), "mm", "mm"],
    ["opacity", "Opacity", range(0,1), "0 to 1"],
    ["font-family", "Family", v => !/["\\{}\r\n]/.test(v), "Font family", "quoted"],
    ["font-size", "Size", range(0.1,1000), "pt", "pt"],
    ["font-weight", "Weight", v => /^(normal|bold|[1-9]\d{0,2}|1000)$/.test(v), "1 to 1000"],
    ["line-height", "Line height", range(0.5,5), "0.5 to 5"],
    ["letter-spacing", "Tracking", range(-100,100), "pt", "pt"],
    ["text-align", "Alignment", v => /^(start|end|left|center|right|justify)$/.test(v), "start, end, left, center, right, justify"],
    ["language", "Language", v => /^[a-z]{2,8}(-[a-z0-9]{1,8})*$/i.test(v), "Language tag", "quoted"],
    ["direction", "Direction", v => /^(auto|ltr|rtl)$/.test(v), "auto, ltr, rtl"],
  ];
  function decode(b, [key,, valid,, unit]) {
    if (!b || !b.props[key]) return "";
    if (b.duplicates?.[key]) return null;
    let value = raw(b, key);
    if (unit === "quoted") {
      if (!/^"[^"]+"$/.test(value)) return null;
      value = value.slice(1, -1);
    } else if (unit) {
      if (!value.endsWith(unit)) return null;
      value = value.slice(0, -unit.length);
    }
    return valid(value) ? value : null;
  }
  function classes(b) {
    const value = raw(b, "class");
    if (!value) return [];
    if (b.duplicates?.class || !/^(?:"[\w\s-]*"|[\w-]+(?:\s+[\w-]+)*)$/.test(value)) return null;
    return value.replaceAll('"', "").trim().split(/\s+/).filter(Boolean);
  }
  const member = (b, name) => classes(b)?.includes(name);
  const first = items[0];
  const initial = names.find(n => first && member(first, n)) || names[0];
  const labels = rules.map((r,i) => (i+1) + ". " + r.selector + " · line " + r.line);
  const priority = rule => rule.selector.startsWith("#") ? 2 : rule.selector.startsWith(".") ? 1 : 0;
  const matching = first ? rules.filter(r => r.selector === first.kind || r.selector === "#" + (first.authoredId || first.id) ||
      (r.selector.startsWith(".") && member(first, r.selector.slice(1))))
      .sort((a, b) => priority(a) - priority(b)) : [];
  const preferred = matching.at(-1);
  const keys = fields.map(f => f[0]);
  const updates = new Map();
  options("Shared styles", [
    ["styleMode", "Action", modes, modes[0]],
    ["styleClass", "Class", names, initial || ""],
    ["styleRule", "Selector", labels, labels[rules.indexOf(preferred)] || labels[0] || ""],
    ["styleName", "New class name", "text", ""],
    ["styleLocal", "Local properties", ["Keep overrides", "Clear matching overrides"], "Keep overrides"],
    ...fields.map(([key, label]) => [key, label, "text", ""]),
  ], async v => {
    const edits = [];
    const creating = v.styleMode === "New class";
    const editing = v.styleMode === "Edit rule";
    const removing = v.styleMode === "Remove class";
    const name = creating ? v.styleName.trim() : v.styleClass;
    const definitions = rules.filter(r => r.selector === "." + name);
    const changed = new Map();
    if (creating || editing) {
      const rule = rules[labels.indexOf(v.styleRule)];
      for (const [key, label, valid, hint, unit] of fields) {
        const old = updates.get(key);
        if (old === null || (!creating && v[key] === old)) continue;
        const value = v[key].trim();
        requireThat(!value || valid(value), label + " needs " + hint + ".");
        const literal = !value ? null : unit === "quoted" ? quote(value) : value + (unit || "");
        if (editing) edits.push(prop(rule, key, literal));
        if (literal) changed.set(key, literal);
      }
      if (editing) return save(edits);
      requireThat(/^[a-zA-Z_][\w-]*$/.test(name), "Enter a class name such as chapter-title without the dot.");
      requireThat(!definitions.length, "That class already exists. Choose Edit rule.");
      requireThat(changed.size, "Set at least one style property.");
      const body = Array.from(changed, ([k, value]) => k + ": " + value + ";").join(" ");
      edits.push([insert, insert, "\n  ." + name + " { " + body + " }\n"]);
    }
    for (const b of items) {
      requireThat(!locked(b), "Unlock selected objects before changing their classes.");
      const list = classes(b);
      requireThat(list, "Edit complex class expressions in source.");
      if (removing && list.includes(name)) {
        const keep = list.filter(n => n !== name);
        edits.push(prop(b, "class", keep.length ? quote(keep.join(" ")) : null));
      } else if (!removing && !list.includes(name)) {
        edits.push(prop(b, "class", quote([...list, name].join(" "))));
      }
      if (!removing && v.styleLocal === "Clear matching overrides") {
        for (const field of fields) {
          const key = field[0];
          if (!b.props[key] || !(creating ? changed.has(key) : definitions.some(r => r.props[key]))) continue;
          requireThat(decode(b, field) !== null, "Keep overrides or edit the complex " + key + " declaration in source.");
          edits.push(prop(b, key, null));
        }
      }
    }
    await save(edits);
  });

  const form = dialog.querySelector("form").elements;
  const info = document.createElement("div");
  info.id = "styleInfo";
  const details = document.createElement("details");
  if (items.length === 1) {
    const summary = document.createElement("summary");
    summary.textContent = "Current sources for " + first.id;
    details.append(summary);
    const list = document.createElement("dl");
    for (const key of keys) {
      const owner = first.props[key] ? first : matching.findLast(r => r.props[key]);
      if (!owner) continue;
      const term = document.createElement("dt");
      const value = document.createElement("dd");
      term.textContent = key;
      const label = owner === first ? "Local" : owner.selector + " · line " + owner.line;
      value.textContent = raw(owner, key) + " — " + label;
      list.append(term, value);
    }
    details.hidden = !list.childElementCount;
    details.append(list);
  } else details.hidden = true;
  const sample = document.createElement("div");
  sample.id = "styleSample";
  const note = document.createElement("small");
  note.id = "styleNote";
  form.styleLocal.parentElement.after(info, details, sample, note);
  const pickers = {};
  for (const key of ["fill", "stroke"]) {
    const input = form[key];
    const picker = document.createElement("input");
    picker.type = "color";
    picker.id = "pick-" + key;
    picker.setAttribute("aria-label", "Choose " + key + " colour");
    picker.oninput = () => {
      input.value = picker.value;
      preview();
    };
    const pair = document.createElement("span");
    pair.className = "styleColour";
    input.replaceWith(pair);
    pair.append(input, picker);
    pickers[key] = picker;
  }
  const visible = (key, show) => { form[key].closest("label").hidden = !show; };
  function preview() {
    const value = key => form[key].value.trim();
    for (const [key, picker] of Object.entries(pickers)) {
      picker.disabled = form[key].disabled;
      picker.value = colour(value(key)) ? value(key) : "#000000";
    }
    sample.textContent = "Aa · Tidal waters";
    sample.style.color = colour(value("fill")) ? value("fill") : "#163954";
    sample.style.fontFamily = "";
    sample.style.fontFamily = value("font-family") || "inherit";
    sample.style.fontWeight = value("font-weight") || "normal";
    sample.style.textAlign = value("text-align") || "start";
    sample.style.lineHeight = value("line-height") || "normal";
    sample.style.border = colour(value("stroke")) ? "2px solid " + value("stroke") : "none";
    sample.style.fontSize = Math.min(36, Math.max(8, Number(value("font-size")) || 18)) + "pt";
    sample.style.letterSpacing = (Number(value("letter-spacing")) || 0) + "pt";
    sample.dir = value("direction") || "auto";
    sample.lang = value("language");
  }
  function refresh() {
    const mode = form.styleMode.value;
    const creating = mode === "New class", editing = mode === "Edit rule";
    const defining = creating || editing;
    visible("styleClass", !defining);
    visible("styleRule", editing);
    visible("styleName", creating);
    visible("styleLocal", items.length && (creating || mode === "Apply class"));
    const name = form.styleClass.value;
    const matches = rules.filter(r => r.selector === "." + name);
    const active = editing ? rules[form.styleRule.selectedIndex] : creating ? first : null;
    const lines = matches.map(r => r.line).join(", ");
    info.textContent = editing ? "Changes affect matching objects throughout the document, including locked objects."
      : creating ? (first ? "Start with local values from " + first.id + ". Apply to " + items.length + " selected." : "Create a reusable document class.")
      : items.filter(b => member(b, name)).length + " of " + items.length + " selected use ." + name + " · Rules on lines " + lines;
    note.textContent = editing ? "Clear a field to remove its declaration. Expressions and unsupported values stay in source."
      : creating ? "Leave fields blank to omit them. Local overrides stay unless you choose to clear them."
      : "Local values and ID rules take priority. Later class rules win ties.";
    for (const field of fields) {
      const [key,,, hint] = field;
      visible(key, defining);
      const owner = defining ? active : matches.filter(r => r.props[key]).at(-1);
      const value = decode(owner, field);
      updates.set(key, value);
      form[key].disabled = value === null && !creating;
      form[key].placeholder = form[key].disabled ? "Edit in source" : hint;
      form[key].value = value || "";
    }
    if (!defining) {
      const props = keys.filter(k => matches.some(r => r.props[k]));
      const local = props.filter(k => items.some(b => b.props[k]));
      if (local.length) info.textContent += " · Overrides on selection include " + local.join(", ");
    }
    preview();
  }
  form.styleMode.onchange = form.styleClass.onchange = form.styleRule.onchange = refresh;
  for (const key of keys) form[key].oninput = preview;
  refresh();
}
