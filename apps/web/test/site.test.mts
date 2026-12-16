// The web seams: the assembled tree, the llms data section, the validator,
// and the workflows that carry all of this. These tests run in CI on every
// site PR (site.yml), which is the seam that cannot be forgotten; the data
// files themselves stay under pytest in tests/test_compat_site.py and
// friends.
//
//   pnpm --dir apps/web test
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";

const webRoot = resolve(dirname(new URL(import.meta.url).pathname), "..");
const repoRoot = resolve(webRoot, "..", "..");

// -- assembled tree (requires a build; skipped otherwise) --

const deploy = join(webRoot, "deploy");
const hasDeploy = existsSync(deploy);

test("deploy tree carries the three site parts", { skip: !hasDeploy }, () => {
  for (const rel of [
    "index.html",
    "_headers",
    "_redirects",
    "docs/index.html",
    "docs/llms.txt",
    "docs/llms-full.txt",
    "compat/index.html",
    "compat/data/compat.json",
    "compat/data/island.json",
    "compat/data/ladder.json",
    "compat/data/what_will_fail.json",
    "compat/data/support.json",
    "compare/index.html",
    "compare/nuitka/index.html",
    "sitemap.xml",
    "receipts/index.html",
    "receipts/data/receipts.json",
    "examples/index.html",
    "agent.md",
    "playground/index.html",
  ]) {
    assert.ok(existsSync(join(deploy, rel)), `missing ${rel}`);
  }
});

test("deploy redirect rules are present", { skip: !hasDeploy }, () => {
  const text = readFileSync(join(deploy, "_redirects"), "utf8");
  assert.ok(text.includes("/docs    /docs/    308"));
  assert.ok(text.includes("/compat  /compat/  308"));
  assert.ok(text.includes("/compare  /compare/  308"));
  assert.ok(text.includes("/receipts  /receipts/  308"));
  assert.ok(text.includes("/examples /examples/ 308"));
  assert.ok(text.includes("/playground /playground/ 308"));
});

test("theme.css ships next to the docs index (docmd customCss gap)", { skip: !hasDeploy }, () => {
  assert.ok(existsSync(join(deploy, "docs", "theme.css")));
});

test("llms.txt lists every public data file exactly once", { skip: !hasDeploy }, () => {
  const text = readFileSync(join(deploy, "llms.txt"), "utf8");
  const names = readdirSync(join(webRoot, "public", "compat", "data")).filter((n) => n.endsWith(".json"));
  assert.ok(names.length > 0);
  for (const name of names) {
    const count = text.split(`## Public Data Files`).length - 1;
    assert.equal(count, 1, "data section duplicated");
    assert.ok(text.includes(`[${name}](`), `${name} missing from llms.txt`);
  }
});

test("agent.md ships the setup prompt and the llms exports carry the agent section", { skip: !hasDeploy }, () => {
  const agentMd = readFileSync(join(deploy, "agent.md"), "utf8");
  const prompt = readFileSync(join(webRoot, "src", "data", "agentPrompt.ts"), "utf8");
  const lifted = /export const AGENT_PROMPT = `([\s\S]*?)`;/.exec(prompt)?.[1];
  assert.ok(lifted, "AGENT_PROMPT not found in agentPrompt.ts");
  assert.ok(agentMd.includes(lifted), "agent.md does not carry the prompt verbatim");
  for (const name of ["llms.txt", "llms-full.txt"]) {
    const text = readFileSync(join(deploy, name), "utf8");
    assert.equal(text.split("## Agent Setup").length - 1, 1, `${name} agent section duplicated or missing`);
  }
});

