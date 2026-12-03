"""The MCU/gateway tier: the compiled WASI module run by the real runtime.

The device host does not shell out to a runtime binary: it embeds the
runtime as a library (the wasmtime Python binding here, the WAMR C API
on a gateway), loads the compiled WASI module and starts it. That is
the shape an embedded deployment has: the artifact is the module, the
device's runtime is the engine, and the compiler never appears on the
device at all.

The same source that compiles to a native binary for the CPU tier
compiles to this module, so the two tiers share the typed core.

Build and run from the repo root:

  uv run pyscriptc compile examples/multitarget/ingest_logic.py \
      --emit bin --target wasm32-wasi-musl -o /tmp/ingest_wasm.wasm
  uv run --with wasmtime python examples/multitarget/wasi_host/host.py \
      /tmp/ingest_wasm.wasm

Expected output (the same lines CPython prints from the same source):

  temp:critical
  humidity:warn
  3 56.833333333333336 1
"""

from __future__ import annotations

import sys

from wasmtime import Engine, Linker, Module, Store, WasiConfig


def main() -> None:
    engine = Engine()
    store = Store(engine)
    linker = Linker(engine)
    linker.define_wasi()
    config = WasiConfig()
    config.inherit_stdout()
    config.inherit_stderr()
    store.set_wasi(config)
    module = Module.from_file(engine, sys.argv[1])
    instance = linker.instantiate(store, module)
    instance.exports(store)["_start"](store)


if __name__ == "__main__":
    main()
