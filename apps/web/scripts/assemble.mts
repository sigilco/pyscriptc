// Assemble the single pyscriptc site into apps/web/deploy/ — the tree
// Cloudflare Pages publishes as https://pyscriptc.pages.dev:
//
//   deploy/index.html      the landing page      (apps/web dist, base /)
//   deploy/docs/           the user docs         (docmd output)
//   deploy/compat/         the compat page       (apps/web dist/compat, base /compat)
//   deploy/compare/        the compare page      (apps/web dist/compare, base /compare)
//   deploy/receipts/       the receipts page     (apps/web dist/receipts, base /receipts)
//   deploy/examples/       the examples page     (apps/web dist/examples, base /examples)
//   deploy/agent.md        the agent entry point (built from src/data/agentPrompt.ts)
//   deploy/_headers        response headers      (apps/web/_headers)
//   deploy/_redirects      /docs, /compat, /compare, /receipts and /examples 308 to their trailing-slash form
//   deploy/sitemap.xml     every HTML page in the tree, generated here
//
// Idempotent: deploy/ is wiped on every run. Every part must exist; there is
// no fallback build here — the parts are built before this script runs.
//
//   pnpm --dir apps/web run assemble
//
// Runs on node's native type stripping (node >= 22.18), so the code stays
// erasable-syntax only: no enums, no parameter properties.
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
// PYSC_WEB_ROOT overrides the web app root; the tests use it to point the
// assembler at a tree without build outputs.
const webRoot = process.env.PYSC_WEB_ROOT ? resolve(process.env.PYSC_WEB_ROOT) : resolve(here, "..");
const repoRoot = resolve(webRoot, "..", "..");
const docsOut = join(repoRoot, "dist", "docs");
const astroOut = join(webRoot, "dist");
const deploy = join(webRoot, "deploy");
const SITE_ORIGIN = "https://pyscriptc.pages.dev";

const REQUIRED = [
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
  "receipts/index.html",
  "receipts/data/receipts.json",
  "examples/index.html",
  "sitemap.xml",
  "agent.md",
  "playground/index.html",
];

function fail(message: string): never {
  console.error(`assemble: ${message}`);
  process.exit(2);
}

for (const dir of [astroOut, docsOut]) {
  if (!existsSync(dir)) fail(`missing build output: ${dir} (run the part builds first)`);
}

rmSync(deploy, { recursive: true, force: true });
mkdirSync(deploy, { recursive: true });

// The Astro build with base "/" produces the landing page at the deploy root
// and the compat page under dist/compat.
cpTree(astroOut, deploy);
cpTree(docsOut, join(deploy, "docs"));

// docmd emits `<link href="<assetBaseUrl>theme.css?v=...">` for every entry
// in theme.customCss but does not copy the file into its output, so every
// docs page would carry a broken stylesheet link. Ship it next to the docs
// index, which is where the relative URL resolves.
if (!existsSync(join(deploy, "docs", "theme.css"))) {
  const source = join(repoRoot, "docs", ".docmd", "theme.css");
  if (existsSync(source)) copyFileSync(source, join(deploy, "docs", "theme.css"));
}

// The llms files are docs artifacts but read at the deploy root.
for (const name of ["llms.txt", "llms-full.txt"]) {
  const from = join(deploy, "docs", name);
  if (existsSync(from)) copyFileSync(from, join(deploy, name));
}

copyFileSync(join(webRoot, "_headers"), join(deploy, "_headers"));
copyFileSync(join(webRoot, "_redirects"), join(deploy, "_redirects"));

// Append the Public Data Files section to the llms exports. docmd's llms
// plugin only lists pages; the data files are not pages. Idempotent: an
// earlier section is replaced, not duplicated.
appendLlmsDataSection();

// The Astro pages (landing, compat, compare and its per-tool pages,
// receipts, playground) are not docmd pages, so docmd's sitemap and llms
// exports do not list them. Generate a root sitemap.xml covering every
// HTML page in the deploy tree, and append a Site Pages section to the
// llms exports for the non-docs pages.
writeSitemap();
appendLlmsSiteSection();

