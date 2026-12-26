import { Fragment, useMemo, useState } from "react";
import { COMPAT_ICONS } from "../../lib/compat-icons";
import {
  getHeatRows,
  KIND_CELL_LABEL,
  KIND_FILTER_LABEL,
  KIND_LABEL,
  VERDICT_LABEL,
  VERDICT_ORDER,
  type CompatEntry,
  type CompatKind,
  type CompatVerdict,
} from "../../lib/compat-explorer";

interface Props {
  entries: CompatEntry[];
  repo: string;
  commit: string;
  generated: string;
  docs: string;
}

type StatusFilter = "all" | CompatVerdict;
type KindFilter = "all" | CompatKind;

function Icon({ name, size = 14 }: { name: string; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      style={{ flex: "none" }}
    >
      <g dangerouslySetInnerHTML={{ __html: COMPAT_ICONS[name] ?? "" }} />
    </svg>
  );
}

function Verdict({ verdict }: { verdict: CompatVerdict }) {
  return (
    <span className={`verdict verdict-${verdict}`}>
      <Icon name={verdict} size={14} />
      {VERDICT_LABEL[verdict]}
    </span>
  );
}

function ShareBar({ entry }: { entry: CompatEntry }) {
  const { share } = entry;
  if (share.type === "plane") {
    const { plane } = share;
    if (plane.definitions === 0) {
      return <span className="share-muted">no code to compile</span>;
    }
    const seg = (value: number, cls: string, title: string) =>
      value > 0 ? (
        <span
          key={cls}
          className={`share-seg ${cls}`}
          style={{ width: `${(value / plane.definitions) * 100}%` }}
          title={title}
        />
      ) : null;
    return (
      <span className="share-bar" title={`${plane.native} native, ${plane.island} island, ${plane.blocked} blocked`}>
        {seg(plane.native, "seg-native", "native")}
        {seg(plane.island, "seg-island", "island")}
        {seg(plane.blocked, "seg-blocked", "blocked")}
      </span>
    );
  }
  if (share.type === "probes") {
    const { probes, pass, fence } = share;
    if (probes === 0) return <span className="share-muted">no probes</span>;
    return (
      <span className="share-bar" title={`${pass} pass, ${fence} fenced of ${probes} probes`}>
        {pass > 0 && (
          <span className="share-seg seg-native" style={{ width: `${(pass / probes) * 100}%` }} />
        )}
        {fence > 0 && (
          <span className="share-seg seg-blocked" style={{ width: `${(fence / probes) * 100}%` }} />
        )}
      </span>
    );
  }
  return (
    <span className="share-gaps">
      {share.gaps === 0 ? "no known gaps" : `${share.gaps} known gap${share.gaps === 1 ? "" : "s"}`}
    </span>
  );
}

function Detail({ entry, repo, commit }: { entry: CompatEntry; repo: string; commit: string }) {
  const { detail } = entry;
  const report = `${repo}/issues/new?template=compat-gap.md`;
  return (
    <div className="entry-detail">
      <p className="entry-counts">{detail.counts}</p>
      {detail.blockers.length > 0 && (
        <p className="entry-blockers">
          Top blockers: {detail.blockers.join(", ")}
          {detail.blockers.length >= 5 ? "…" : ""}
        </p>
      )}
      {detail.note && <p className="entry-note">{detail.note}</p>}
      <div className="entry-links">
        {detail.coverage && (
          <code className="entry-cmd">pyscriptc coverage {detail.coverage}</code>
        )}
        <a href={`${repo}/commit/${commit}`}>Commit {commit.slice(0, 7)}</a>
        <a href={`${repo}/actions/workflows/nightly.yml`}>CI run</a>
        <a href={report}>Report a wrong result</a>
      </div>
    </div>
  );
}