test("the agent prompt has one source", () => {
  const prompt = readFileSync(join(webRoot, "src", "data", "agentPrompt.ts"), "utf8");
  assert.ok(/export const AGENT_PROMPT = `[^`]+`;/.test(prompt), "agentPrompt.ts must export a backtick-free template literal");
  const button = readFileSync(join(webRoot, "src", "components", "landing", "AgentButton.astro"), "utf8");
  assert.ok(button.includes("data/agentPrompt"), "the button must read the shared prompt file");
  const assembler = readFileSync(join(webRoot, "scripts", "assemble.mts"), "utf8");
  assert.ok(assembler.includes("agent.md"), "the assembler must ship agent.md");
});

test("no placeholder survives in a built page", { skip: !hasDeploy }, () => {
  const walk = (dir: string): string[] => {
    const out: string[] = [];
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) out.push(...walk(full));
      else if (entry.name.endsWith(".html")) out.push(full);
    }
    return out;
  };
  for (const page of walk(deploy)) {
    const text = readFileSync(page, "utf8");
    for (const placeholder of ["{{BASE}}", "{{PYSC_COMPAT_URL}}", "{{PYSC_DOCS_URL}}"]) {
      assert.ok(!text.includes(placeholder), `${placeholder} in ${page}`);
    }
  }
});

test("docs pages link the compat page through the placeholder", () => {
  const page = readFileSync(join(repoRoot, "docs", "guide", "python-subset.md"), "utf8");
  assert.ok(page.includes("{{PYSC_COMPAT_URL}}"));
  assert.ok(!page.includes("pyscriptc-compat.pages.dev"));
});

test("placeholder default is the single site", () => {
  const plugin = readFileSync(join(repoRoot, "docs", ".docmd", "plugins", "placeholders.js"), "utf8");
  assert.ok(plugin.includes("https://pyscriptc.dev/compat"));
  assert.ok(!plugin.includes("pyscriptc-compat.pages.dev"));
});

test("the receipts page reads the receipt document and claims nothing more", () => {
  const page = readFileSync(join(repoRoot, "apps", "web", "src", "pages", "receipts", "index.astro"), "utf8");
  assert.ok(page.includes("data/compat/receipts.json"), "the page reads the receipt file");
  // The page states the method per target and the compile-only posture.
  assert.ok(page.includes("METHOD_LABEL"), "the method column is data-driven");
  assert.ok(page.includes("compile-only"), "the compile-only posture is stated");
  // Island rows stay out by design and the page says so.
  assert.ok(page.includes("island"), "the page states the island exclusion");
  // The riscv64 posture is named, so a reader knows it is a decision.
  assert.ok(page.includes("riscv64"), "the page names the riscv64 posture");
});

test("the nightly carries the per-target receipt lane", () => {
  const workflow = readFileSync(join(repoRoot, ".github", "workflows", "nightly.yml"), "utf8");
  assert.ok(workflow.includes("benchmarks.receipts.run"), "the nightly runs the receipt harness");
  assert.ok(workflow.includes("target-receipts:"), "the nightly has a receipt job");
  assert.ok(workflow.includes("nightly-receipts-"), "the nightly uploads the receipt artifacts");
});

// -- workflows: the seam that runs these very tests --

test("site workflow runs pnpm, not python", () => {
  const text = readFileSync(join(repoRoot, ".github", "workflows", "site.yml"), "utf8");
  // Deploys belong to the Cloudflare dashboard git integration.
  assert.ok(!text.includes("wrangler"));
  assert.ok(!text.includes("CLOUDFLARE_API_TOKEN"));
  assert.ok(text.includes("pnpm"));
  assert.ok(!text.includes("setup-python"), "the site workflow must not need python");
  assert.ok(!text.includes("setup-uv"));
});

test("site workflow triggers only on web paths", () => {
  const text = readFileSync(join(repoRoot, ".github", "workflows", "site.yml"), "utf8");
  assert.ok(/paths:/s.test(text), "site.yml must have a paths: filter");
  // src/pyscriptc changes must never trigger the site workflow
  assert.ok(!text.includes("src/pyscriptc"));
});

test("nightly opens a PR and never pushes to master", () => {
  const workflow = readFileSync(join(repoRoot, ".github", "workflows", "nightly.yml"), "utf8");
  assert.ok(workflow.includes("gh pr create"));
  assert.ok(!workflow.includes("git push origin master"));
  const dataPaths = /git add .*data\/compat\/compat(\/|\s|\.json)/.test(workflow);
  assert.ok(dataPaths, "nightly stages the canonical data/compat path");
  const shardPaths = /git add .*data\/compat\/compat\b/.test(workflow) && !/git add .*data\/compat\/compat\.json/.test(workflow);
  assert.ok(shardPaths, "nightly stages the shard tree, not the assembled monolith");
});

test("the nightly carries the R0 lane", () => {
  const workflow = readFileSync(join(repoRoot, ".github", "workflows", "nightly.yml"), "utf8");
  assert.ok(workflow.includes("benchmarks.real_scripts.measure"));
  assert.ok(workflow.includes("scripts/r0_lane.py"));
  assert.ok(workflow.includes("r0-lane:"));
  assert.ok(workflow.includes("nightly-failure"));
});

test("the compat page is data-driven and shows the redesign seams", () => {
  const page = readFileSync(join(repoRoot, "apps", "web", "src", "pages", "compat", "index.astro"), "utf8");
  assert.ok(page.includes("data/compat/compat.json"), "the page reads the compat data");
  assert.ok(page.includes("buildEntries"), "the page builds the entry model from the data");
  assert.ok(page.includes("getHeatRows"), "the page renders the per-category heat grids");
  const explorer = readFileSync(
    join(repoRoot, "apps", "web", "src", "components", "compat", "CompatExplorer.tsx"),
    "utf8",
  );
  assert.ok(explorer.includes("table-scroll"), "the table sits in a fixed-height scroll box");
  const css = readFileSync(join(repoRoot, "apps", "web", "src", "styles", "compat.css"), "utf8");
  assert.ok(css.includes("position: sticky"), "the table header is sticky");
});

test("the compare index lists the seven tools from the facts files", () => {
  const index = readFileSync(join(repoRoot, "apps", "web", "src", "pages", "compare", "index.astro"), "utf8");
  assert.ok(index.includes("COMPARE_TOOLS"), "the index is data-driven");
  const dataDir = join(repoRoot, "apps", "web", "src", "data", "compare");
  const slugs = readdirSync(dataDir)
    .filter((name) => name.endsWith(".json"))
    .map((name) => name.replace(/\.json$/, ""))
    .sort();
  assert.deepEqual(slugs, ["codon", "cython", "mypyc", "nuitka", "numba", "pyinstaller", "pypy"]);
});

test("the method-and-data links point at the docs page", () => {
  const section = readFileSync(
    join(repoRoot, "apps", "web", "src", "components", "landing", "MeasuredSection.astro"),
    "utf8",
  );
  assert.ok(
    section.includes("${siteLinks.docs}project/method-and-data/"),
    "the landing measured link targets the docs method-and-data page",
  );
  const compat = readFileSync(join(repoRoot, "apps", "web", "src", "pages", "compat", "index.astro"), "utf8");
  assert.ok(
    compat.includes("${siteLinks.docs}project/method-and-data/"),
    "the compat data note targets the docs method-and-data page",
  );
  const page = readFileSync(join(repoRoot, "docs", "project", "method-and-data.md"), "utf8");
  assert.ok(page.includes("data/compat/compat.json"), "the page names the compat data file");
  assert.ok(page.includes("data/compat/receipts.json"), "the page names the receipts data file");
  assert.ok(page.includes("benchmarks/baseline/reference.json"), "the page names the baseline file");
});

test("every compare facts file carries sources and a checked date", () => {
  const dataDir = join(repoRoot, "apps", "web", "src", "data", "compare");
  for (const name of readdirSync(dataDir).filter((n) => n.endsWith(".json"))) {
    const data = JSON.parse(readFileSync(join(dataDir, name), "utf8")) as {
      sources: { label: string; url: string }[];
      checked: string;
      glance: { src: number[] }[];
      faq: { src: number[] }[];
    };
    assert.ok(data.sources.length > 0, `${name} has no sources`);
    for (const source of data.sources) {
      assert.match(source.url, /^https:\/\//, `${name}: ${source.label} has no https url`);
      assert.ok(source.label.length > 0, `${name}: a source has no label`);
    }
    assert.match(data.checked, /^\d{4}-\d{2}-\d{2}$/, `${name}: checked is not a date`);
    for (const row of [...data.glance, ...data.faq]) {
      for (const i of row.src) {
        assert.ok(i >= 0 && i < data.sources.length, `${name}: source index ${i} out of range`);
      }
    }
  }
});

test("the tool the comparison doc does not cover is marked facts pending review", () => {
  const data = JSON.parse(
    readFileSync(join(repoRoot, "apps", "web", "src", "data", "compare", "pyinstaller.json"), "utf8"),
  ) as { factsPendingReview: boolean };
  assert.equal(data.factsPendingReview, true);
  const page = readFileSync(join(repoRoot, "apps", "web", "src", "pages", "compare", "[tool].astro"), "utf8");
  assert.ok(page.includes("factsPendingReview"), "the template renders the pending state");
  assert.ok(page.includes("pendingBadge"), "the pending badge is shown");
});

test("each tool page is generated from one shared template", () => {
  const page = readFileSync(join(repoRoot, "apps", "web", "src", "pages", "compare", "[tool].astro"), "utf8");
  assert.ok(page.includes("getStaticPaths"), "tool pages are static paths");
  assert.ok(page.includes("COMPARE_TOOLS"), "paths come from the facts registry");
  assert.ok(page.includes('"@type": "Article"'), "Article JSON-LD");
  assert.ok(page.includes('"@type": "FAQPage"'), "FAQ JSON-LD");
  for (const section of ["shortAnswer", "picksPyscriptc", "picksTool", "glance", "howWeChecked", "sources", "faq"]) {
    assert.ok(page.includes(section), `the template renders ${section}`);
  }
});

test("compare copy follows the site rules", () => {
  const files = [
    join(repoRoot, "apps", "web", "src", "pages", "compare", "index.astro"),
    join(repoRoot, "apps", "web", "src", "pages", "compare", "[tool].astro"),
    join(repoRoot, "apps", "web", "src", "lib", "compare.ts"),
    join(repoRoot, "apps", "web", "src", "components", "compare", "CompareEnd.astro"),
    join(repoRoot, "apps", "web", "src", "layouts", "CompareLayout.astro"),
    ...readdirSync(join(repoRoot, "apps", "web", "src", "data", "compare"))
      .filter((n) => n.endsWith(".json"))
      .map((n) => join(repoRoot, "apps", "web", "src", "data", "compare", n)),
  ];
  for (const file of files) {
    const text = readFileSync(file, "utf8");
    assert.ok(!text.includes("—"), `em dash in ${file}`);
    assert.ok(!/\bCPython\b/.test(text), `CPython named in ${file}`);
    assert.ok(!/Not yet|don't use it if/i.test(text), `funnel wording in ${file}`);
  }
});

test("the assembler ships a sitemap and lists the Astro pages in llms.txt", () => {
  const assemble = readFileSync(join(repoRoot, "apps", "web", "scripts", "assemble.mts"), "utf8");
  assert.ok(assemble.includes("writeSitemap"), "the assembler generates sitemap.xml");
  assert.ok(assemble.includes("sitemap.xml"), "sitemap.xml is a required deploy file");
  assert.ok(assemble.includes("appendLlmsSiteSection"), "the assembler appends site pages to llms");
  assert.ok(assemble.includes("## Site Pages"), "the llms section is named");
});

// -- landing terminal preview (slice 8, issue #1535) --

const distDir = join(webRoot, "dist");
const hasDist = existsSync(join(distDir, "index.html"));

test("the landing ships the terminal preview's static final frame", { skip: !hasDist }, () => {
  const html = readFileSync(join(distDir, "index.html"), "utf8");
  // The final frame is real HTML text: the whole session end state is in
  // the markup for no-JS and reduced-motion readers, not an image or a
  // canvas painted later.
  assert.ok(html.includes("ld-term-body"), "terminal body missing");
  assert.ok(html.includes("ld-term-line--vim"), "vim buffer lines missing from the final frame");
  for (const needle of ["sum_squares.py", "pyscriptc compile", "./sum_squares"]) {
    assert.ok(html.includes(needle), `${needle} missing from the final frame`);
  }
  assert.ok(html.includes("ld-term-result-val--native"), "measured results table missing");
  assert.ok(
    html.includes("Measured on this machine at build time"),
    "the measuring-host footnote is missing",
  );
});

test("terminal frame numbers come from the generated data file", () => {
  const data = JSON.parse(readFileSync(join(webRoot, "src", "data", "terminalFrames.json"), "utf8"));
  for (const key of ["wallS", "peakBytes"]) {
    assert.equal(typeof data.pythonRun[key], "number", `pythonRun.${key} must be a measured number`);
    assert.equal(typeof data.nativeRun[key], "number", `nativeRun.${key} must be a measured number`);
  }
  assert.equal(typeof data.sizes.binaryBytes, "number");
  assert.ok(data.host.label && data.host.python && data.host.pyscriptc, "host versions recorded");
  // The 2,000,000 bound is the int64 ceiling for native ints; the demo must
  // not silently grow past it.
  assert.ok(data.n <= 2_000_000, "demo size exceeds the native int64 bound");
});

// -- shell polish (issue #1571) --

test("site stats come from a committed data file refreshed at build time", () => {
  const stats = JSON.parse(readFileSync(join(webRoot, "src", "data", "siteStats.json"), "utf8")) as {
    githubStars: number;
    pypiMonthlyDownloads: number;
    fetchedAt: string;
  };
  for (const key of ["githubStars", "pypiMonthlyDownloads"] as const) {
    assert.equal(typeof stats[key], "number", `siteStats.${key} must be a number`);
    assert.ok(stats[key] >= 0, `siteStats.${key} must not be negative`);
  }
  assert.match(stats.fetchedAt, /^\d{4}-\d{2}-\d{2}$/, "fetchedAt is a date");
  const pkg = JSON.parse(readFileSync(join(webRoot, "package.json"), "utf8")) as {
    scripts: Record<string, string>;
  };
  assert.ok(pkg.scripts["fetch-stats"], "fetch-stats script exists");
  assert.ok(pkg.scripts.prebuild.includes("fetch-stats"), "prebuild refreshes the stats");
  const script = readFileSync(join(webRoot, "scripts", "fetch-site-stats.mts"), "utf8");
  assert.ok(script.includes("siteStats.json"), "the script writes the data file");
});

test("the nav drops Compare, ships the star count and a detached theme button", () => {
  const nav = readFileSync(join(webRoot, "src", "components", "HeaderPillNav.tsx"), "utf8");
  assert.ok(!nav.includes('label: "Compare"'), "Compare is not a navbar link");
  assert.ok(nav.includes("siteStats.json"), "the star count reads the data file");
  assert.ok(nav.includes("site-mobile-menu"), "the mobile menu has a stable id");
  assert.ok(nav.includes("Escape"), "the mobile menu closes on Escape");
  assert.ok(nav.includes("pointerdown"), "the mobile menu closes on outside click");
  const footer = readFileSync(join(webRoot, "src", "components", "Footer.astro"), "utf8");
  assert.ok(!footer.includes("X @josocjoq"), "the X link is labelled exactly X");
  assert.ok(footer.includes("footer_x"), "the X link keeps its analytics label");
});

test("the docs sidebar lists the compare pages", () => {
  const config = readFileSync(join(repoRoot, "docs", ".docmd", "docmd.config.js"), "utf8");
  assert.ok(config.includes('title: "Compare"'), "the nav has a Compare group");
  assert.ok(config.includes("/compare/"), "the group links the compare index");
  assert.ok(config.includes("apps/web/src/data/compare/"), "tool entries come from the facts files");
  assert.ok(config.includes('position: "header"'), "the options menu (theme switch) sits in the header");
});

// -- landing measured bars (issue #1572) --

test("measured bar track and fill are block-level so width and height apply", () => {
  // Regression: the bars are spans; without display:block the percentage
  // width and the 10px track height are ignored and nothing renders.
  const css = readFileSync(join(webRoot, "src", "styles", "landing.css"), "utf8");
  for (const cls of ["ld-bar-track", "ld-bar-fill"]) {
    const rule = new RegExp(`\\.${cls}\\s*\\{[^}]*display:\\s*block`, "s");
    assert.ok(rule.test(css), `.${cls} must be display:block or the bars collapse`);
  }
});

test("every measured bar renders with a nonzero width", { skip: !hasDist }, () => {
  const html = readFileSync(join(distDir, "index.html"), "utf8");
  const widths = [...html.matchAll(/class="ld-bar-fill[^"]*"[^>]*style="width:([\d.]+)%/g)].map((m) =>
    Number.parseFloat(m[1]),
  );
  assert.ok(widths.length >= 4, `expected at least 4 bar fills, found ${widths.length}`);
  for (const w of widths) {
    assert.ok(w > 0, `a measured bar has zero width (${w}%)`);
  }
});

// -- scripts keep working (the check that caught theme.css) --

test("assemble refuses to ship a tree without every part", () => {
  // A checkout without the build outputs must fail loudly instead of
  // shipping a partial site.
  const work = mkdtempSync(join(tmpdir(), "assemble-"));
  try {
    const result = spawnSync(process.execPath, [join(webRoot, "scripts", "assemble.mts")], {
      cwd: work,
      encoding: "utf8",
      env: { ...process.env, PYSC_WEB_ROOT: work },
    });
    assert.ok(result.status !== 0, "assembly without build outputs must fail");
    assert.ok(/missing build output/.test(result.stderr));
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
});

test("validator reports a broken link on a planted tree", () => {
  const work = mkdtempSync(join(tmpdir(), "validate-"));
  try {
    writeFileSync(join(work, "index.html"), '<a href="/docs/missing.html">x</a>', "utf8");
    const result = spawnSync(
      process.execPath,
      [join(webRoot, "scripts", "validate.mts"), "--deploy", work],
      { cwd: webRoot, encoding: "utf8" },
    );
    assert.ok(result.status !== 0, "validator must fail on a broken link");
    assert.ok(/broken link/.test(result.stderr));
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
});
