import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { gunzipSync, gzipSync } from "node:zlib";
import { readFileSync, statSync } from "node:fs";
import { test } from "node:test";

const root = new URL("../public/compiler-assets/", import.meta.url);
const assets = [
  ["clang22.gz", "3f3da7691ecc5d02d7f056ba849eed408fcf494656ad65b5756ba285e59d30a5", 36037953],
  ["lld22.gz", "4d88d4faa2bbe22dfb099bf28d8c5884fb3e90462acca4057dbb96746ce99ac4", 19142147],
  ["sysroot22.tar.gz", "f078515b94bda0fce54d0d353d3f38cfd452dccf7e31388badd44b4c73c2a754", 3584000],
  ["memfs.gz", "2c72ee42bd9430029dda8c6bafc9f37143f6fe88d5f1ea950a70259ab748bcfe", 345442],
  ["pyscriptc-runtime-wasm32-wasi.tar.gz", "94c36576ba0288cc38ff6b410412adb3391d28bf0f739eb11c322f87a94b1628", 3553280],
] as const;

function sha256(data: Buffer) {
  return createHash("sha256").update(data).digest("hex");
}

test("pinned compiler assets decompress to the expected bytes", () => {
  for (const [name, digest, size] of assets) {
    const compressed = readFileSync(new URL(name, root));
    const raw = gunzipSync(compressed);
    assert.equal(raw.length, size, name);
    assert.equal(sha256(raw), digest, name);
  }
});

test("first compiler activation stays inside the compressed-byte hard budget", () => {
  let total = 0;
  for (const [name] of assets) total += statSync(new URL(name, root)).size;
  total += statSync(new URL("pyscriptc-web.tar.gz", root)).size;
  const pyodide = new URL("pyodide/", root);
  for (const name of ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]) {
    const raw = readFileSync(new URL(name, pyodide));
    total += name.endsWith(".zip") ? raw.length : gzipSync(raw, { level: 9 }).length;
  }
  const mib = total / 1024 / 1024;
  assert.ok(mib <= 35, `first activation is ${mib.toFixed(1)} MiB, above the 35 MiB hard budget`);
});
