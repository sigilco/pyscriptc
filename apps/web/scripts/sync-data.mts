// Sync the canonical data tree (repo-root data/) and the shared site assets
// (docs/assets) into the Astro public dir, so the compat page ships its JSON,
// the receipts page ships its own JSON, the benchmark files are public, and
// every page finds the logo.
// Synced output is gitignored: data/ and docs/assets are the only committed
// copies.
//
// Run as part of `pnpm build` (prebuild), not a source step.
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, "..");
const repoRoot = resolve(webRoot, "..", "..");
const publicDir = join(webRoot, "public");

const COPIES: Array<[sourceDir: string, outDir: string]> = [
  ["data/compat", "compat/data"],
  ["data/benchmarks", "benchmarks/data"],
  ["docs/assets", "."],
];

// The receipts page reads its own copy of the receipt document, so the page
// and its raw data live under the same prefix. The source file is the same
// committed one the compat page's data directory carries.
const RECEIPTS_DATA = "receipts.json";

// --- Shard assembly -------------------------------------------------------
// The committed form of the compat documents is a shard tree per document
// (data/compat/<name>/<section>/<row>.json plus _meta.json); the monoliths
// the site ships are assembly artifacts. A fresh checkout has no monoliths,
// so the sync assembles them: rows in sorted shard order, derived tallies
// recomputed, stamps read from git when available.

import { execSync } from "node:child_process";

function readJson(path: string): any {
  return JSON.parse(readFileSync(path, "utf8"));
}

function shardRows(dir: string): any[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir)
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map((name) => readJson(join(dir, name)));
}

function gitStamps(): { generated: string; commit: string } {
  try {
    const commit = execSync("git rev-parse HEAD", { cwd: repoRoot }).toString().trim();
    const generated = execSync("git show -s --format=%cd --date=format:%Y-%m-%d HEAD", { cwd: repoRoot })
      .toString()
      .trim();
    return { generated, commit };
  } catch {
    return { generated: new Date().toISOString().slice(0, 10), commit: "" };
  }
}

function tally(rows: any[], keyOf: (status: string) => string | null): Record<string, number> {
  const out: Record<string, number> = { green: 0, yellow: 0, red: 0 };
  for (const row of rows) {
    const bucket = keyOf(String(row?.status ?? ""));
    if (bucket) out[bucket] += Number(row?.count ?? 1);
  }
  return out;
}

function assembleSupport(meta: any, sections: Record<string, any[]>, stamps: any): any {
  const keyOf = (status: string) => (status === "🟢" ? "green" : status === "🟡" ? "yellow" : status === "🔴" ? "red" : null);
  const doc: any = { schema: meta.schema, generated: stamps.generated, commit: stamps.commit, sources: meta.sources };
  const summary: any = {};
  for (const section of ["builtins", "stdlib", "operators", "packages"]) {
    const rows = sections[section] ?? [];
    summary[section] = tally(rows, keyOf);
    doc[section] = rows;
  }
  doc.summary = summary;
  return doc;
}

function assembleWhatWillFail(meta: any, sections: Record<string, any[]>, stamps: any): any {
  const causes = sections.causes ?? [];
  const codes = new Set<string>();
  let total = 0;
  for (const row of causes) {
    for (const fence of row?.fences ?? []) {
      if (fence?.code) codes.add(String(fence.code));
    }
    total += (row?.fences ?? []).length;
  }
  return {
    schema: meta.schema,
    generated: stamps.generated,
    commit: stamps.commit,
    sources: meta.sources,
    summary: { scripts: meta.scripts ?? 0, total_fences: total, unique_codes: [...codes].sort() },
    causes,
  };
}

