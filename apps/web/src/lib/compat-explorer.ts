// The compat explorer model: turns data/compat/compat.json into the flat
// entry list the page renders (heat grids, legend, filterable table). Every
// number comes from the data file; the page cannot claim more than the data
// says. Serializable: the same objects feed the static markup and the React
// island props.

import type { CompatData, PackageRow, SupportRow } from "./compat";

export type CompatKind = "library" | "stdlib" | "builtin" | "language";

// The three verdicts the page shows. The data's "none" verdict reads
// "Mostly blocked" here; "full" reads "Native" and "partial" "Partly".
export type CompatVerdict = "native" | "partly" | "blocked";

export const VERDICT_ORDER: CompatVerdict[] = ["native", "partly", "blocked"];

export const VERDICT_LABEL: Record<CompatVerdict, string> = {
  native: "Native",
  partly: "Partly",
  blocked: "Mostly blocked",
};

export const KIND_LABEL: Record<CompatKind, string> = {
  library: "Library",
  stdlib: "Standard library",
  builtin: "Builtins",
  language: "Language",
};

// The heat grid shows one row per kind, in this order.
export const KIND_ORDER: CompatKind[] = ["library", "stdlib", "builtin", "language"];

// The Kind column uses the short kind name, the heat rows the plural label.
export const KIND_CELL_LABEL: Record<CompatKind, string> = {
  library: "Library",
  stdlib: "Stdlib",
  builtin: "Builtin",
  language: "Language",
};

// The kind filter options read like the heat row labels.
export const KIND_FILTER_LABEL: Record<CompatKind, string> = {
  library: "Libraries",
  stdlib: "Standard library",
  builtin: "Builtins",
  language: "Language",
};

export interface CompatLink {
  label: string;
  href: string;
}

export interface CompatPlane {
  definitions: number;
  native: number;
  island: number;
  blocked: number;
}

// What the "Native share" column draws.
export type CompatShare =
  | { type: "plane"; plane: CompatPlane }
  | { type: "probes"; probes: number; pass: number; fence: number }
  | { type: "gaps"; gaps: number };

export interface CompatDetail {
  // One factual line: counts for the entry, never a verdict.
  counts: string;
  // Top blockers, already formatted ("PS2002 x42", a fence description).
  blockers: string[];
  // Extra muted context (a support row's unsupported note).
  note?: string;
  // Repo-relative path the reader can hand to `pyscriptc coverage`.
  coverage: string | null;
}

export interface CompatEntry {
  id: string;
  name: string;
  kind: CompatKind;
  verdict: CompatVerdict;
  share: CompatShare;
  detail: CompatDetail;
  sources: CompatLink[];
}

export interface CompatHeadline {
  percent: number;
  some: number;
  total: number;
  blocked: number;
}

export interface CompatHeatRow {
  kind: CompatKind;
  label: string;
  ok: number;
  total: number;
  // Squares sorted Native, Partly, Mostly blocked like the mock. The id
  // keys the interactive selection in the explorer island.
  squares: { id: string; name: string; verdict: CompatVerdict }[];
}

// The repo base the probe/score links point at. The page passes
// siteLinks.github so PUBLIC_GITHUB_URL keeps working.
export const DEFAULT_GITHUB = "https://github.com/sigilco/pyscriptc";

function verdictOf(status: "full" | "partial" | "none"): CompatVerdict {
  if (status === "full") return "native";
  if (status === "partial") return "partly";
  return "blocked";
}

function languageVerdict(row: {
  outcomes: Record<string, number>;
}): CompatVerdict {
  const pass = row.outcomes["pass"] ?? 0;
  const fence = row.outcomes["fence"] ?? 0;
  if (pass === 0) return "blocked";
  if (fence === 0) return "native";
  return "partly";
}