// The agent entry point: agent.md at the deploy root plus an Agent section
// on the root llms exports. The prompt text is lifted verbatim from
// src/data/agentPrompt.ts so the button, agent.md and llms.txt cannot drift.
writeAgentFiles();

const problems: string[] = [];
for (const rel of REQUIRED) {
  if (!existsSync(join(deploy, rel))) problems.push(`missing ${rel}`);
}

const redirects = readFileSync(join(deploy, "_redirects"), "utf8");
for (const rule of ["/docs    /docs/    308", "/compat  /compat/  308", "/compare  /compare/  308", "/receipts  /receipts/  308", "/examples /examples/ 308"]) {
  if (!redirects.includes(rule)) problems.push(`missing redirect rule ${rule}`);
}

// The compat page links its assets from the deploy root (absolute paths), so
// the landing assets cover it too.
for (const name of ["logo-256.png", "icon-64.png"]) {
  if (!existsSync(join(deploy, name))) problems.push(`missing site asset ${name}`);
}

// Only HTML pages are checked, and only for our own placeholders. Bundled
// JavaScript (KaTeX, mermaid) contains `{{` as literal syntax and
// llms-full.txt carries raw markdown, so those are skipped.
for (const path of listHtml(deploy)) {
  const text = readFileSync(path, "utf8");
  for (const placeholder of ["{{BASE}}", "{{PYSC_COMPAT_URL}}", "{{PYSC_DOCS_URL}}"]) {
    if (text.includes(placeholder)) {
      problems.push(`unexpanded placeholder ${placeholder} in ${relative(deploy, path)}`);
    }
  }
}

if (problems.length > 0) {
  for (const problem of problems) console.error(`site assembly: ${problem}`);
  process.exit(1);
}

console.log(`assembled ${countFiles(deploy)} files in apps/web/deploy`);

// -- helpers --

function appendLlmsDataSection(): void {
  const compatBase = "https://pyscriptc.pages.dev/compat";
  const descriptions: Record<string, [string, string]> = {
    "compat.json": [
      "Live compatibility metrics across builtins, standard library, and the pinned package corpus, with the native verdict, the island run verdict and the plane split per package",
      "compat_schema.py (version 2)",
    ],
    "island.json": [
      "Island run receipts: one consumer program per pinned package, compiled with the island fallback and diffed against CPython",
      "island receipts JSON (version 1)",
    ],
    "ladder.json": [
      "Adoption ladder scores across R0 (real scripts), R1 (single-file), R2 (multi-module), and R4 (dependency lanes) rungs",
      "ladder JSON (version 1)",
    ],
    "what_will_fail.json": [
      "Known compiler gaps and fences measured on the R0 corpus grouped by root cause",
      "what_will_fail JSON (version 1)",
    ],
    "support.json": [
      "Evaluated support status for standard library and builtin functions from compile probes",
      "support JSON (version 1)",
    ],
    "receipts.json": [
      "Per-target probe receipts: the probe programs compiled and run on x86_64, aarch64 and wasm32, byte-compared against a pinned CPython 3.14 oracle",
      "receipts JSON (version 1)",
    ],
  };

  const dataDir = join(repoRoot, "data", "compat");
  let names: string[];
  try {
    names = readdirSync(dataDir)
      .filter((name) => name.endsWith(".json"))
      .sort();
  } catch {
    fail(`cannot read ${dataDir}`);
  }
  const records = names.map((name) => {
    const fallback: [string, string] = [
      "Public compatibility data file",
      "JSON document (version 1)",
    ];
    const [desc, schema] = descriptions[name] ?? fallback;
    return { name, desc, schema, url: `${compatBase}/data/${name}` };
  });

  const shortSection =
    "## Public Data Files\n\n" +
    records.map((r) => `- [${r.name}](${r.url})\n  ${r.desc} (schema/format: ${r.schema}).`).join("\n") +
    "\n";
  const fullSection =
    "## Public Data Files Reference\n\n" +
    records
      .map(
        (r) =>
          `### [${r.name}](${r.url})\nDescription: ${r.desc}.\nSchema / Format: ${r.schema}.\nDirect link: ${r.url}\n\n---\n`,
      )
      .join("\n") +
    "\n";

  const targets: Array<[string, string, string]> = [
    ["llms.txt", "## Public Data Files", shortSection],
    ["llms-full.txt", "## Public Data Files Reference", fullSection],
  ];
  for (const [name, marker, section] of targets) {
    const path = join(deploy, name);
    if (!existsSync(path)) fail(`${name} not found in deploy: run the docmd build first`);
    const text = readFileSync(path, "utf8");
    const head = text.includes("\n" + marker) ? text.split("\n" + marker, 1)[0] : text;
    writeFileSync(path, head.trimEnd() + "\n\n" + section, "utf8");
  }
}

