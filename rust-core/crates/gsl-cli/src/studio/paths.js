// Coordinates stay local to the authored path. Keep handles outside the art
// group so clipping, paint and opacity don't affect the editing controls.
function pathOverlay(root, path, segments, save, report, close) {
  const original = path.getAttribute("d");
  const rows = segments.map(row => row.slice());
  const overlay = document.createElementNS(root.namespaceURI, "g");
  overlay.classList.add("pathOverlay");
  root.append(overlay);
  const mapping = root.getScreenCTM().inverse().multiply(path.getScreenCTM());
  const {a, b, c, d, e, f} = mapping;
  overlay.setAttribute("transform", "matrix(" + [a, b, c, d, e, f].join(" ") + ")");
  const matrix = path.getScreenCTM();
  const unit = 1 / Math.hypot(matrix.a, matrix.b);
  const nodes = [], lines = [];
  let drag;
  const data = () => rows.map(row => row.join(" ")).join(" ");
  function shape(tag, attrs) {
    const el = document.createElementNS(root.namespaceURI, tag);
    for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
    overlay.append(el);
    return el;
  }
  function connect(a, b) {
    const line = shape("line", {
      stroke: "#0284c7", "stroke-width": 1.5 * unit, "pointer-events": "none",
    });
    overlay.prepend(line);
    lines.push({line, a, b});
  }
  function draw() {
    for (const {el, row, i} of nodes)
      el.setAttribute("transform", "translate(" + row[i] + " " + row[i+1] + ")");
    for (const {line, a, b} of lines) {
      line.setAttribute("x1", a.row[a.i]);
      line.setAttribute("y1", a.row[a.i+1]);
      line.setAttribute("x2", b.row[b.i]);
      line.setAttribute("y2", b.row[b.i+1]);
    }
  }
  function restore() {
    drag = null;
    path.setAttribute("d", original);
    rows.forEach((row, j) => Object.assign(row, segments[j]));
    draw();
  }
  function move(node, x, y, independent) {
    const {row, i, j} = node;
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    const dx = x - segments[j][i], dy = y - segments[j][i+1];
    row[i] = x;
    row[i+1] = y;
    // Cubic tangents travel with their anchor unless Alt is held.
    if (i === row.length - 2) {
      for (const [k, idx] of [[j, 3], [j+1, 1]]) {
        if (rows[k]?.[0] !== "C") continue;
        rows[k][idx] = segments[k][idx] + (independent ? 0 : dx);
        rows[k][idx+1] = segments[k][idx+1] + (independent ? 0 : dy);
      }
    }
    path.setAttribute("d", data());
    draw();
    report("x " + x + " mm · y " + y + " mm");
  }
  function finish(node) {
    const changed = node.row[node.i] !== segments[node.j][node.i] ||
      node.row[node.i+1] !== segments[node.j][node.i+1];
    const value = data();
    restore();
    report("");
    if (changed) {
      node.el.blur();
      save(value, node.index);
    }
  }
  // De Casteljau subdivision at t=1/2 keeps the entire curve unchanged.
  function split(node) {
    const {j, row} = node;
    if (drag || !["L", "Q", "C"].includes(row[0])) {
      report("Select a line or curve endpoint or control first.");
      return;
    }
    if (rows.length >= 512) {
      report("The node editor supports up to 512 segments.");
      return;
    }
    let level = [rows[j-1].slice(-2)];
    for (let i = 1; i < row.length; i += 2) level.push(row.slice(i, i+2));
    const left = [], right = [];
    while (level.length > 1) {
      right.unshift(level.at(-1));
      level = level.slice(1).map(([x, y], i) => [(x + level[i][0])/2, (y + level[i][1])/2]);
      left.push(level[0]);
    }
    const result = rows.slice();
    result.splice(j, 1, [row[0], ...left.flat()], [row[0], ...right.flat()]);
    save(result.map(r => r.join(" ")).join(" "), nodes.findLastIndex(n => n.j === j));
  }
  function bind(node) {
    const {el, row, i} = node;
    el.onfocus = () => report("Arrows move · Insert splits a segment · Esc cancels");
    el.onpointerdown = e => {
      if (e.button || drag) return;
      e.preventDefault();
      e.stopPropagation();
      el.focus({preventScroll:true});
      el.setPointerCapture(e.pointerId);
      drag = {id:e.pointerId, x:e.clientX, y:e.clientY, inverse:path.getScreenCTM().inverse()};
    };
    el.onpointermove = e => {
      if (drag?.id !== e.pointerId) return;
      const delta = new DOMPoint(e.clientX - drag.x, e.clientY - drag.y, 0, 0).matrixTransform(drag.inverse);
      move(node, snapMm(segments[node.j][i] + delta.x), snapMm(segments[node.j][i+1] + delta.y), e.altKey);
    };
    el.onpointerup = e => {
      if (drag?.id === e.pointerId) finish(node);
    };
    el.onlostpointercapture = el.onpointercancel = e => {
      if (drag?.id === e.pointerId) {
        restore();
        report("");
      }
    };
    el.onkeydown = e => {
      if (e.key === "Escape") {
        e.stopPropagation();
        if (drag) restore();
        else close();
        report("");
        return;
      }
      if (e.key === "Insert") {
        e.preventDefault();
        e.stopPropagation();
        if (!e.repeat) split(node);
        return;
      }
      // A focused point must never dispatch whole-object deletion.
      if (e.key === "Delete") e.stopPropagation();
      if (!e.key.startsWith("Arrow")) return;
      e.preventDefault();
      e.stopPropagation();
      if (drag || e.repeat) return;
      const step = (Number(document.getElementById("snapStep").value) || 0.1) * (e.shiftKey ? 10 : 1);
      const dx = (e.key === "ArrowRight") - (e.key === "ArrowLeft");
      const dy = (e.key === "ArrowDown") - (e.key === "ArrowUp");
      move(node, row[i] + dx * step, row[i+1] + dy * step, e.altKey);
      finish(node);
    };
  }
  let previous;
  rows.forEach((row, j) => {
    const points = [];
    for (let i = 1; i < row.length; i += 2) {
      const anchor = i === row.length - 2;
      const el = shape(anchor ? "rect" : "circle", {
        ...(anchor ? {x:-5*unit, y:-5*unit, width:10*unit, height:10*unit} : {r:5*unit}),
        fill:anchor ? "#0284c7" : "#fff", stroke:anchor ? "#fff" : "#0284c7",
        "stroke-width":2*unit, tabindex:0, cursor:"crosshair", "pointer-events":"all",
        "aria-label":(anchor ? "Anchor " : "Control ") + (nodes.length+1),
      });
      el.style.touchAction = "none";
      const node = {el, row, i, j, index:nodes.length};
      points.push(node);
      nodes.push(node);
      bind(node);
    }
    if (points.length > 1 && previous) {
      connect(previous, points[0]);
      connect(points.at(-2), points.at(-1));
    }
    previous = points.at(-1);
  });
  draw();
  return {
    focus: index => nodes[index]?.el.focus({preventScroll:true}),
    remove() {
      if (drag) restore();
      overlay.remove();
    },
  };
}
