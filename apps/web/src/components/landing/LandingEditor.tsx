import React, { useEffect, useRef, useState } from "react";
import { m } from "../../i18n";
import { playgroundHrefForSource } from "../../lib/playground-share";
import presetsData from "../../data/editorPresets.json";

interface EditorLine {
  text: string;
  tone?: "cmd" | "hl" | "bad" | "warn" | "muted";
}

interface EditorPreset {
  id: string;
  file: string;
  code: string;
  command: string;
  output: EditorLine[];
  build: EditorLine[];
  why: string;
  highlighted: string;
}

const PRESETS = presetsData as EditorPreset[];

const PRESET_NAMES: Record<string, () => string> = {
  classify: m.landing_editor_preset_classify,
  transform: m.landing_editor_preset_transform,
  fetch: m.landing_editor_preset_fetch,
  flask: m.landing_editor_preset_flask,
};

const TABS = ["output", "build", "why"] as const;
type Tab = (typeof TABS)[number];

const TAB_LABELS: Record<Tab, () => string> = {
  output: m.landing_editor_tab_output,
  build: m.landing_editor_tab_build,
  why: m.landing_editor_tab_why,
};

function presetName(id: string): string {
  return PRESET_NAMES[id]?.() ?? id;
}

function Lines({ lines }: { lines: EditorLine[] }) {
  return (
    <div className="ld-ed-lines">
      {lines.map((line, i) => (
        <div key={i} className={`ld-ed-line${line.tone ? ` ld-ed-line--${line.tone}` : ""}`}>
          {line.text}
        </div>
      ))}
    </div>
  );
}

export default function LandingEditor() {
  const [selected, setSelected] = useState(PRESETS[0]?.id ?? "");
  const [tab, setTab] = useState<Tab>("output");
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuIndex, setMenuIndex] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  const preset = PRESETS.find((p) => p.id === selected) ?? PRESETS[0];
  const lineCount = preset ? preset.code.split("\n").length : 0;
  const lineNumbers = Array.from({ length: lineCount }, (_, i) => i + 1).join("\n");

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setMenuOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [menuOpen]);

  const selectPreset = (id: string) => {
    setSelected(id);
    setMenuOpen(false);
    buttonRef.current?.focus();
  };

  const onButtonKeyDown = (e: React.KeyboardEvent) => {
    if (!menuOpen) {
      if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        setMenuIndex(Math.max(0, PRESETS.findIndex((p) => p.id === selected)));
        setMenuOpen(true);
      }
      return;
    }
    if (e.key === "Escape") {
      setMenuOpen(false);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const delta = e.key === "ArrowDown" ? 1 : -1;
      setMenuIndex((i) => (i + delta + PRESETS.length) % PRESETS.length);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      const target = PRESETS[menuIndex];
      if (target) selectPreset(target.id);
    } else if (e.key === "Tab") {
      setMenuOpen(false);
    }
  };

  const onTabKeyDown = (e: React.KeyboardEvent) => {
    const idx = TABS.indexOf(tab);
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      e.preventDefault();
      setTab(TABS[(idx + 1) % TABS.length]);
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      setTab(TABS[(idx + TABS.length - 1) % TABS.length]);
    }
  };

  if (!preset) return null;

  const tabLines: Record<Tab, EditorLine[]> = {
    output: preset.output,
    build: preset.build,
    why: [{ text: preset.why }],
  };

  return (
    <div className="ld-editor">
      <div className="ld-editor-picker" ref={rootRef}>
        <button
          ref={buttonRef}
          type="button"
          className="ld-editor-pill"
          aria-haspopup="listbox"
          aria-expanded={menuOpen}
          aria-activedescendant={menuOpen ? `ld-ed-opt-${PRESETS[menuIndex]?.id}` : undefined}
          aria-label={m.landing_editor_preset_label()}
          onClick={() => {
            setMenuIndex(Math.max(0, PRESETS.findIndex((p) => p.id === selected)));
            setMenuOpen((o) => !o);
          }}
          onKeyDown={onButtonKeyDown}
        >
          <span className="ld-editor-pill-kind">{m.landing_editor_example()}</span>
          <span className="ld-editor-pill-name">{presetName(preset.id)}</span>
          <svg
            className="ld-editor-pill-chev"
            width="12"
            height="12"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M6 9l6 6 6-6" />
          </svg>
        </button>
        {menuOpen && (
          <ul
            className="ld-editor-menu"
            role="listbox"
            aria-label={m.landing_editor_preset_label()}
          >
            {PRESETS.map((p, i) => (
              <li
                key={p.id}
                id={`ld-ed-opt-${p.id}`}
                role="option"
                aria-selected={p.id === selected}
                className={`ld-editor-menu-item${p.id === selected ? " ld-editor-menu-item--active" : ""}${i === menuIndex ? " ld-editor-menu-item--focus" : ""}`}
                onMouseEnter={() => setMenuIndex(i)}
                onClick={() => selectPreset(p.id)}
              >
                <span>{presetName(p.id)}</span>
                <span className="ld-editor-menu-file">{p.file}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="ld-editor-frame">
        <div className="ld-editor-bar">
          <span className="ld-editor-file">{preset.file}</span>
          <button type="button" className="ld-editor-run" onClick={() => setTab("output")}>
            {m.landing_editor_run()}
          </button>
        </div>
        <div className="ld-editor-body">
          <div className="ld-editor-code">
            <pre className="ld-editor-gutter" aria-hidden="true">
              {lineNumbers}
            </pre>
            <div
              className="ld-editor-src"
              // shiki-highlighted markup generated at build time by scripts/editor-presets.mts
              dangerouslySetInnerHTML={{ __html: preset.highlighted }}
            />
          </div>
          <div className="ld-editor-side">
            <div className="ld-editor-tabs" role="tablist" aria-label={m.landing_editor_tabs_label()} onKeyDown={onTabKeyDown}>
              {TABS.map((t) => (
                <button
                  key={t}
                  type="button"
                  role="tab"
                  id={`ld-ed-tab-${t}`}
                  aria-selected={tab === t}
                  aria-controls={`ld-ed-panel-${t}`}
                  className={`ld-editor-tab${tab === t ? " ld-editor-tab--active" : ""}`}
                  onClick={() => setTab(t)}
                >
                  {TAB_LABELS[t]()}
                </button>
              ))}
            </div>
            <div
              className="ld-editor-panel"
              role="tabpanel"
              id={`ld-ed-panel-${tab}`}
              aria-labelledby={`ld-ed-tab-${tab}`}
            >
              <Lines lines={tabLines[tab]} />
            </div>
          </div>
        </div>
      </div>

      <div className="ld-editor-foot">
        <span>{m.landing_editor_footer()}</span>
        <a
          className="ld-editor-playground"
          href="/playground/"
          onClick={(e) => {
            e.preventDefault();
            void playgroundHrefForSource(preset.code).then((href) => {
              window.location.assign(href);
            });
          }}
        >
          {m.landing_editor_playground()}
        </a>
      </div>
    </div>
  );
}
