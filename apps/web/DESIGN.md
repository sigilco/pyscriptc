## pyscriptc Design System Specification & Governance

## 1. Philosophy: Restraint-First Editorial Precision

The pyscriptc design language is guided by **restraint-first, editorial precision**: a quiet paper-like canvas, deliberate use of a single interactive accent, and typography that carries the narrative. Light mode is the default canvas (drafting paper, `#faf9f6`); dark mode is its graphite counterpart (`#121417`). Both are first-class: every token has a value in each theme.

### Core Pillars
1. **Quiet Canvas, One Accent:** nearly all of the canvas is neutral (paper and ink in light mode, graphite in dark mode). The only chromatic accent is the logo's deep blue (`#1e5aa8` light, `#7fa8e0` dark). The logo's neon teal and the Python yellow are reserved for the hero motion layer and appear nowhere else.
2. **High-Conviction Typography:** Host Grotesk for narrative copy (self-hosted variable woff2 in `public/fonts/`), a system monospace stack for compiler flags, file names, benchmarks, and diagnostic logs.
3. **No Decorative Gimmicks:** Fake browser window chrome (colored window dots, artificial close buttons) are forbidden. Only functional chrome (minimal tab indicators `>_ filename.py`, sliding terminal runners) is permitted.
4. **Authentic Motion:** Animations serve architectural comprehension, not entertainment. Slow organic breathing (3.5s - 5.0s cycles) for background mesh grids; staggered 2-stage typing/terminal execution; smooth auto-looping carousels with hover-pause.

---

## 2. Design System Tokens & Base Architecture

The UI is built on **daisyUI 5** powered by **Tailwind CSS v4** (`@plugin "daisyui"` in `src/styles/global.css`).

### Token Source of Truth

All design tokens live in **`src/styles/theme.css`**, which is the single source of truth for color and typography variables. `src/styles/global.css` imports it first (`@import "./theme.css";`, before `@import "tailwindcss";`) and keeps only the box-sizing reset, the `html`/`body` rules, the global focus ring and the local utility classes (`.glow-quiet`, `.faint-word`, `.dot-grid`, `.pulse-anim`, the theme-toggle icon rules, plus the reduced-motion guard).

`src/styles/compat.css`, `compare.css` and `receipts.css` read the same tokens, so every page of the Astro app cannot drift apart. The docs theme (`docs/.docmd/theme.css`) maps the docmd variables onto the same values.

### Theme Resolution

Light tokens live on `:root`. Dark tokens apply through `:root[data-theme="dark"]` (set by the inline boot script in `src/components/ThemeScript.astro`, which reads the persisted `pyscriptc-theme` localStorage choice and falls back to `prefers-color-scheme`) or, with no stored choice and no script, through `@media (prefers-color-scheme: dark)` on `:root:not([data-theme="light"])`. An explicit `[data-theme="light"]` always wins over the media query. The sun/moon toggle in `HeaderPillNav` flips `data-theme` and writes `pyscriptc-theme`; on the docs, `docs/.docmd/plugins/theme-sync.js` carries the shared key into docmd's own `docmd-theme` mechanism and writes docmd's theme switch back, so the choice follows the reader across landing, compat, compare, receipts and docs.

### Token Inventory

