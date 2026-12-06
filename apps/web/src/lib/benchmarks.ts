// Headline numbers for the landing page, derived at build time from
// benchmarks/baseline/reference.json (the pinned CPython 3.14.9 baseline
// recorded on Linux x86_64). Geometric means over the kernel workload
// group, the same scope the design reference uses. The page cannot claim
// more than the data says.

import reference from "../../../../benchmarks/baseline/reference.json";

function geomean(values: number[]): number {
  if (values.length === 0) return 0;
  const product = values.reduce((acc, value) => acc * value, 1);
  return product ** (1 / values.length);
}

const kernel = reference.workloads.filter((workload) => workload.group === "kernel");

const timeRatioGeo = geomean(kernel.map((workload) => workload.time_ratio));
const rssRatioGeo = geomean(kernel.map((workload) => workload.rss_ratio));

export const landingBench = {
  cpython: reference.cpython,
  recordedAt: reference.recorded_at,
  machine: reference.machine,
  /** Wall-time speedup of the native build over Python on compute loops. */
  speedupX: timeRatioGeo === 0 ? 0 : 1 / timeRatioGeo,
  /** Peak-memory reduction of the native build over Python. */
  leanX: rssRatioGeo === 0 ? 0 : 1 / rssRatioGeo,
  /** Typical standalone binary size, whole KB. */
  binaryKB: Math.floor((reference.workloads[0]?.binary_bytes ?? 0) / 1000),
  /** Kernel-group geometric means for the measured bars. */
  nativePeakMB: geomean(kernel.map((workload) => workload.native_rss_kb)) / 1024,
  pythonPeakMB: geomean(kernel.map((workload) => workload.cpython_rss_kb)) / 1024,
  nativeWallMs: geomean(kernel.map((workload) => workload.native_median_ms)),
  pythonWallMs: geomean(kernel.map((workload) => workload.cpython_median_ms)),
};
