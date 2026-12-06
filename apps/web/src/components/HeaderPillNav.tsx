import React, { useState } from "react";

export type SiteSection = "docs" | "compat" | "examples" | "compare" | "playground";

export interface HeaderPillNavProps {
  active?: SiteSection;
  docsUrl?: string;
  compatUrl?: string;
  examplesUrl?: string;
  compareUrl?: string;
  playgroundUrl?: string;
  githubUrl?: string;
}

const THEME_KEY = "pyscriptc-theme";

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
      className="inline-flex items-center justify-center w-[30px] h-[30px] ml-1.5 rounded-full border border-[var(--color-border)] text-[var(--color-accent)] hover:bg-[var(--color-accent-soft)] transition-colors"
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
  compareUrl = "/compare/",
  playgroundUrl = "/playground/",
  githubUrl = "https://github.com/sigilco/pyscriptc",
}) => {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const links: { section?: SiteSection; label: string; href: string; external?: boolean }[] = [
    { section: "docs", label: "Docs", href: docsUrl },
    { section: "compat", label: "Compat", href: compatUrl },
    { section: "examples", label: "Examples", href: examplesUrl },
    { section: "compare", label: "Compare", href: compareUrl },
    { section: "playground", label: "Playground", href: playgroundUrl },
    { label: "GitHub", href: githubUrl, external: true },
  ];

  const linkClass = (section?: SiteSection, external?: boolean) =>
    `px-3 py-[7px] rounded-full text-[13px] font-semibold whitespace-nowrap transition-colors ${
      !external && section === active
        ? "bg-[var(--color-accent-soft)] text-[var(--color-accent)]"
        : "text-[var(--color-text-muted)] hover:text-[var(--color-text-primary)]"
    }`;

  return (
    <header className="fixed top-5 left-0 right-0 z-50 flex justify-center px-2 pointer-events-none">
      <nav
        className="pointer-events-auto inline-flex items-center gap-1 px-2 py-1.5 rounded-full border border-[var(--color-border)] bg-[var(--color-glass)] backdrop-blur-xl shadow-[0_12px_36px_rgba(0,0,0,0.18)]"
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
          {links.map((link) =>
            link.external ? (
              <a
                key={link.label}
                href={link.href}
                target="_blank"
                rel="noopener noreferrer"
                data-ph-event="outbound_click"
                data-ph-label="nav_github"
                className={linkClass(link.section, true)}
              >
                {link.label}
              </a>
            ) : (
              <a key={link.label} href={link.href} className={linkClass(link.section)}>
                {link.label}
              </a>
            ),
          )}
        </div>

        <ThemeToggle />

        <div className="md:hidden flex items-center">
          <button
            onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
            className="flex items-center justify-center w-7 h-7 rounded-full border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors"
            aria-label="Toggle Navigation Menu"
            aria-expanded={mobileMenuOpen}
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
        <div className="pointer-events-auto absolute top-16 left-4 right-4 max-w-xs mx-auto p-2 rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass)] backdrop-blur-2xl shadow-xl md:hidden">
          <div className="flex flex-col text-[13px] font-semibold">
            {links.map((link) =>
              link.external ? (
                <a
                  key={link.label}
                  href={link.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => setMobileMenuOpen(false)}
                  className="px-3 py-2 rounded-lg text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-accent-soft)] transition-colors"
                >
                  {link.label}
                </a>
              ) : (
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
              ),
            )}
          </div>
        </div>
      )}
    </header>
  );
};

export default HeaderPillNav;