function libraryEntry(pkg: PackageRow, github: string): CompatEntry {
  const plane = pkg.plane;
  const blockers = pkg.codes.slice(0, 3).map((c) => `${c.code} x${c.count}`);
  return {
    id: `library.${pkg.name}`,
    name: pkg.name,
    kind: "library",
    verdict: verdictOf(pkg.status),
    share: { type: "plane", plane },
    detail: {
      counts:
        `${plane.native} native, ${plane.island} island, ${plane.blocked} blocked` +
        ` of ${plane.definitions} definitions`,
      blockers,
      coverage: `benchmarks/compat/top100/src/${pkg.import_name}`,
    },
    sources: [
      { label: "PyPI", href: pkg.pypi },
      {
        label: "probe",
        href: `${github}/tree/master/benchmarks/compat/top100/src/${pkg.import_name}`,
      },
    ],
  };
}

function supportEntry(row: SupportRow, kind: CompatKind, github: string): CompatEntry[] {
  const gaps = row.fences.length;
  const blockers = [...new Set(row.fences)].slice(0, 5);
  const unsupported = row.unsupported.filter((u) => u.trim().length > 0);
  const names = row.names.length > 0 ? row.names : [row.label.replace(/`/g, "")];
  // One row per name, the way the incumbent compat sites list one row per
  // API: a name is findable by search and costs its own heat square. The
  // probe group measures the names jointly, so every fanned row carries the
  // group's shared verdict, and the detail says so.
  const joint = names.length > 1;
  return names.map((name) => ({
    id: joint ? `${row.id}.${name}` : row.id,
    name,
    kind,
    verdict: verdictOf(row.status),
    share: { type: "gaps", gaps } as CompatShare,
    detail: {
      counts: joint ? `${row.count} names probed jointly` : `${row.count} names probed`,
      blockers,
      note: unsupported.length > 0 ? unsupported.join("; ") : undefined,
      coverage: null,
    },
    sources: [
      { label: "probe", href: `${github}/blob/master/scripts/support_data.toml` },
    ],
  }));
}

function languageEntry(row: CompatData["language"][number], github: string): CompatEntry {
  const pass = row.outcomes["pass"] ?? 0;
  const fence = row.outcomes["fence"] ?? 0;
  const blockers = Object.entries(row.fence_codes)
    .slice(0, 3)
    .map(([code, count]) => `${code} x${count}`);
  return {
    id: `language.${row.id}`,
    name: "Core language syntax",
    kind: "language",
    verdict: languageVerdict(row),
    share: { type: "probes", probes: row.probes, pass, fence },
    detail: {
      counts: `${pass} of ${row.probes} probes pass, ${fence} fenced`,
      blockers,
      coverage: null,
    },
    sources: [{ label: "score", href: `${github}/blob/master/nightly/visible-score.json` }],
  };
}

// Every row the page lists: pinned libraries, stdlib modules, builtins and
// the core language syntax group. Sorted by name for the table; the heat
// grids regroup by kind.
export function buildEntries(data: CompatData, github: string = DEFAULT_GITHUB): CompatEntry[] {
  const lang = data.language.find((row) => row.id === "lang");
  const entries: CompatEntry[] = [
    ...data.packages.map((pkg) => libraryEntry(pkg, github)),
    ...data.stdlib.flatMap((row) => supportEntry(row, "stdlib", github)),
    ...data.builtins.flatMap((row) => supportEntry(row, "builtin", github)),
    ...(lang ? [languageEntry(lang, github)] : []),
  ];
  return entries.sort((a, b) => a.name.localeCompare(b.name));
}

export function getCompatHeadline(entries: CompatEntry[]): CompatHeadline {
  const total = entries.length;
  const blocked = entries.filter((e) => e.verdict === "blocked").length;
  const some = total - blocked;
  return {
    percent: total === 0 ? 0 : Math.round((some / total) * 100),
    some,
    total,
    blocked,
  };
}

export function getHeatRows(entries: CompatEntry[]): CompatHeatRow[] {
  return KIND_ORDER.map((kind) => {
    const group = entries.filter((e) => e.kind === kind);
    const sorted = [...group].sort(
      (a, b) => VERDICT_ORDER.indexOf(a.verdict) - VERDICT_ORDER.indexOf(b.verdict),
    );
    return {
      kind,
      label: KIND_LABEL[kind],
      ok: group.filter((e) => e.verdict !== "blocked").length,
      total: group.length,
      squares: sorted.map((e) => ({ id: e.id, name: e.name, verdict: e.verdict })),
    };
  });
}
