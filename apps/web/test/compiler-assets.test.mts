import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { gzipSync, zstdDecompressSync } from "node:zlib";
import { readFileSync, statSync } from "node:fs";
import { test } from "node:test";

const root = new URL("../public/compiler-assets/", import.meta.url);
const assets = [
  ["ir2obj22.zst", "db99b61293834529b68bdfb96eb98c6f929f376f18e3e5bb58f9812d2c097701", 19829472],
  ["lld22.zst", "4d88d4faa2bbe22dfb099bf28d8c5884fb3e90462acca4057dbb96746ce99ac4", 19142147],
  ["sysroot22.tar.zst", "f078515b94bda0fce54d0d353d3f38cfd452dccf7e31388badd44b4c73c2a754", 3584000],
  ["memfs.zst", "2c72ee42bd9430029dda8c6bafc9f37143f6fe88d5f1ea950a70259ab748bcfe", 345442],
  ["pyscriptc-runtime-wasm32-wasi.tar.zst", "b65ca1a75a3f62aa48e9f542c98d2c97ccdd4a73ba90d23758a6376f3d534e83", 4526080],
  ["pyscriptc-web.tar.zst", "d5d49f92374c6e70709dbddf27bd6d017f59078b6f58efaa7a9a50063230a803", 4085760],
] as const;

function sha256(data: Buffer) {
  return createHash("sha256").update(data).digest("hex");
}

test("pinned compiler assets decompress to the expected bytes", () => {
  for (const [name, digest, size] of assets) {
    const compressed = readFileSync(new URL(name, root));
    const raw = zstdDecompressSync(compressed);
    assert.equal(raw.length, size, name);
    assert.equal(sha256(raw), digest, name);
  }
});

test("first compiler activation stays inside the compressed-byte target budget", () => {
  let total = 0;
  for (const [name] of assets) total += statSync(new URL(name, root)).size;
  const pyodide = new URL("pyodide/", root);
  for (const name of ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]) {
    const raw = readFileSync(new URL(name, pyodide));
    total += name.endsWith(".zip") ? raw.length : gzipSync(raw, { level: 9 }).length;
  }
  const mib = total / 1024 / 1024;
  assert.ok(mib <= 25, `first activation is ${mib.toFixed(1)} MiB, above the 25 MiB target budget`);
  assert.ok(mib <= 35, `first activation is ${mib.toFixed(1)} MiB, above the 35 MiB hard budget`);
});

test("frontend worker verifies the current compressed compiler payload", () => {
  const compressed = readFileSync(new URL("pyscriptc-web.tar.zst", root));
  const worker = readFileSync(new URL("../compiler-workers/frontend-worker.js", root), "utf8");
  assert.match(worker, new RegExp(`const PAYLOAD_SHA256 = '${sha256(compressed)}';`));
  assert.match(worker, new RegExp(`const PAYLOAD_BYTES = ${compressed.length};`));
});
