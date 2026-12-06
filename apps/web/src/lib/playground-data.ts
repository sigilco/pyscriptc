// Build-time inputs for the playground page: the compiler version shown in
// the status line, the real first-activation download size (the same math
// test/compiler-assets.test.mts uses: manifest compressed bytes plus the
// gzip-transfer estimate of the Pyodide payload), and the repository
// examples that `?example=<id>` can load. Runs only in Astro frontmatter;
// never shipped to the browser.
import { existsSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

// This module is imported both from source (src/pages, tests) and from the
// bundled prerender chunks under dist/, so import.meta.url cannot locate the
// web root directly. Walk up until the marker files appear.
function findWebRoot(start: string): string {
  let dir = start;
  for (let i = 0; i < 8; i += 1) {
    if (
      existsSync(join(dir, "src", "data", "examples.json")) &&
      existsSync(join(dir, "public", "compiler-assets", "manifest.json"))
    ) {
      return dir;
    }
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  throw new Error(`playground-data: cannot locate apps/web from ${start}`);
}

const webRoot = findWebRoot(dirname(fileURLToPath(import.meta.url)));
const repoRoot = resolve(webRoot, "..", "..");

export interface PlaygroundExample {
  id: string;
  title: string;
  code: string;
}

export interface PlaygroundData {
  version: string;
  activationMiB: number;
  activationBytes: number;
  downloadBytes: number;
  examples: PlaygroundExample[];
}

const PYODIDE_FILES = [
  "pyodide.mjs",
  "pyodide.asm.mjs",
  "pyodide.asm.wasm",
  "python_stdlib.zip",
  "pyodide-lock.json",
];

function compilerVersion(): string {
  const pyproject = readFileSync(join(repoRoot, "pyproject.toml"), "utf8");
  const match = /^version\s*=\s*"([^"]+)"/m.exec(pyproject);
  return match?.[1] ?? "unknown";
}

function activationBytes(): { total: number; assets: number } {
  const manifest = JSON.parse(
    readFileSync(join(webRoot, "public", "compiler-assets", "manifest.json"), "utf8"),
  ) as { assets: { compressedBytes: number }[] };
  const assets = manifest.assets.reduce((sum, asset) => sum + asset.compressedBytes, 0);
  let total = assets;
  const pyodideDir = join(webRoot, "public", "compiler-assets", "pyodide");
  if (existsSync(pyodideDir)) {
    for (const name of PYODIDE_FILES) {
      const file = join(pyodideDir, name);
      if (!existsSync(file)) continue;
      const raw = readFileSync(file);
      total += name.endsWith(".zip") ? raw.length : gzipSync(raw, { level: 9 }).length;
    }
  }
  return { total, assets };
}

interface ExamplesDocument {
  examples: { id: string; title: string; source: string }[];
}

function playgroundExamples(): PlaygroundExample[] {
  const doc = JSON.parse(
    readFileSync(join(webRoot, "src", "data", "examples.json"), "utf8"),
  ) as ExamplesDocument;
  const out: PlaygroundExample[] = [];
  for (const entry of doc.examples) {
    if (!entry.source.endsWith(".py")) continue;
    const file = join(repoRoot, entry.source);
    if (!existsSync(file)) continue;
    out.push({ id: entry.id, title: entry.title, code: readFileSync(file, "utf8") });
  }
  return out;
}

export function loadPlaygroundData(): PlaygroundData {
  const { total, assets } = activationBytes();
  return {
    version: compilerVersion(),
    activationBytes: total,
    activationMiB: Math.round((total / 1024 / 1024) * 10) / 10,
    downloadBytes: assets,
    examples: playgroundExamples(),
  };
}
