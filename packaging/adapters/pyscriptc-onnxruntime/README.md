# pyscriptc-onnxruntime

ONNX Runtime inference, compilable and CPython-debuggable — issue #2102 layer 1 (linux/windows MVP).

The shape every pyscriptc ecosystem package follows: `import onnxio` runs on CPython (ctypes twin against the shared shim) and lowers when compiling with `--ffi packaging/adapters/pyscriptc-onnxruntime/ffi.toml`.

```python
import onnxio

sess = onnxio.InferenceSession(model_bytes)
out = sess.run([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])
print(out[0].f32_values)  # [3.0, -6.0, 14.0]
```

## Mechanics

ONNX Runtime ships as a shared library whose C API is a vtable behind the one exported `OrtGetApiBase`. The shim (`ps_ffi_ort.c`) resolves the library with dlopen at runtime — search order `ONNXRUNTIME_LIB`, beside the executable, system paths — so the compiled program stays a static binary. The crossings are coarse byte frames (the polars/capstone pattern): tensor shapes and dtypes in a packed desc, tensor bytes concatenated, outputs back in one packed frame. f32 and i64 tensors only, which covers the majority of real models.

## Vendoring

linux+windows consume the official prebuilts (`python3 fetch_vendor.py`, pinned in `vendor/VENDOR.toml`; only the pin is committed). macOS builds ORT from source with `CMAKE_OSX_DEPLOYMENT_TARGET=11.0` — the prebuilts stamp the CI runner's floor rather than an API need (probe-verified: 1.22 said 13.3, 1.32 says 14.0) — keeping pyscriptc's 11 everywhere.

## Validation

`python3 tests/test_two_worlds.py` — compile PASS, compiled run PASS, inference byte-identical both worlds on tiny.onnx (y = 2x), error paths (shape mismatch) surfacing as ValueError in both worlds.
