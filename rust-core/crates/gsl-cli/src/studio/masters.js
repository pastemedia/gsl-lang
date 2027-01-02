// Authored pages own the assignments. Generated continuations have no editable
// page declaration and inherit only the compiler's repeating fields.
function masterOptions({library, pageId, items, dialog, options, prop, locked, nodeText, requireThat, save}) {
  const {masters, sheets, documentAt} = library;
  const current = sheets.find(p => p.id === pageId);
  const actions = [];
  if (masters.length) actions.push("Assign", "Remove assignment");
  if (items.length) actions.push("Create from selection");
  actions.push("Create blank");
  options("Master pages", [
    ["masterAction", "Action", actions, actions[0]],
    ["masterName", "Master", masters, current.master || masters[0] || ""],
    ["newMaster", "Name", "text", ""],
  ], async values => {
    const creating = values.masterAction.startsWith("Create");
    const remove = values.masterAction === "Remove assignment";
    const move = values.masterAction === "Create from selection";
    const name = creating ? values.newMaster.trim() : values.masterName;
    const targets = sheets.filter((_, i) => checks[i].checked);
    requireThat(targets.length, "Select at least one authored page.");
    const edits = [];
    if (creating) {
      requireThat(/^[a-zA-Z_][\w-]*$/.test(name), "Enter a name such as letterhead.");
      requireThat(!masters.includes(name), "Choose a new master name.");
      if (move) {
        requireThat(targets.includes(current), "Keep the current page selected when moving artwork.");
        requireThat(items.every(b => b.parent === 0 && !locked(b) && b.kind !== "layer"),
          "Choose unlocked artwork directly on the page, outside groups and explicit layers.");
        for (const b of items) edits.push([b.start, b.end, ""]);
      }
      const art = move ? items.map(nodeText).join("\n  ") : "";
      edits.push([documentAt, documentAt, "@master " + name + " {\n  " + art + "\n}\n\n"]);
    }
    for (const sheet of targets) {
      requireThat(!sheet.ambiguous, "Use one literal master name on " + sheet.id + ".");
      if (remove ? sheet.master : sheet.master !== name)
        edits.push(prop(sheet, "master", remove ? null : name));
    }
    await save(edits);
  });
  const controls = dialog.querySelector("form").elements;
  const panel = document.createElement("fieldset");
  panel.id = "masterPages";
  panel.innerHTML = '<legend>Authored pages</legend><button type="button">Current</button> <button type="button">All</button> <button type="button">Unassigned</button><div></div>';
  const checks = sheets.map(sheet => {
    const row = document.createElement("label");
    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = sheet === current;
    row.append(check, sheet.id + " — " + (sheet.master || "No master"));
    panel.querySelector("div").append(row);
    return check;
  });
  panel.querySelectorAll("button").forEach((button, action) => {
    button.onclick = () => checks.forEach((check, i) => {
      check.checked = action === 0 ? sheets[i] === current : action === 1 || !sheets[i].master;
    });
  });
  const note = document.createElement("p");
  dialog.querySelector("section").append(panel, note);
  function refresh() {
    const action = controls.masterAction.value;
    controls.masterName.parentElement.hidden = action !== "Assign";
    controls.newMaster.parentElement.hidden = !action.startsWith("Create");
    note.textContent = action === "Remove assignment"
      ? "Remove shared artwork from the checked pages. The master stays in the document."
      : (action === "Create from selection" ? "Move the selection behind page artwork. " : "") +
        "Replace the master on the checked pages. Choose Edit master on an assigned page to change shared artwork.";
  }
  controls.masterAction.onchange = refresh;
  refresh();
}