function assembleCompat(meta: any, sections: Record<string, any[]>, stamps: any): any {
  const doc: any = {
    schema: meta.schema,
    generated: stamps.generated,
    commit: stamps.commit,
    sources: meta.sources,
    channel: meta.channel ?? {},
    island: meta.island ?? {},
  };
  for (const section of ["builtins", "stdlib", "packages", "language", "fences"]) {
    if (sections[section]) doc[section] = sections[section];
  }
  doc.ladder = meta.ladder ?? {};
  const island = { ...(meta.island ?? {}) };
  if (!island.date) island.date = stamps.generated;
  if (!island.commit) island.commit = stamps.commit;
  doc.island = island;
  const summary: any = {};
  for (const section of ["builtins", "stdlib", "packages"]) {
    const rows = sections[section] ?? [];
    summary[`${section}_full`] = rows.filter((r) => r.status === "full").length;
    summary[`${section}_partial`] = rows.filter((r) => r.status === "partial").length;
    summary[`${section}_none`] = rows.filter((r) => r.status === "none").length;
  }
  summary.fences = (sections.packages ?? []).reduce((acc, r) => acc + Number(r?.fences ?? 0), 0);
  summary.weighted_pass = meta.weighted_pass ?? 0;
  doc.summary = summary;
  const historyRows = (sections.history ?? []).slice();
  historyRows.sort((a, b) => String(a?.date ?? "").localeCompare(String(b?.date ?? "")));
  doc.history = historyRows;
  return doc;
}

const ASSEMBLERS: Record<string, (meta: any, sections: Record<string, any[]>, stamps: any) => any> = {
  support: assembleSupport,
  what_will_fail: assembleWhatWillFail,
  compat: assembleCompat,
};

for (const [name, assemble] of Object.entries(ASSEMBLERS)) {
  const monolith = join(repoRoot, "data", "compat", `${name}.json`);
  const shardDir = join(repoRoot, "data", "compat", name);
  if (existsSync(monolith) || !existsSync(join(shardDir, "_meta.json"))) continue;
  const meta = readJson(join(shardDir, "_meta.json"));
  const sections: Record<string, any[]> = {};
  for (const entry of readdirSync(shardDir)) {
    const sectionDir = join(shardDir, entry);
    if (entry.endsWith(".json")) continue;
    try {
      if (statSync(sectionDir).isDirectory()) sections[entry] = shardRows(sectionDir);
    } catch {
      // unreadable entry — skip
    }
  }
  const doc = assemble(meta, sections, gitStamps());
  writeFileSync(monolith, JSON.stringify(doc, null, 2) + "\n", "utf8");
  console.log(`sync-data: assembled data/compat/${name}.json from shards`);
}

for (const [sourceDir, outDir] of COPIES) {
  const source = join(repoRoot, sourceDir);
  const out = join(publicDir, outDir);
  const filter = sourceDir === "docs/assets" ? imageOnly : jsonOnly;
  let files: string[];
  try {
    files = readdirSync(source).filter(filter);
  } catch (error) {
    throw new Error(
      `sync-data: cannot read ${sourceDir}: ${error instanceof Error ? error.message : String(error)}`,
    );
  }
  if (files.length === 0) {
    throw new Error(`sync-data: no matching files in ${sourceDir}`);
  }
  mkdirSync(out, { recursive: true });
  for (const name of files) {
    copyFileSync(join(source, name), join(out, name));
  }
  console.log(`sync-data: ${sourceDir} -> public/${outDir} (${files.length} files)`);
}

function jsonOnly(name: string): boolean {
  return name.endsWith(".json");
}

function imageOnly(name: string): boolean {
  return /\.(png|ico|svg|webp)$/.test(name);
}

// The receipts data, copied next to the receipts page so the page's raw
// data link resolves. The file is optional: a tree without a receipt run
// yet still builds, and the page reads the committed data/compat copy.
const receiptsSource = join(repoRoot, "data", "compat", RECEIPTS_DATA);
if (existsSync(receiptsSource)) {
  const receiptsOut = join(publicDir, "receipts", "data");
  mkdirSync(receiptsOut, { recursive: true });
  copyFileSync(receiptsSource, join(receiptsOut, RECEIPTS_DATA));
  console.log(`sync-data: data/compat/${RECEIPTS_DATA} -> public/receipts/data`);
}

