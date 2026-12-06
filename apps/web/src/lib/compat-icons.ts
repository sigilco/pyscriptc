// Inline SVG path data for the compat page glyphs: the three verdicts
// (shape plus colour, so the legend never relies on colour alone) and the
// four entry kinds. Shared by the static heat grid/legend markup and the
// React explorer island.

export const COMPAT_ICONS: Record<string, string> = {
  native: '<path d="M4 12.5l5 5L20 6.5"/>',
  partly: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor"/>',
  blocked: '<path d="M6 6l12 12M18 6L6 18"/>',
  library: '<path d="M21 8l-9-5-9 5v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/>',
  stdlib: '<path d="M4 5a2 2 0 0 1 2-2h14v15H6a2 2 0 0 0-2 2z"/><path d="M4 20a2 2 0 0 0 2 1h14"/>',
  builtin: '<path d="M9 4H7a2 2 0 0 0-2 2v4l-2 2 2 2v4a2 2 0 0 0 2 2h2M15 4h2a2 2 0 0 1 2 2v4l2 2-2 2v4a2 2 0 0 1-2 2h-2"/>',
  language: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
  chevron: '<path d="M9 6l6 6-6 6"/>',
};
