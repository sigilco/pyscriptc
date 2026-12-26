# pyscriptc-onnxruntime

ONNX Runtime inference, compilable and CPython-debuggable — issue #2102 layer 1 (linux/windows MVP).

The shape every pyscriptc ecosystem package follows: `import onnxio` runs on CPython (ctypes twin against the shared shim) and lowers when compiling with `--ffi packaging/adapters/pyscriptc-onnxruntime/ffi.toml`.

```python
import onnxio

sess = onnxio.InferenceSession(model_bytes)
out = sess.run([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])
print(out[0].f32_values)  # [3.0, -6.0, 14.0]

# Streaming consumers skip the per-element compatibility lists:
raw_out = sess.run_raw([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])
payload = raw_out[0].raw  # float32 bytes, little-endian, in model output order
```

Every output tensor carries `raw`, the payload bytes copied out of the engine frame and owned by the Tensor. `run` also fills the compatibility lists (`f32_values` or `i64_values`); `run_raw` leaves those lists empty so a large tensor crosses as one byte payload instead of one Python object per element.

## Mechanics

ONNX Runtime ships as a shared library whose C API is a vtable behind the one exported `OrtGetApiBase`. The shim (`ps_ffi_ort.c`) resolves the library with dlopen at runtime — search order `ONNXRUNTIME_LIB`, beside the executable, system paths — so the compiled program stays a static binary. The crossings are coarse byte frames (the polars/capstone pattern): tensor shapes and dtypes in a packed desc, tensor bytes concatenated, outputs back in one packed frame. f32 and i64 tensors only, which covers the majority of real models.

## Vendoring

linux+windows consume the official prebuilts (`python3 fetch_vendor.py`, pinned in `vendor/VENDOR.toml`; only the pin is committed). macOS builds ORT from source with `CMAKE_OSX_DEPLOYMENT_TARGET=11.0` — the prebuilts stamp the CI runner's floor rather than an API need (probe-verified: 1.22 said 13.3, 1.32 says 14.0) — keeping pyscriptc's 11 everywhere.

## Validation

`python3 tests/test_two_worlds.py` — compile PASS, compiled run PASS, inference byte-identical both worlds. The receipts: tiny.onnx (y = 2x, the crossing), the two-layer Gemm/Relu classifier (multi-node), the mixed input_ids/scale model (i64 + multi-input), mnist-8 (a real published conv network) and the wide dtype model (f64/i32 multi-output).

Setup for a fresh checkout: `python3 fetch_vendor.py` (the runtime library and headers), `sh build_shared.sh` (the ctypes twin's shared shim), then `ONNXIO_SHARED=$PWD/libort-shim.so python3 tests/test_two_worlds.py`. The compiled world needs no shim build — the ffi manifest links it statically.