| Variable | Light | Dark | Role |
| --- | --- | --- | --- |
| `--color-bg-base` | `#faf9f6` | `#121417` | Page canvas (paper / graphite) |
| `--color-bg-surface` | `#ffffff` | `#191c21` | Raised surfaces, cards |
| `--color-bg-card` | `rgba(255,255,255,0.9)` | `rgba(25,28,33,0.72)` | Translucent card fill |
| `--color-bg-elev` | `#f0eee8` | `#22262d` | Recessed blocks |
| `--color-glass` | `rgba(255,255,255,0.88)` | `rgba(25,28,33,0.8)` | Floating chrome (pill nav) |
| `--color-border` | `#e3e0d8` | `#2c3038` | Hairline borders |
| `--color-border-strong` | `#d4d0c6` | `#3d434f` | Hairlines that need more presence |
| `--color-text-primary` | `#17191d` | `#eeede8` | Headings, primary copy (ink) |
| `--color-text-secondary` | `#5e6068` | `#a2a6af` | Supporting copy |
| `--color-text-muted` | `#8c8a83` | `#6f737c` | Tertiary, metadata |
| `--color-on-accent` | `#ffffff` | `#0c1624` | Text on accent fills |
| `--color-accent` | `#1e5aa8` | `#7fa8e0` | The one interactive accent |
| `--color-accent-strong` | `#174b9a` | `#9bbded` | Accent hover / emphasis |
| `--color-accent-soft` | `#e5edf8` | `#1a2433` | Accent washes and active pills |
| `--color-accent-border` | `rgba(30,90,168,0.35)` | `rgba(127,168,224,0.4)` | Accent hairline borders |
| `--color-accent-slate` | `#8c8a83` | `#6f737c` | Neutral accent, the logo's cool grey |
| `--color-status-full` | `#2f7a50` | `#5cc58a` | Data state: native |
| `--color-status-partial` | `#8a6410` | `#e0b354` | Data state: island |
| `--color-status-none` | `#b23b2e` | `#f07e70` | Data state: blocked |
| `--color-code` | `#15171b` | `#0b0c0e` | Code block ground, near-black in both themes |
| `--color-code-ink` | `#edebe4` | `#e6e4dd` | Code text |
| `--color-code-muted` | `#9a978e` | `#8d8b84` | Code comments |
| `--color-code-accent` | `#8fbbf2` | `#8fbbf2` | Code highlight |
| `--motion-teal` | `#0e7c86` | `#31e8f5` | Hero motion layer only |
| `--motion-yellow` | `#d97706` | `#fbbf24` | Hero motion layer only |
| `--font-sans` | `"Host Grotesk Variable", system stack` | same | Narrative copy |
| `--font-mono` | system monospace stack | same | Code, metrics, diagnostics, wordmark |
| `--radius-card` / `--radius-pill` / `--radius-control` | `18px` / `999px` / `10px` | same | Card, pill and control radii |

Keyframes (`pulse-anim`, `progress-up-down`, `progress-ltr`) are also defined in `theme.css`.

### Where the Accent Comes From

The logo (`public/logo-512.png`) is a teal-and-blue snake. Its dominant colors, measured from the PNG, are:

| Color | Role in the logo | Use in the UI |
| --- | --- | --- |
| `#31e8f5` | the bright teal of the head | Hero motion layer only |
| `#174b9a`, `#1e61a8` | the deep blue of the body | **The accent** (`--color-accent`) |
| `#3885b1` | the mid blue of the transitions | motion layer only |
| `#b4bec8`, `#7a8ca0` | the cool greys of the trails | `--color-accent-slate`, ink ladder |

The accent is the deep blue family. The bright teal is the one color that reads as neon, so it never touches chrome.

### Color Policy

- **Neutral canvas:** the page ground is paper (`#faf9f6`) with an ink ladder in light mode and graphite (`#121417`) in dark mode. Neutrals carry almost all of the surface area.
- **One accent:** `--color-accent` is the only chromatic color used for interactive chrome (links, focus rings, active states, the compat headline stat). There is no second accent and no accent ramp beyond `accent` / `accent-strong` / `accent-soft` / `accent-border`.
- **No glow:** no colored `box-shadow` anywhere in the chrome. The only shadow utility is `.glow-quiet`, a neutral halo for the landing hero.
- **Status color is data, never decoration:** `--color-status-full`, `--color-status-partial` and `--color-status-none` carry the compat taxonomy (native, island, blocked). They appear on a dot, a badge or a cell, never on a large text block or a wide surface.
- **Motion layer:** `--motion-teal` and `--motion-yellow` are confined to the landing hero mesh (`HeroMeshGrid`). Nothing else may use them.
- **Banned:** `#00c2ff`, `#22d3ee`, `#0284c7`, `#38bdf8`, `#a5f3fc`, and every Tailwind `cyan-*` / `sky-*` class. A grep for those strings over `apps/web/src` and `docs/.docmd` must come back empty.
- Arbitrary hex values in components must map to a token above; ad-hoc hex outside the motion layer is rejected in review.

---

## 3. Component Composition Rules

> [!IMPORTANT]
> **Strict Governance:** No UI component may be constructed outside the design system. Every visual element must either:
> 1. Use a standard daisyUI base component / utility class (`btn`, `card`, `badge`, `modal`, `tabs`, `progress`), OR
> 2. Compose daisyUI base styles and semantic Tailwind tokens. Ad-hoc arbitrary inline hex hacks without token mapping are rejected in code review.

