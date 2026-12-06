// docmd plugin: share the site theme choice with the docs.
//
// The Astro pages persist the sun/moon toggle under `pyscriptc-theme`
// (apps/web/src/components/HeaderPillNav.tsx). docmd keeps its own
// `docmd-theme` key and resolves it in templates/partials/theme-init.js,
// which runs before plugin head scripts. This script bridges the two:
//
//   - a stored pyscriptc-theme wins on load: it is copied into docmd-theme
//     (so docmd's SPA navigations keep it) and applied to <html data-theme>
//     before first paint, with the highlight.js stylesheet pair re-toggled
//     the same way theme-init.js does;
//   - a MutationObserver writes pyscriptc-theme whenever docmd's own theme
//     switch changes data-theme, so the choice follows the reader across
//     the landing, compat, compare, receipts and docs.
//
// With no stored choice, docmd's own resolution (appearance: "system",
// i.e. prefers-color-scheme) applies unchanged.

const SHARED_KEY = "pyscriptc-theme";
const DOCMD_KEY = "docmd-theme";

export const plugin = {
  name: "theme-sync",
  version: "0.1.0",
  capabilities: ["head"],
};

export function generateScripts(config, options, target) {
  if (target === "body") return "";
  return `<script>(function(){
try {
  var shared = localStorage.getItem(${JSON.stringify(SHARED_KEY)});
  if (shared === "light" || shared === "dark") {
    localStorage.setItem(${JSON.stringify(DOCMD_KEY)}, shared);
    document.documentElement.setAttribute("data-theme", shared);
    var lightLink = document.getElementById("hljs-light");
    var darkLink = document.getElementById("hljs-dark");
    if (lightLink && darkLink) {
      lightLink.disabled = shared === "dark";
      darkLink.disabled = shared !== "dark";
    }
  }
  new MutationObserver(function () {
    var t = document.documentElement.getAttribute("data-theme");
    if (t === "light" || t === "dark") {
      try { localStorage.setItem(${JSON.stringify(SHARED_KEY)}, t); } catch (e) {}
    }
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
} catch (e) {}
})();</script>`;
}
