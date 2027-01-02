// Usage: node sdk/wasm/smoke.cjs path/to/gsl_ffi.js path/to/poster.gir
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const wasm = require(path.resolve(process.argv[2]));
const gir = fs.readFileSync(process.argv[3], "utf8");
const svg = wasm.renderGir(gir);
assert.match(svg, /<svg /);
assert.match(svg, /<tspan [^>]*>FORM \/ FIELD<\/tspan>/);
assert.match(svg, /id="ochre"/);
assert.match(wasm.renderSource("document d {size: 10mm 10mm; page p {rect r {size: 4mm 4mm;}}}"), /id="r"/);
const source = name => fs.readFileSync(path.join(__dirname, "../../examples/adaptive", name + ".gsl"), "utf8");
assert.match(wasm.renderSource(source("poster")), /id="ochre"[^>]*width="35"/);
assert.match(wasm.renderSource(source("motion")), /clip-path="url\(#mask_window\)"/);
assert.throws(() => wasm.renderGir("{}"));
console.log("WebAssembly SVG smoke test passed");