export default function CompatExplorer({ entries, repo, commit, generated, docs }: Props) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [kind, setKind] = useState<KindFilter>("all");
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const [selected, setSelected] = useState<string | null>(null);

  const heat = useMemo(() => getHeatRows(entries), [entries]);

  const verdictCounts = useMemo(() => {
    const counts: Record<CompatVerdict, number> = { native: 0, partly: 0, blocked: 0 };
    for (const entry of entries) counts[entry.verdict] += 1;
    return counts;
  }, [entries]);

  const kindCounts = useMemo(() => {
    const counts: Partial<Record<CompatKind, number>> = {};
    for (const entry of entries) counts[entry.kind] = (counts[entry.kind] ?? 0) + 1;
    return counts;
  }, [entries]);

  const filtered = useMemo(() => {
    if (selected !== null) {
      return entries.filter((entry) => entry.id === selected);
    }
    const q = query.trim().toLowerCase();
    return entries.filter((entry) => {
      if (status !== "all" && entry.verdict !== status) return false;
      if (kind !== "all" && entry.kind !== kind) return false;
      if (q && !entry.name.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [entries, query, status, kind, selected]);

  const active = query !== "" || status !== "all" || kind !== "all" || selected !== null;

  const toggle = (id: string) => {
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  // A heat square selects its entry: the table narrows to the one row,
  // expanded. Clicking the square again (or Reset) releases the selection.
  const select = (id: string) => {
    setSelected((prev) => {
      const next = prev === id ? null : id;
      setOpen(next === null ? new Set() : new Set([next]));
      return next;
    });
  };

  const toggleKind = (next: CompatKind) => {
    setSelected(null);
    setKind((prev) => (prev === next ? "all" : next));
  };

  const reset = () => {
    setQuery("");
    setStatus("all");
    setKind("all");
    setSelected(null);
  };

  const commitShort = commit.slice(0, 7);

  return (
    <div className="compat-explorer">
      <section className="heat" aria-label="Support by category">
        {heat.map((row) => (
          <div className="heat-row" key={row.kind}>
            <button
              type="button"
              className={`heat-label heat-label-btn ${kind === row.kind ? "heat-label-active" : ""}`}
              onClick={() => toggleKind(row.kind)}
              title={`Filter the table to ${KIND_LABEL[row.kind]}`}
            >
              <Icon name={row.kind} size={15} />
              {row.label}
            </button>
            <span className="heat-squares">
              {row.squares.map((square) => (
                <button
                  key={square.id}
                  type="button"
                  className={`heat-square v-${square.verdict} ${selected === square.id ? "heat-square-selected" : ""}`}
                  title={square.name}
                  aria-label={`${square.name}: ${VERDICT_LABEL[square.verdict]}`}
                  onClick={() => select(square.id)}
                />
              ))}
            </span>
            <span className="heat-count">
              {row.ok}/{row.total}
            </span>
          </div>
        ))}
      </section>

      <div className="legend">
        {VERDICT_ORDER.map((verdict) => (
          <span className={`legend-item v-${verdict}`} key={verdict}>
            <Icon name={verdict} size={14} />
            {VERDICT_LABEL[verdict]}
          </span>
        ))}
        <span className="legend-meta">
          Data {generated} ·{" "}
          <a href={`${repo}/commit/${commit}`}>commit {commitShort}</a> ·{" "}
          <a href={`${docs}project/method-and-data/`}>Method and data</a>
        </span>
      </div>

      <div className="explorer-controls">
        <label className="field field-search">
          <Icon name="search" size={14} />
          <input
            type="search"
            value={query}
            onChange={(e) => {
              setSelected(null);
              setQuery(e.target.value);
            }}
            placeholder="Search a library, module or error code"
            aria-label="Search a library, module or error code"
          />
        </label>
        <label className="field">
          <span className="sr-only">Status</span>
          <select
            value={status}
            onChange={(e) => {
              setSelected(null);
              setStatus(e.target.value as StatusFilter);
            }}
            aria-label="Status"
          >
            <option value="all">Status: all ({entries.length})</option>
            <option value="native">Native ({verdictCounts.native})</option>
            <option value="partly">Partly ({verdictCounts.partly})</option>
            <option value="blocked">Mostly blocked ({verdictCounts.blocked})</option>
          </select>
        </label>
        <label className="field">
          <span className="sr-only">Kind</span>
          <select
            value={kind}
            onChange={(e) => {
              setSelected(null);
              setKind(e.target.value as KindFilter);
            }}
            aria-label="Kind"
          >
            <option value="all">Kind: all ({entries.length})</option>
            <option value="library">Kind: {KIND_FILTER_LABEL.library} ({kindCounts.library ?? 0})</option>
            <option value="stdlib">Kind: {KIND_FILTER_LABEL.stdlib} ({kindCounts.stdlib ?? 0})</option>
            <option value="builtin">Kind: {KIND_FILTER_LABEL.builtin} ({kindCounts.builtin ?? 0})</option>
            <option value="language">Kind: {KIND_FILTER_LABEL.language} ({kindCounts.language ?? 0})</option>
          </select>
        </label>
        <button type="button" className="field field-reset" onClick={reset} disabled={!active}>
          Reset
        </button>
      </div>

      <div className="table-scroll">
        <table className="explorer-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Status</th>
              <th scope="col">Kind</th>
              <th scope="col">Native share</th>
              <th scope="col">Sources</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((entry) => {
              const expanded = open.has(entry.id);
              return (
                <Fragment key={entry.id}>
                  <tr className={expanded ? "row-open" : undefined}>
                    <td className="cell-name">
                      <button
                        type="button"
                        className="row-toggle"
                        aria-expanded={expanded}
                        aria-controls={`detail-${entry.id}`}
                        onClick={() => toggle(entry.id)}
                      >
                        <span className={`chev ${expanded ? "chev-open" : ""}`} aria-hidden="true">
                          <Icon name="chevron" size={12} />
                        </span>
                        <span className="row-name">{entry.name}</span>
                      </button>
                    </td>
                    <td>
                      <Verdict verdict={entry.verdict} />
                    </td>
                    <td>
                      <span className="cell-kind">
                        <Icon name={entry.kind} size={13} />
                        {KIND_CELL_LABEL[entry.kind]}
                      </span>
                    </td>
                    <td>
                      <ShareBar entry={entry} />
                    </td>
                    <td className="cell-sources">
                      {entry.sources.map((source) => (
                        <a key={source.label} href={source.href}>
                          {source.label}
                        </a>
                      ))}
                    </td>
                  </tr>
                  {expanded && (
                    <tr className="row-detail" id={`detail-${entry.id}`}>
                      <td colSpan={5}>
                        <Detail entry={entry} repo={repo} commit={commit} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={5} className="cell-empty">
                  No entries match. <button type="button" className="linklike" onClick={reset}>Reset</button>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="explorer-foot">
        <span>
          Don&apos;t see yours?{" "}
          <a href={`${repo}/issues/new?template=compat-gap.md`}>Report a missing module or library</a>
        </span>
        <span className="foot-count">
          {filtered.length} of {entries.length} rows
        </span>
      </div>
    </div>
  );
}
