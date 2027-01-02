# GSL WebAssembly renderer

Build from the repository root with stable Rust and the wasm-bindgen CLI version matching `rust-core/Cargo.lock`. The build generates JavaScript bindings, TypeScript declarations and a WebAssembly binary under the ignored `build` directory.

```sh
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version 0.2.132 --locked
cargo build --manifest-path rust-core/Cargo.toml --target wasm32-unknown-unknown -p gsl-ffi --locked --release
wasm-bindgen --target web --out-dir build/web rust-core/target/wasm32-unknown-unknown/release/gsl_ffi.wasm
```

Serve the generated files over HTTP with the WebAssembly MIME type. For full 0.8 support, compile with Python first. The JavaScript API accepts a GIR JSON string and an optional page selector, returning SVG markup. Use trusted documents and an isolated image element for previews.

```js
import init, { renderGir } from "./build/web/gsl_ffi.js";
await init();
const gir = await (await fetch("./poster.gir")).text();
const svg = renderGir(gir);
document.querySelector("img").src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
```

The browser supplies fonts for SVG text. Direct source compilation estimates character advances because WebAssembly cannot inspect browser fonts. For measured columns and linked stories, use GIR compiled with installed fonts. The renderer uses GIR line breaks and does not embed fonts. Linked images need a filesystem asset root and are unsupported in these string-only bindings. `renderSource(source, page)` accepts the [native 0.8 subset](../../spec/gsl-0.8.md#native-rust-source) at time zero using the base design.

## Node smoke test

```sh
wasm-bindgen --target nodejs --out-dir build/node rust-core/target/wasm32-unknown-unknown/release/gsl_ffi.wasm
gsl compile examples/adaptive/poster.gsl --strict --out build/poster.gir
node sdk/wasm/smoke.cjs build/node/gsl_ffi.js build/poster.gir
```
