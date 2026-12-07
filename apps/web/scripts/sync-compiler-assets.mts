import { copyFileSync, mkdirSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const pyodideSource = join(root, "node_modules", "pyodide");
const pyodideTarget = join(root, "public", "compiler-assets", "pyodide");
mkdirSync(pyodideTarget, { recursive: true });
for (const name of ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]) {
  copyFileSync(join(pyodideSource, name), join(pyodideTarget, name));
}

const shimSource = join(root, "node_modules", "@bjorn3", "browser_wasi_shim", "dist");
const shimTarget = join(root, "public", "wasi-shim");
mkdirSync(shimTarget, { recursive: true });
for (const name of readdirSync(shimSource)) {
  if (name.endsWith(".js")) copyFileSync(join(shimSource, name), join(shimTarget, name));
}

const zstdSource = join(root, "node_modules", "zstddec", "dist", "zstddec.mjs");
const zstdLicense = join(root, "node_modules", "zstddec", "LICENSE");
const workerTarget = join(root, "public", "compiler-workers");
mkdirSync(workerTarget, { recursive: true });
copyFileSync(zstdSource, join(workerTarget, "zstddec.mjs"));
copyFileSync(zstdLicense, join(workerTarget, "ZSTDEC_LICENSE"));
