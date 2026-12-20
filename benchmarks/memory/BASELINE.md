# RSS baseline, pre-rearchitecture (#2337)

Measured on master with `uv run python benchmarks/memory/rss_baseline.py`.
These are the "before" numbers every stage gate's evidence compares against:
a compiled program that churns allocations leaks every object, so resident
memory grows linearly with runtime where CPython's plateaus.

| probe | native first | native peak | native growth | oracle peak | native/oracle |
|-------|-------------|-------------|---------------|-------------|---------------|
| str_churn (300k iters) | 392K | 47,676K | **121x** | 11,176K | 4.3x |
| list_churn (2M iters) | 212K | 281,200K | **1326x** | 11,192K | 25.1x |

The ratio columns understate the case twice over: they include CPython's
interpreter baseline in both denominators, and the divergence is linear in
runtime — a longer-running program widens it without bound. The native
growth factor is the honest signal: memory proportional to total
allocations ever performed, not live data.

Machine: this session's VM, x86_64-linux, 2026-12-20. Numbers move with
hardware; the orders of magnitude do not.
