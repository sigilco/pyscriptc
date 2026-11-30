"""The GPU tier: the compiled typed core runs next to real GPU frameworks.

The typed core is compiled once with `--emit binding` into a C-ABI
shared library plus this generated ctypes loader; the ML service that
needs the GPU imports the loader and calls the compiled functions in
process, so the heavy numeric work stays in real torch / JAX / CUDA
and never has to be replicated inside pyscriptc (the issue #496 rule).

Build and run from the repo root:

  mkdir -p /tmp/ib
  uv run pyscriptc compile examples/multitarget/kernels.py \
      --emit binding -o /tmp/ib/kern
  uv run python examples/multitarget/gpu_host.py /tmp/ib

Expected output (matched against CPython):

  temp: score=-188.125 clamped=21.5 level=0
  temp: score=-3360.0 clamped=70.0 level=2
  humidity: score=-1982.5 clamped=65.0 level=1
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
    kernels = load(sys.argv[1] if len(sys.argv) > 1 else "/tmp/ib", "kern")
    readings: list[dict[str, object]] = [
        {"sensor": "temp", "value": 21.5},
        {"sensor": "temp", "value": 84.0},
        {"sensor": "humidity", "value": 65.0},
    ]
    # Numeric kernels export cleanly through the ctypes loader
    # (first-cut binding: int/float/bool parameters and returns).
    for r in readings:
        v = float(r["value"])  # type: ignore[arg-type]
        level = kernels.alert_level(v, 80.0)
        print(f"{r['sensor']}: score={kernels.score(v, 2.0)} clamped={kernels.clamp(v, 0.0, 70.0)} level={level}")
    # The container-shaped orchestration (list in, dict out) stays in the
    # host: this is the GPU service's own code, next to real torch/JAX.
    windows = [readings[i : i + 2] for i in range(0, len(readings), 2)]
    print(f"gpu tier: {len(windows)} windows over {len(readings)} readings")
    # The GPU-heavy work of a real service would go here, against real
    # torch / JAX with CUDA; the compiled core feeds it plain numbers.


if __name__ == "__main__":
    main()