### Standard Component Patterns
- **Floating Pill Capsule Navigation (`HeaderPillNav`):**
  - Floating capsule anchored with `fixed top-5 left-0 right-0 z-50 flex justify-center`.
  - pyscriptc logo plus a mono `pyscriptc` wordmark, then the section links (Docs, Compat, Examples, Playground); the active section gets the `accent-soft` pill. Compare is not a nav link: the compare pages live in the docs sidebar as a Compare group and stay public for SEO.
  - GitHub is the prominent nav item: a solid accent pill button with the mark, the label and the live star count. The count is fetched at build time into `src/data/siteStats.json` (`scripts/fetch-site-stats.mts`, committed fallback, no runtime third-party call).
  - The sun/moon line-icon toggle is a detached circular button to the right of the pill (same glass chrome), switching `data-theme` and persisting `pyscriptc-theme`; the icon glyphs are CSS-driven (`.site-theme-icon-sun` / `.site-theme-icon-moon` in `global.css`) so the right one shows before hydration. On the docs, the options menu sits in the page header and `theme.css` renders the same circular switch.
  - Minimal hamburger menu trigger on mobile viewports; the menu closes on outside pointerdown and Escape (focus returns to the trigger).
  - Sits on `bg-[var(--color-glass)] border-[var(--color-border)] backdrop-blur-xl`.
  - Shared by the landing page, compat, compare, receipts, examples and playground, so the pages read as one site. The docs carry their own docmd header; `theme-sync.js` keeps the theme choice in sync.
- **Footer (`Footer.astro`):**
  - Single quiet row: logo and mono wordmark, then Privacy, GitHub, X and LinkedIn links (social links are labelled exactly `X` and `LinkedIn`); a muted meta line carries the copyright and the "Made with ❤️ from Spain" tag.
  - Hairline top border on `--color-bg-base`, 13px muted links that turn accent on hover.
- **Metric Cards (`BenchmarkRow`):**
  - Prominent metric value positioned at the **top** of the card in high-contrast typography (`text-5xl sm:text-6xl font-black`).
  - Narrative explanation anchored at the **bottom** (`text-xs sm:text-sm font-mono opacity-90`).
  - Tinted surface background using neutral washes over `--color-bg-surface`.
- **Interactive Carousels (`LumioCarousel`, `IsometricSurfaceStack`):**
  - Continuous auto-looping on a predictable interval (~7.5s - 8s).
  - Explicit hover-pause behavior (`onMouseEnter={() => setIsPaused(true)}`).
  - Clear stepped progress indicators and active highlight states.
- **Terminal Chrome (terminal drawer pattern):**
  - Minimal top tab bar (`>_ filename.py`) with CPython 3.14 target note.
  - Phase 1: Code typewriter syntax rendering.
  - Phase 2: Popping slide-down terminal drawer executing `$ pyscriptc compile` with stdout.

---

## 4. The Social Card

The Open Graph card is `public/og-image.png`, 1200x630, rendered from `og/og-image.html` by `og/render.mjs` (`node og/render.mjs`). The template inlines the site tokens, so the card follows the palette; the render script fails if the card is not exactly 1200x630 or if any block overflows. `og/README.md` has the regeneration steps.

The card carries the logo mark, the wordmark, the pitch "Compile annotated Python to a native binary.", a terminal snippet with the compile command and its output, and the site URL. Every page of the site (`/`, `/compat/`, `/docs/`) points at the same image with `og:image`, `og:image:width`, `og:image:height`, `og:image:alt` and `twitter:card=summary_large_image`.

---

## 5. Analytics

The site carries privacy-respecting PostHog analytics (EU host), loaded lazily from `src/lib/analytics.ts` through `src/components/Analytics.astro`. The loader renders nothing and only runs when the build had a `PUBLIC_POSTHOG_TOKEN`; without it no analytics code ships at all.

The design rules for anything that is tracked:

- Tracking is declarative: an element opts in with `data-ph-event="<name>"` and carries `data-ph-label="<which one>"` when the same event fires from several places. The PostHog autocapture allowlist is limited to those elements, so nothing else on the page is captured.
- Tracked elements are ordinary links and buttons; no tracked element is visually distinct from its neighbours. Analytics must not change the design.
- The privacy posture (cookieless, no person profiles, no session recording, DNT and GPC respected, no IP stored) lives in `src/lib/analytics-config.ts` and is asserted by the unit tests.
