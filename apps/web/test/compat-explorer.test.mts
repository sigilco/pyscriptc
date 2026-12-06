// Unit seams for the compat explorer model: the entry list, the headline
// share and the heat rows are all derived from data/compat/compat.json, so
// the page cannot claim more than the data says.
//
//   pnpm --dir apps/web test
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import {
  buildEntries,
  getCompatHeadline,
  getHeatRows,
  KIND_ORDER,
  VERDICT_LABEL,
} from "../src/lib/compat-explorer.ts";
import type { CompatData } from "../src/lib/compat.ts";

const webRoot = resolve(dirname(new URL(import.meta.url).pathname), "..");
const repoRoot = resolve(webRoot, "..", "..");
const data = JSON.parse(
  readFileSync(join(repoRoot, "data", "compat", "compat.json"), "utf8"),
) as CompatData;

const entries = buildEntries(data);

test("every probed row becomes exactly one entry", () => {
  const expected =
    data.packages.length + data.stdlib.length + data.builtins.length + 1; // + core language
  assert.equal(entries.length, expected);
});

test("the data's none verdict displays as Mostly blocked", () => {
  assert.equal(VERDICT_LABEL.blocked, "Mostly blocked");
  const blocked = entries.filter((e) => e.verdict === "blocked");
  assert.ok(blocked.length > 0, "the corpus has blocked entries");
  for (const entry of blocked) {
    assert.ok(entry.detail.counts.length > 0);
  }
});

test("the headline counts non-blocked entries over the whole table", () => {
  const headline = getCompatHeadline(entries);
  assert.equal(headline.total, entries.length);
  assert.equal(headline.blocked, entries.filter((e) => e.verdict === "blocked").length);
  assert.equal(headline.some, headline.total - headline.blocked);
  assert.equal(headline.percent, Math.round((headline.some / headline.total) * 100));
});

test("heat rows cover the four kinds in order", () => {
  const heat = getHeatRows(entries);
  assert.deepEqual(
    heat.map((row) => row.kind),
    [...KIND_ORDER],
  );
  for (const row of heat) {
    assert.equal(row.total, entries.filter((e) => e.kind === row.kind).length);
    assert.equal(row.squares.length, row.total);
    assert.equal(row.ok, row.squares.filter((s) => s.verdict !== "blocked").length);
  }
});

test("library entries carry plane share, blockers and a coverage path", () => {
  const library = entries.filter((e) => e.kind === "library");
  assert.ok(library.length > 0);
  for (const entry of library) {
    assert.equal(entry.share.type, "plane");
    assert.ok(entry.detail.coverage?.startsWith("benchmarks/compat/top100/src/"));
    assert.ok(entry.sources.some((s) => s.label === "PyPI"));
    assert.ok(entry.sources.some((s) => s.label === "probe"));
  }
});

test("support entries point at the support probe and never invent a path", () => {
  for (const entry of entries.filter((e) => e.kind === "stdlib" || e.kind === "builtin")) {
    assert.equal(entry.share.type, "gaps");
    assert.equal(entry.detail.coverage, null);
    assert.ok(entry.sources[0]?.href.includes("support_data.toml"));
  }
});