// -- sitemap + site pages in llms --

interface SitePage {
  // Site path, always with a trailing slash for directory pages.
  path: string;
  title: string;
  description: string;
}

// Every HTML file under deploy/ maps to a site URL: index.html files are
// directory pages (/compare/nuitka/), anything else keeps its file name.
function sitePages(): SitePage[] {
  const pages: SitePage[] = [];
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(full);
        continue;
      }
      if (!entry.name.endsWith(".html")) continue;
      const rel = relative(deploy, full).split("\\").join("/");
      const path = rel === "index.html" ? "/" : `/${rel.replace(/index\.html$/, "")}`;
      const html = readFileSync(full, "utf8");
      pages.push({ path, title: metaContent(html, "title") ?? path, description: metaContent(html, "description") ?? "" });
    }
  };
  walk(deploy);
  return pages.sort((a, b) => a.path.localeCompare(b.path));
}

function metaContent(html: string, kind: "title" | "description"): string | null {
  if (kind === "title") {
    const match = /<title>([^<]*)<\/title>/.exec(html);
    return match ? match[1].trim().replace(/\s*·\s*pyscriptc\s*$/, "") : null;
  }
  const match = /<meta\s+name="description"\s+content="([^"]*)"/.exec(html);
  return match ? match[1].trim() : null;
}

function writeSitemap(): void {
  const urls = sitePages()
    .map(
      (page) => `  <url>\n    <loc>${SITE_ORIGIN}${page.path}</loc>\n    <changefreq>weekly</changefreq>\n    <priority>${page.path === "/" ? "1.0" : "0.8"}</priority>\n  </url>`,
    )
    .join("\n");
  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`;
  writeFileSync(join(deploy, "sitemap.xml"), xml, "utf8");
}

// docmd's llms exports already list every docs page, so the appended
// section covers only the Astro pages (everything outside deploy/docs/).
function appendLlmsSiteSection(): void {
  const records = sitePages().filter((page) => !page.path.startsWith("/docs/"));
  const shortSection =
    "## Site Pages\n\n" +
    records.map((r) => `- [${r.title}](${SITE_ORIGIN}${r.path})\n  ${r.description}`).join("\n") +
    "\n";
  const fullSection =
    "## Site Pages Reference\n\n" +
    records
      .map(
        (r) =>
          `### [${r.title}](${SITE_ORIGIN}${r.path})\nDescription: ${r.description}.\nDirect link: ${SITE_ORIGIN}${r.path}\n\n---\n`,
      )
      .join("\n") +
    "\n";

  const targets: Array<[string, string, string]> = [
    ["llms.txt", "## Site Pages", shortSection],
    ["llms-full.txt", "## Site Pages Reference", fullSection],
  ];
  for (const [name, marker, section] of targets) {
    const path = join(deploy, name);
    if (!existsSync(path)) fail(`${name} not found in deploy: run the docmd build first`);
    const text = readFileSync(path, "utf8");
    const head = text.includes("\n" + marker) ? text.split("\n" + marker, 1)[0] : text;
    writeFileSync(path, head.trimEnd() + "\n\n" + section, "utf8");
  }
}

// -- agent entry point --

