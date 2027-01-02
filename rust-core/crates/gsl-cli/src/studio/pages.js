// Preview pages in reading order, independent of the active canvas and history.
const pageBrowser = (() => {
  const open = document.createElement("button");
  open.id = "browsePages";
  open.textContent = "Browse pages";
  open.hidden = true;
  open.setAttribute("aria-haspopup", "dialog");
  document.getElementById("pageControl").after(open);
  const warnings = document.createElement("select");
  warnings.id = "overflowFrames";
  warnings.hidden = true;
  warnings.setAttribute("aria-label", "Find overflowing text");
  open.after(warnings);
  let overflow = [];
  warnings.onchange = async () => {
    const entry = warnings.selectedOptions[0];
    if (!entry?.value || renderedSource !== editor.value) return;
    const {id, page} = entry.dataset;
    warnings.selectedIndex = 0;
    stopPlayback();
    showTab("preview");
    if (pageInput.value !== page) {
      const revision = renderedRevision;
      await compileViaServerOrOffline(Number(page));
      if (revision !== renderedRevision || pageInput.value !== page || editor.value !== renderedSource) return;
    }
    if (id && framePositions.has(id)) {
      inspectObject(id);
      canvasFrame.querySelector(".inspected")?.scrollIntoView({block:"nearest", inline:"nearest"});
    }
  };
  const dialog = document.createElement("dialog");
  dialog.id = "pageBrowser";
  dialog.setAttribute("aria-labelledby", "pagesTitle");
  dialog.innerHTML = `
    <header>
      <strong id="pagesTitle">Pages</strong>
      <div class="toolbar">
        <button id="pageGrid" aria-pressed="true">Thumbnails</button>
        <button id="pagePairs" aria-pressed="false">Facing pages</button>
      </div>
      <button id="closePages">Close</button>
    </header>
    <div id="pageImages" aria-label="Choose a page"></div>
    <footer>
      <button id="prevPages">Previous</button>
      <output role="status"></output>
      <button id="nextPages">Next</button>
    </footer>`;
  document.body.append(dialog);
  const get = id => dialog.querySelector("#" + id);
  const images = get("pageImages"), status = dialog.querySelector("output");
  const previous = get("prevPages"), next = get("nextPages");
  let request, snapshot, current, cursor, first, last, facing = false;
  function valid() {
    return dialog.open && snapshot.source === editor.value && snapshot.source === renderedSource &&
      snapshot.time === Number(timeInput.value) && snapshot.variant === variantInput.value.trim();
  }
  function card(page) {
    const button = document.createElement("button");
    button.dataset.index = page.index;
    if (page.index === current) button.setAttribute("aria-current", "page");
    const img = document.createElement("img");
    img.src = page.image;
    img.alt = "";
    const name = document.createElement("span");
    name.textContent = (page.index + 1) + " · " + page.id;
    button.title = name.textContent;
    const kind = document.createElement("small");
    kind.textContent = page.authored ? "Authored" : "Generated";
    const issues = overflow[page.index];
    if (issues?.length) {
      kind.textContent += " · " + issues.length + " overflow";
      kind.className = "overflowWarning";
    }
    button.append(img, name, kind);
    button.onfocus = () => { cursor = page.index; };
    button.onclick = () => {
      if (!valid()) return dialog.close();
      dialog.close();
      showTab("preview");
      if (current === page.index) return;
      pageInput.value = String(page.index);
      pageInput.dispatchEvent(new Event("change"));
    };
    return button;
  }
  async function show(index, spread) {
    if (!valid()) return dialog.close();
    cursor = index;
    facing = spread;
    get("pageGrid").setAttribute("aria-pressed", String(!facing));
    get("pagePairs").setAttribute("aria-pressed", String(facing));
    images.classList.toggle("facing", facing);
    images.replaceChildren();
    images.setAttribute("aria-busy", "true");
    previous.disabled = next.disabled = true;
    status.textContent = "Rendering pages…";
    request?.abort();
    const controller = request = new AbortController();
    try {
      const response = await fetch("/api/pages", {
        method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({...snapshot, page:index, facing}), signal:controller.signal,
      });
      const result = await response.json();
      if (controller.signal.aborted || !valid()) return;
      if (!result.ok) throw Error(result.error);
      const {pages, count} = result;
      if (count !== pageInput.options.length ||
          pages.some(page => pageInput.options[page.index]?.textContent !== page.id))
        throw Error("Page list changed. Reopen the page browser.");
      first = pages[0].index;
      last = pages.at(-1).index;
      previous.disabled = first === 0;
      next.disabled = last + 1 === count;
      const range = first === last ? String(first+1) : (first+1) + "–" + (last+1);
      status.textContent = range + " of " + count;
      images.replaceChildren(...pages.map(card));
      images.children[index - first].focus();
    } catch (err) {
      if (!controller.signal.aborted) status.textContent = err.message;
    } finally {
      if (controller === request) images.removeAttribute("aria-busy");
    }
  }
  get("closePages").onclick = () => dialog.close();
  dialog.onclose = () => {
    if (dialog.open) return;
    request?.abort();
    images.replaceChildren();
    snapshot = null;
  };
  get("pageGrid").onclick = () => show(cursor, false);
  get("pagePairs").onclick = () => show(cursor, true);
  previous.onclick = () => show(first - 1, facing);
  next.onclick = () => show(last + 1, facing);
  dialog.onkeydown = e => {
    // Keep Studio's object shortcuts out of the modal.
    e.stopPropagation();
    if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      show(e.key === "Home" ? 0 : pageInput.options.length - 1, facing);
    } else if (e.key === "PageUp" || e.key === "PageDown") {
      e.preventDefault();
      (e.key === "PageUp" ? previous : next).click();
    } else if (images.contains(e.target) && ["ArrowLeft", "ArrowRight"].includes(e.key)) {
      e.preventDefault();
      const target = cursor + (e.key === "ArrowLeft" ? -1 : 1);
      if (target < first) previous.click();
      else if (target > last) next.click();
      else images.children[target - first].focus();
    }
  };
  open.onclick = () => {
    stopPlayback();
    if (renderedSource !== editor.value) return;
    snapshot = {source:renderedSource, time:Number(timeInput.value), variant:variantInput.value.trim()};
    current = Number(pageInput.value);
    dialog.showModal();
    show(current, facing);
  };
  return {
    reset() {
      open.hidden = warnings.hidden = true;
      if (dialog.open) dialog.close();
    },
    load(count, issues) {
      open.hidden = count < 2;
      overflow = issues;
      const options = overflow.flatMap((ids, page) => ids.map(id => {
        const option = new Option("Page " + (page+1) + " · " + (id || "Unnamed text"));
        option.dataset.page = page;
        option.dataset.id = id;
        return option;
      }));
      warnings.hidden = !options.length;
      warnings.replaceChildren(new Option("Text overflow (" + options.length + ")", ""));
      for (const option of options) warnings.append(option);
    },
  };
})();
