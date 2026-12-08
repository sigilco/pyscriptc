"""The GPU tier: the compiled core runs beside the real ecosystem library.

The typed core is compiled once with `--emit binding` into a C-ABI
shared library plus this generated ctypes loader. The host process
loads it and calls the compiled kernels in process, next to real
numpy (and, in a real service, real torch/JAX/CUDA). The heavy
numeric work stays in the ecosystem library; the compiler never
replicates it (the issue #496 rule).

What this example proves is not that pyscriptc has a GPU backend. It
proves that the seam works against the *real* library: the compiled
kernel's numbers and numpy's numbers are compared here, and the
ecosystem library is the one doing the array work.

Build and run from the repo root:

  mkdir -p /tmp/ib
  uv run pyscriptc compile examples/multitarget/kernels.py \
      --emit binding -o /tmp/ib/kern
  uv run --with numpy python examples/multitarget/gpu_host.py /tmp/ib

Expected output:

  temp: score=-188.125 clamped=21.5 level=0
  temp: score=-3360.0 clamped=70.0 level=2
  humidity: score=-1982.5 clamped=65.0 level=1
  numpy agrees on every value: True
  gpu tier: 2 windows over 3 readings
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def load(lib_dir: str, name: str):
    """Import a generated loader; it finds the library beside itself."""
    loader_path = Path(lib_dir) / f"{name}_binding.py"
    spec = importlib.util.spec_from_file_location(f"{name}_binding", loader_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> None:
    lib_dir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/ib"
    kernels = load(lib_dir, "kern")
    readings: list[dict[str, object]] = [
        {"sensor": "temp", "value": 21.5},
        {"sensor": "temp", "value": 84.0},
        {"sensor": "humidity", "value": 65.0},
    ]
    # Numeric kernels export cleanly through the ctypes loader
    # (first-cut binding: int/float/bool parameters and returns).
    compiled: list[tuple[float, float, int]] = []
    for r in readings:
        v = float(r["value"])  # type: ignore[arg-type]
        score = kernels.score(v, 2.0)
        clamped = kernels.clamp(v, 0.0, 70.0)
        level = kernels.alert_level(v, 80.0)
        compiled.append((score, clamped, level))
        print(f"{r['sensor']}: score={score} clamped={clamped} level={level}")
    # The ecosystem library does the same work in the same process, and
    # the two must agree: the compiled core and the real library are
    # two producers of the same numbers, not two implementations.
    import numpy

    values = numpy.array([float(r["value"]) for r in readings], dtype=numpy.float64)
    scores = values * 2.0 - 0.5 * (values * values)
    clamped = numpy.clip(values, 0.0, 70.0)
    levels = numpy.where(values >= 80.0, 2, numpy.where(values >= 60.0, 1, 0))
    agrees = all(
        abs(c[0] - float(s)) < 1e-12 and abs(c[1] - float(cl)) < 1e-12 and c[2] == int(lv)
        for c, s, cl, lv in zip(compiled, scores, clamped, levels, strict=True)
    )
    print("numpy agrees on every value:", agrees)
    # The container-shaped orchestration (list in, dict out) stays in the
    # host: this is the GPU service's own code, next to real torch/JAX.
    windows = [readings[i : i + 2] for i in range(0, len(readings), 2)]
    print(f"gpu tier: {len(windows)} windows over {len(readings)} readings")


if __name__ == "__main__":
    main()
