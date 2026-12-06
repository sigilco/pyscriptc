import React, { useEffect, useRef, useState } from "react";
import siteStats from "../data/siteStats.json";

export type SiteSection = "docs" | "compat" | "examples" | "playground";

export interface HeaderPillNavProps {
  active?: SiteSection;
  docsUrl?: string;
  compatUrl?: string;
  examplesUrl?: string;
  playgroundUrl?: string;
  githubUrl?: string;
}

const THEME_KEY = "pyscriptc-theme";

// Compact star count for the GitHub pill: exact under 1k, one-decimal k above.
function formatStars(count: number): string {
  if (count < 1000) return String(count);
  const k = count / 1000;
  return `${k >= 10 ? Math.round(k) : k.toFixed(1).replace(/\.0$/, "")}k`;
}

const GITHUB_STARS = formatStars(siteStats.githubStars);

function SunIcon() {
  return (
    <svg
      aria-hidden="true"
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="site-theme-icon-sun"
    >
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2" />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg
      aria-hidden="true"
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="site-theme-icon-moon"
    >
      <path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z" />
    </svg>
  );
}

function GitHubIcon() {
  return (
    <svg
      aria-hidden="true"
      width="14"
      height="14"
      viewBox="0 0 16 16"
      fill="currentColor"
      className="shrink-0"
    >
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

function StarIcon() {
  return (
    <svg
      aria-hidden="true"
      width="11"
      height="11"
      viewBox="0 0 24 24"
      fill="currentColor"
      className="shrink-0"
    >
      <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z" />
    </svg>
  );
}

// Detached circular theme button: same chrome as the pill, its own target.
function ThemeToggle() {
  const toggle = () => {
    const current = document.documentElement.getAttribute("data-theme");
    const next =
      current === "dark" ||
      (current !== "light" &&
        window.matchMedia("(prefers-color-scheme: dark)").matches)
        ? "light"
        : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try {
      window.localStorage.setItem(THEME_KEY, next);
    } catch {
      /* storage unavailable: the choice lasts for this page only */
    }
  };
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label="Switch theme"
      className="pointer-events-auto inline-flex items-center justify-center w-11 h-11 md:w-12 md:h-12 ml-2 shrink-0 rounded-full border border-[var(--color-border)] bg-[var(--color-glass)] backdrop-blur-xl text-[var(--color-accent)] shadow-[0_12px_36px_rgba(0,0,0,0.18)] hover:bg-[var(--color-accent-soft)] transition-colors"
    >
      <SunIcon />
      <MoonIcon />
    </button>
  );
}

export const HeaderPillNav: React.FC<HeaderPillNavProps> = ({
  active,
  docsUrl = "/docs/",
  compatUrl = "/compat/",
  examplesUrl = "/docs/examples/",
  playgroundUrl = "/playground/",
  githubUrl = "https://github.com/sigilco/pyscriptc",
}) => {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const burgerRef = useRef<HTMLButtonElement>(null);

  // The mobile menu is a disclosure, not a modal: no focus trap, but it
  // closes on outside pointerdown and on Escape (which returns focus to the
  // burger). Both listeners live only while the menu is open.
  useEffect(() => {
    if (!mobileMenuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setMobileMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileMenuOpen(false);
        burgerRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [mobileMenuOpen]);

  const links: { section?: SiteSection; label: string; href: string }[] = [
    { section: "docs", label: "Docs", href: docsUrl },
    { section: "compat", label: "Compat", href: compatUrl },
    { section: "examples", label: "Examples", href: examplesUrl },
    { section: "playground", label: "Playground", href: playgroundUrl },
  ];

  const linkClass = (section?: SiteSection) =>
    `px-3 py-[7px] rounded-full text-[13px] font-semibold whitespace-nowrap transition-colors ${
      section === active
        ? "bg-[var(--color-accent-soft)] text-[var(--color-accent)]"
        : "text-[var(--color-text-muted)] hover:text-[var(--color-text-primary)]"
    }`;

  const githubButtonClass =
    "hidden md:inline-flex items-center gap-1.5 ml-1 px-3 py-[7px] rounded-full text-[13px] font-semibold whitespace-nowrap bg-[var(--color-accent)] text-[var(--color-on-accent)] hover:bg-[var(--color-accent-strong)] transition-colors";

  return (
    <header className="fixed top-5 left-0 right-0 z-50 flex justify-center px-2 pointer-events-none">
      <div ref={rootRef} className="pointer-events-auto relative flex items-center">
        <nav
          className="inline-flex items-center gap-1 px-2 py-1.5 rounded-full border border-[var(--color-border)] bg-[var(--color-glass)] backdrop-blur-xl shadow-[0_12px_36px_rgba(0,0,0,0.18)]"
          aria-label="Main Navigation"
        >
          <a
            href="/"
            className="flex items-center gap-2 py-0.5 pl-1.5 pr-2 rounded-full hover:opacity-80 transition-opacity"
            aria-label="pyscriptc home"
          >
            <img
              src="/icon-64.png"
              alt="pyscriptc logo"
              width={26}
              height={26}
              className="w-[26px] h-[26px] object-contain shrink-0"
            />
            <span className="font-mono font-bold text-sm tracking-tight text-[var(--color-text-primary)]">
              pyscriptc
            </span>
          </a>

          <div className="hidden md:flex items-center">
            {links.map((link) => (
              <a key={link.label} href={link.href} className={linkClass(link.section)}>
                {link.label}
              </a>
            ))}
          </div>

          <a
            href={githubUrl}
            target="_blank"
            rel="noopener noreferrer"
            data-ph-event="outbound_click"
            data-ph-label="nav_github"
            className={githubButtonClass}
          >
            <GitHubIcon />
            GitHub
            <span className="inline-flex items-center gap-1 text-[12px] opacity-85">
              <StarIcon />
              {GITHUB_STARS}
            </span>
          </a>

          <div className="md:hidden flex items-center">
            <button
              ref={burgerRef}
              onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
              className="flex items-center justify-center w-7 h-7 rounded-full border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors"
              aria-label="Toggle Navigation Menu"
              aria-expanded={mobileMenuOpen}
              aria-controls="site-mobile-menu"
            >
              <svg
                className="w-3.5 h-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <line x1="4" y1="6" x2="20" y2="6" />
                <line x1="4" y1="12" x2="20" y2="12" />
                <line x1="4" y1="18" x2="20" y2="18" />
              </svg>
            </button>
          </div>
        </nav>

        {mobileMenuOpen && (
          <div
            id="site-mobile-menu"
            className="absolute top-full left-1/2 mt-2 w-[min(19rem,calc(100vw-2rem))] -translate-x-1/2 p-2 rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass)] backdrop-blur-2xl shadow-xl md:hidden"
          >
            <div className="flex flex-col text-[13px] font-semibold">
              {links.map((link) => (
                <a
                  key={link.label}
                  href={link.href}
                  onClick={() => setMobileMenuOpen(false)}
                  className={`px-3 py-2 rounded-lg transition-colors ${
                    link.section !== undefined && link.section === active
                      ? "bg-[var(--color-accent-soft)] text-[var(--color-accent)]"
                      : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-accent-soft)]"
                  }`}
                >
                  {link.label}
                </a>
              ))}
              <a
                href={githubUrl}
                target="_blank"
                rel="noopener noreferrer"
                data-ph-event="outbound_click"
                data-ph-label="nav_github"
                onClick={() => setMobileMenuOpen(false)}
                className="flex items-center justify-between gap-3 px-3 py-2 rounded-lg text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-accent-soft)] transition-colors"
              >
                <span className="inline-flex items-center gap-2">
                  <GitHubIcon />
                  GitHub
                </span>
                <span className="inline-flex items-center gap-1 text-[12px] text-[var(--color-text-muted)]">
                  <StarIcon />
                  {GITHUB_STARS}
                </span>
              </a>
            </div>
          </div>
        )}

        <ThemeToggle />
      </div>
    </header>
  );
};

export default HeaderPillNav;
