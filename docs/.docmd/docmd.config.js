// docmd site for pyscriptc. Source lives in docs/ (the user-facing pages);
// this config lives at docs/.docmd/ and every path in it is relative to that
// directory. docmd resolves src/out against the config file's directory and
// local plugin paths against the process working directory, so the build has
// to run with docs/.docmd as its cwd (see mise.toml docs:* tasks).
// Internal developer notes live in .agents/docs/ and are served by
// docmd.internal.config.js, not by this config.
//
// The docs are the /docs/ part of the single site at pyscriptc.dev
// (the root is the landing page, /compat/ is the compat page). The base is
// /docs/ so every asset, link, canonical URL and the sitemap point into the
// /docs/ subtree; the site assembly (apps/web/scripts/assemble.mts) copies this
// build to deploy/docs.
//
// docmd's bundled `llms` plugin writes llms.txt and llms-full.txt for every
// page at build time (title, description and the `llms: false` and `noindex`
// frontmatter opt-outs are honored). apps/web/scripts/assemble.mts then appends the
// public data files, which are not pages, as a post-build step.
//
// The `placeholders` plugin substitutes {{PYSC_COMPAT_URL}} and
// {{PYSC_DOCS_URL}} in page sources. Each placeholder reads its environment
// variable and falls back to the default in plugins/placeholders.js (next to
// this config).
import { readdirSync, readFileSync } from "node:fs";

// The compare pages are Astro pages served at /compare/ next to the docs,
// outside the docmd tree. docmd resolves root-relative nav paths inside the
// docs base, so the group links to absolute site URLs; the https prefix also
// marks them external, which keeps docmd's SPA router from intercepting the
// click (it only skips cross-origin or target=_blank links).
const SITE_URL = (process.env.PYSC_SITE_URL || "https://pyscriptc.dev").replace(/\/+$/, "");

function compareNavChildren() {
  const children = [{ title: "Overview", path: `${SITE_URL}/compare/` }];
  try {
    const compareDir = new URL("../../apps/web/src/data/compare/", import.meta.url);
    const tools = readdirSync(compareDir)
      .filter((name) => name.endsWith(".json"))
      .map((name) => JSON.parse(readFileSync(new URL(name, compareDir), "utf8")))
      .sort((a, b) => String(a.name).localeCompare(String(b.name)));
    for (const tool of tools) {
      children.push({ title: tool.name, path: `${SITE_URL}/compare/${tool.slug}/` });
    }
  } catch {
    /* facts files unreadable: the Overview link still ships */
  }
  return children;
}

export default {
  title: "pyscriptc",
  description:
    "Developer and agent documentation for pyscriptc: compile annotated Python to native binaries. Island is the floor and native is the ceiling.",
  url: "https://pyscriptc.dev/docs",
  src: "..",
  out: "../../dist/docs",
  base: "/docs/",
  engine: "js",
  plugins: {
    "./plugins/placeholders.js": {},
    "./plugins/og-image.js": {},
    // The `analytics` plugin injects the PostHog EU loader on every docs
    // page. It emits nothing unless PUBLIC_POSTHOG_TOKEN is set at build
    // time, so a tokenless build ships no analytics code at all.
    "./plugins/analytics.js": {},
    // The `theme-sync` plugin carries the site theme choice
    // (pyscriptc-theme, the sun/moon toggle on the Astro pages) into the
    // docs theme and writes docmd's own switch back to the shared key.
    "./plugins/theme-sync.js": {},
    // The ai plugin is a core plugin and loads on every build; `assistant:
    // false` makes generateScripts()/getAssets() emit nothing
    // (plugin-ai/dist/index.js checks `pluginOptions.assistant === false`).
    "ai": { "assistant": false },
  },
  logo: {
    light: "./assets/logo-256.png",
    dark: "./assets/logo-256.png",
    href: "/",
    alt: "pyscriptc",
    height: "28px",
  },
  favicon: "./assets/icon-64.png",
  layout: {
    spa: true,
    header: {
      enabled: true,
    },
    sidebar: {
      collapsible: true,
      defaultCollapsed: false,
    },
    optionsMenu: {
      // Header placement puts the search trigger and the theme switch on the
      // right of the page header; theme.css renders the switch as the same
      // detached circle the landing pill nav carries.
      position: "header",
      components: {
        search: true,
        themeSwitch: true,
      },
    },
    footer: {
      style: "minimal",
      content: "Apache-2.0 license.",
      branding: false,
    },
  },
  theme: {
    name: "default",
    appearance: "system",
    codeHighlight: true,
    customCss: ["./theme.css"],
  },
  minify: true,
  autoTitleFromH1: true,
  copyCode: true,
  pageNavigation: true,
  navigation: [
    { title: "Home", path: "/", icon: "house" },
    { title: "Getting started", path: "/getting-started/", icon: "rocket" },
    {
      title: "Guide",
      icon: "book-open",
      collapsible: true,
      children: [
        { title: "The Python subset", path: "/guide/python-subset/" },
        { title: "Comparison with other tools", path: "/guide/comparison/" },
        { title: "Using libraries", path: "/guide/libraries/" },
        { title: "HTTP", path: "/guide/http/" },
        { title: "Proven patterns", path: "/guide/proven-patterns/" },
        { title: "Serving Flask and FastAPI", path: "/guide/web-frameworks/" },
        { title: "Debugging and logs", path: "/guide/debugging/" },
        { title: "Mobile apps", path: "/guide/mobile/" },
        { title: "Desktop embedding", path: "/guide/desktop-library/" },
        { title: "Examples", path: "/examples/" },
      ],
    },
    {
      title: "Compare",
      icon: "scale",
      collapsible: true,
      children: compareNavChildren(),
    },
    {
      title: "Reference",
      icon: "list",
      collapsible: true,
      children: [
        { title: "CLI", path: "/reference/cli/" },
        { title: "Config", path: "/reference/config/" },
        { title: "Dependencies", path: "/reference/dependencies/" },
        { title: "Diagnostics", path: "/reference/diagnostics/" },
        { title: "Divergences from CPython", path: "/reference/divergences/" },
        { title: "What pyscriptc does not do", path: "/reference/non-goals/" },
        { title: "Distribution shapes and sizes", path: "/reference/distribution/" },
        { title: "The native driver (experimental)", path: "/reference/native-driver/" },
        { title: "Runtime pack and licenses", path: "/reference/runtime-pack/" },
        { title: "Ecosystem verdicts", path: "/reference/ecosystem-verdicts/" },
        { title: "Stability and contracts", path: "/reference/stability/" },
        { title: "Pipeline API (unstable)", path: "/reference/pipeline-api/" },
      ],
    },
    {
      title: "Project",
      icon: "wrench",
      collapsible: true,
      children: [
        { title: "Supported CPython versions", path: "/project/versions/" },
        { title: "Method and data", path: "/project/method-and-data/" },
        { title: "Telemetry", path: "/project/telemetry/" },
        { title: "Contributing", path: "/project/contributing/" },
      ],
    },
    { title: "GitHub", path: "https://github.com/sigilco/pyscriptc", icon: "github" },
  ],
};