function agentPrompt(): string {
  const source = readFileSync(join(webRoot, "src", "data", "agentPrompt.ts"), "utf8");
  const match = /export const AGENT_PROMPT = `([\s\S]*?)`;/.exec(source);
  if (!match) fail("cannot lift AGENT_PROMPT from src/data/agentPrompt.ts");
  return match[1];
}

function writeAgentFiles(): void {
  const site = SITE_ORIGIN;
  const skillUrl = "https://github.com/sigilco/pyscriptc/blob/master/skills/pyscriptc/SKILL.md";
  const prompt = agentPrompt();

  const agentMd = `# pyscriptc for agents

pyscriptc compiles typed Python into a native program that runs without
Python installed. Parts it cannot compile yet can run on Python, as islands
inside the program. This file is the agent entry point; the user docs are at
${site}/docs/ and the llms export at ${site}/llms.txt.

## Setup prompt

The landing page button "Set up with your agent" copies this prompt:

\`\`\`
${prompt}
\`\`\`

## Command map

- \`uv tool install pyscriptc\`, then \`pyscriptc doctor\` checks the toolchain.
- \`pyscriptc assess FILE\` reports what is native, island or blocked per definition.
- \`pyscriptc compile FILE --emit bin -o app\` builds the binary; \`./app\` runs it.
- \`pyscriptc verify FILE\` compiles, runs the program under Python 3.14 and natively, and byte-compares stdout, stderr and the exit code.
- \`pyscriptc coverage FILE\` lists every fence with file, line and a typed idiom hint.
- \`pyscriptc explain CODE\` describes one diagnostic code.
- \`pyscriptc reduce FILE --fence CODE\` shrinks a refusal to a minimal reproducer.
- \`pyscriptc logs\` prints the audit-log path and its last lines.

## Skill and docs

A skill that teaches an agent the check, annotate and compile loop lives in
the repository at [skills/pyscriptc/SKILL.md](${skillUrl}). Typing rules are
in the docs at ${site}/docs/guide/python-subset/ and the agent-facing style
rules in the repository at .agents/docs/python-style.md. Numbered runtime
differences from Python are in ${site}/docs/reference/divergences/. Live
per-module and per-builtin support status is the compat data under
${site}/compat/data/.
`;
  writeFileSync(join(deploy, "agent.md"), agentMd, "utf8");

  const shortSection =
    "## Agent Setup\n\n" +
    `Agents start at [agent.md](${site}/agent.md): the setup prompt the landing button copies, the command map, and pointers to the docs, the repository skill at ${skillUrl} and the compat data.\n`;
  const fullSection =
    "## Agent Setup Reference\n\n" +
    `### [agent.md](${site}/agent.md)\nDescription: the agent entry point for pyscriptc.\nDirect link: ${site}/agent.md\n\n` +
    "Setup prompt (what the landing button copies):\n\n" +
    "```\n" +
    prompt +
    "\n```\n\n---\n";

  const targets: Array<[string, string, string]> = [
    ["llms.txt", "## Agent Setup", shortSection],
    ["llms-full.txt", "## Agent Setup Reference", fullSection],
  ];
  for (const [name, marker, section] of targets) {
    const path = join(deploy, name);
    if (!existsSync(path)) fail(`${name} not found in deploy: run the docmd build first`);
    const text = readFileSync(path, "utf8");
    const head = text.includes("\n" + marker) ? text.split("\n" + marker, 1)[0] : text;
    writeFileSync(path, head.trimEnd() + "\n\n" + section, "utf8");
  }
}

function cpTree(from: string, to: string): void {
  mkdirSync(to, { recursive: true });
  for (const entry of readdirSync(from, { withFileTypes: true })) {
    const src = join(from, entry.name);
    const dst = join(to, entry.name);
    if (entry.isDirectory()) cpTree(src, dst);
    else copyFileSync(src, dst);
  }
}

function listHtml(root: string): string[] {
  const out: string[] = [];
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (entry.name.endsWith(".html")) out.push(full);
    }
  };
  walk(root);
  return out;
}

function countFiles(root: string): number {
  let count = 0;
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      if (entry.isDirectory()) walk(join(dir, entry.name));
      else count += 1;
    }
  };
  walk(root);
  return count;
}
