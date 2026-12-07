// Unit seams for the playground share links and the build-time playground
// data: the ?code= payload must round-trip through gzip+base64url, and the
// numbers shown before the download must come from the real manifest and
// Pyodide payload, not invented figures.
//
//   pnpm --dir apps/web test
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  decodeSharedSource,
  encodeSourceForShare,
  playgroundHrefForSource,
} from "../src/lib/playground-share.ts";
import { loadPlaygroundData } from "../src/lib/playground-data.ts";

test("share payload round-trips source text", async () => {
  const source = 'def main() -> int:\n    print("héllo", 42)\n    return 0\n';
  const payload = await encodeSourceForShare(source);
  assert.ok(payload !== null);
  assert.ok(!payload.includes("+"), "payload stays base64url");
  assert.equal(await decodeSharedSource(payload), source);
});

test("share href carries the code param", async () => {
  const href = await playgroundHrefForSource("print(1)\n");
  assert.ok(href.startsWith("/playground/?code="));
});

test("corrupt share payload decodes to null", async () => {
  assert.equal(await decodeSharedSource("not-valid!!!"), null);
});

test("playground data reports the real activation size inside the budgets", () => {
  const data = loadPlaygroundData();
  assert.ok(data.version.length > 0);
  assert.ok(data.activationMiB > 18 && data.activationMiB < 35, `activation ${data.activationMiB} MiB`);
  assert.ok(data.downloadBytes > 0);
});

test("playground examples are single-file sources keyed by examples.json ids", () => {
  const data = loadPlaygroundData();
  const ids = data.examples.map((entry) => entry.id);
  assert.ok(ids.includes("log-pipeline"));
  assert.ok(!ids.includes("word-count"), "directory source stays out of the playground");
  for (const entry of data.examples) {
    assert.ok(entry.code.length > 0, entry.id);
    assert.ok(entry.title.length > 0, entry.id);
  }
});
