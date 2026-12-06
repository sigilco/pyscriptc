// Types and registry for the /compare section. Facts live in
// src/data/compare/<slug>.json: every claim carries source indexes into the
// file's sources array, and the file's checked date is the review stamp.

export interface CompareSource {
  label: string;
  url: string;
}

export interface CompareGlanceRow {
  aspect: string;
  pyscriptc: string;
  tool: string;
  // Indexes into sources[] backing this row's claims.
  src: number[];
}

export interface CompareFaq {
  q: string;
  a: string;
  src: number[];
}

export interface CompareTool {
  slug: string;
  name: string;
  kind: string;
  cardLine: string;
  title: string;
  description: string;
  shortAnswer: string;
  picksPyscriptc: string[];
  picksTool: string[];
  glance: CompareGlanceRow[];
  howWeChecked: string;
  sources: CompareSource[];
  checked: string;
  factsPendingReview: boolean;
  faq: CompareFaq[];
}

import codon from "../data/compare/codon.json";
import cython from "../data/compare/cython.json";
import mypyc from "../data/compare/mypyc.json";
import numba from "../data/compare/numba.json";
import nuitka from "../data/compare/nuitka.json";
import pyinstaller from "../data/compare/pyinstaller.json";
import pypy from "../data/compare/pypy.json";

export const COMPARE_TOOLS: CompareTool[] = [
  nuitka as CompareTool,
  pyinstaller as CompareTool,
  cython as CompareTool,
  mypyc as CompareTool,
  codon as CompareTool,
  numba as CompareTool,
  pypy as CompareTool,
];

export function compareTool(slug: string): CompareTool | undefined {
  return COMPARE_TOOLS.find((t) => t.slug === slug);
}
