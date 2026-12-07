// Refresh src/data/siteStats.json at build time: the GitHub star count for
// the nav pill and the PyPI monthly download count for the landing social
// proof. Both are fetched once here and shipped as static data, so the
// browser never calls a third party at runtime.
//
// The committed file is the fallback: any network or API failure keeps the
// last committed values and the build still succeeds. Run as part of
// `pnpm build` (prebuild) and `pnpm dev` (predev).
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const outFile = resolve(here, "..", "src", "data", "siteStats.json");

const TIMEOUT_MS = 8000;

interface SiteStats {
  githubStars: number;
  pypiMonthlyDownloads: number;
  fetchedAt: string;
}

async function getJson(url: string, headers: Record<string, string> = {}): Promise<unknown> {
  const response = await fetch(url, {
    headers: { "user-agent": "pyscriptc-site-build", ...headers },
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`${url} -> HTTP ${response.status}`);
  return response.json();
}

function asCount(value: unknown): number {
  const n = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(n) || n < 0) throw new Error(`not a count: ${String(value)}`);
  return Math.floor(n);
}

async function main(): Promise<void> {
  const [github, pypi] = await Promise.all([
    getJson("https://api.github.com/repos/sigilco/pyscriptc", {
      accept: "application/vnd.github+json",
    }) as Promise<{ stargazers_count?: unknown }>,
    getJson("https://pypistats.org/api/packages/pyscriptc/recent") as Promise<{
      data?: { last_month?: unknown };
    }>,
  ]);

  const stats: SiteStats = {
    githubStars: asCount(github.stargazers_count),
    pypiMonthlyDownloads: asCount(pypi.data?.last_month),
    fetchedAt: new Date().toISOString().slice(0, 10),
  };

  // Only rewrite when a number moved: fetchedAt is provenance, not payload,
  // so a same-numbers build must not dirty the committed file.
  let prev: Partial<SiteStats> = {};
  try {
    prev = JSON.parse(readFileSync(outFile, "utf8")) as Partial<SiteStats>;
  } catch {
    /* missing or unreadable: write fresh */
  }
  if (prev.githubStars === stats.githubStars && prev.pypiMonthlyDownloads === stats.pypiMonthlyDownloads) {
    console.log("fetch-stats: siteStats.json already current");
    return;
  }
  writeFileSync(outFile, `${JSON.stringify(stats, null, 2)}\n`, "utf8");
  console.log(
    `fetch-stats: githubStars=${stats.githubStars} pypiMonthlyDownloads=${stats.pypiMonthlyDownloads} (${stats.fetchedAt})`,
  );
}

main().catch((error: unknown) => {
  const message = error instanceof Error ? error.message : String(error);
  console.warn(`fetch-stats: keeping the committed values (${message})`);
});
