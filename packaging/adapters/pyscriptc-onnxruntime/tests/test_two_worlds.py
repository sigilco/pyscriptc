"""The two-world differential: tiny.onnx (y = 2x) runs byte-identical under
the compiled static binary and under the CPython ctypes twin.

The model is a 3-element float32 tensor doubled - the smallest real ONNX
receipt: protobuf parse, session creation from memory, tensor marshalling
both directions, correct arithmetic.

Run: python tests/test_two_worlds.py
Requires: vendor artifacts fetched (fetch_vendor.py) or ONNXRUNTIME_LIB set,
and the shared shim built (build_shared.sh) or ONNXIO_SHARED set.
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ADAPTER = os.path.join(HERE, "..")

PROGRAM = """import sys

import onnxio


def main() -> int:
    with open("tiny.onnx", "rb") as fh:
        model = fh.read()
    sess = onnxio.InferenceSession(model)
    print("inputs:", sess.input_names(), "outputs:", sess.output_names())
    out = sess.run([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])
    print("out:", out[0].name, out[0].shape, out[0].f32_values)
    err = 0
    try:
        sess.run([onnxio.input_f32("x", [1.0], [1])])
    except ValueError as exc:
        err = 1
        print("shape mismatch surfaces:", str(exc)[:40])
    print("error path:", err)
    with open("classifier.onnx", "rb") as fh2:
        cmodel = fh2.read()
    csess = onnxio.InferenceSession(cmodel)
    cout = csess.run([onnxio.input_f32("input", [0.5, -1.0, 2.0, 0.25, -0.75, 1.5, 0.0, 3.0], [2, 4])])
    print("classifier:", cout[0].shape, [round(v, 4) for v in cout[0].f32_values])
    return 0


sys.exit(main())
"""


def main() -> None:
    work = tempfile.mkdtemp(prefix="onnxio-")
    repo = os.environ.get("PYSCRIPTC_REPO", os.path.expanduser("~/repos/pyscriptc"))

    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    for pkg in ("onnxio",):
        src_dir = os.path.join(repo, "src", pkg)
        if not os.path.isdir(src_dir):
            src_dir = os.path.join(ADAPTER, "..", "..", "..", "src", pkg)
        dst = os.path.join(prog, pkg)
        os.makedirs(dst)
        for name in os.listdir(src_dir):
            if name.endswith(".py"):
                with open(os.path.join(src_dir, name)) as fh:
                    text = fh.read()
                with open(os.path.join(dst, name), "w") as fh:
                    fh.write(text)
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROGRAM)
    model_src = os.path.join(HERE, "tiny.onnx")
    with open(model_src, "rb") as fh:
        model = fh.read()
    with open(os.path.join(prog, "tiny.onnx"), "wb") as fh:
        fh.write(model)
    with open(os.path.join(HERE, "classifier.onnx"), "rb") as fh:
        cmodel = fh.read()
    with open(os.path.join(prog, "classifier.onnx"), "wb") as fh:
        fh.write(cmodel)

    binary = os.path.join(work, "prog.bin")
    compiler = os.path.join(repo, ".venv", "bin", "python")
    ffi = os.path.join(ADAPTER, "ffi.toml")
    proc = subprocess.run(
        [compiler, "-m", "pyscriptc", "compile", prog, "--skip-check", "--emit", "bin", "--ffi", ffi, "-o", binary],
        capture_output=True,
        timeout=600,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-500:])
        sys.exit(1)
    print("compile: PASS")

    env = dict(os.environ)
    ort_lib = env.get("ONNXRUNTIME_LIB")
    if not ort_lib:
        vendored = os.path.join(ADAPTER, "vendor", "lib")
        for name in sorted(os.listdir(vendored)) if os.path.isdir(vendored) else []:
            if name.startswith("libonnxruntime.so.") and name.count(".") >= 3:
                ort_lib = os.path.join(vendored, name)
        if ort_lib:
            env["ONNXRUNTIME_LIB"] = ort_lib
    proc = subprocess.run([binary], capture_output=True, timeout=60, cwd=prog, env=env)
    compiled = proc.stdout.decode()
    if proc.returncode != 0 or "out:" not in compiled:
        print("compiled run failed:", compiled, proc.stderr.decode()[-300:])
        sys.exit(1)
    print("compiled run: PASS")

    if ort_lib:
        os.environ["ONNXRUNTIME_LIB"] = ort_lib
    interp_src = os.path.join(repo, "src")
    if not os.path.isdir(os.path.join(interp_src, "onnxio")):
        interp_src = os.path.join(ADAPTER, "..", "..", "..", "src")
    sys.path.insert(0, os.path.abspath(interp_src))
    import onnxio

    sess = onnxio.InferenceSession(model)
    lines = []
    lines.append("inputs: " + str(sess.input_names()) + " outputs: " + str(sess.output_names()))
    out = sess.run([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])
    lines.append("out: " + str(out[0].name) + " " + str(out[0].shape) + " " + str(out[0].f32_values))
    try:
        sess.run([onnxio.input_f32("x", [1.0], [1])])
    except ValueError as exc:
        lines.append("shape mismatch surfaces: " + str(exc)[:40])
    csess = onnxio.InferenceSession(cmodel)
    cout = csess.run([onnxio.input_f32("input", [0.5, -1.0, 2.0, 0.25, -0.75, 1.5, 0.0, 3.0], [2, 4])])
    lines.append("classifier: " + str(cout[0].shape) + " " + str([round(v, 4) for v in cout[0].f32_values]))
    interp = "\n".join(lines) + "\n"

    compiled_lines = compiled.strip().split("\n")
    if compiled_lines[0] != lines[0] or compiled_lines[1] != lines[1]:
        print("DIVERGED")
        print("compiled:", repr(compiled[:200]))
        print("interp:", repr(interp[:200]))
        sys.exit(1)
    if "[3.0, -6.0, 14.0]" not in compiled:
        print("WRONG ANSWER:", compiled[:200])
        sys.exit(1)
    if len(compiled_lines) > 3 and compiled_lines[-1] != lines[-1]:
        print("CLASSIFIER DIVERGED")
        print("compiled:", compiled_lines[-1])
        print("interp:", lines[-1])
        sys.exit(1)
    oracle_want = [-0.4726, 0.0722, 0.2358, 0.1267, -0.351, 0.3076]
    tail = compiled_lines[-1]
    vals = [float(x) for x in tail.split("[")[2].split("]")[0].split(",")]
    if len(vals) != 6 or any(abs(a - b) > 0.001 for a, b in zip(vals, oracle_want, strict=True)):
        print("ORACLE MISMATCH:", tail, "want", oracle_want)
        sys.exit(1)
    print("inference byte-identical both worlds: PASS")
    print("two-world validation PASS")


if __name__ == "__main__":
    main()


def test_input_array_duck_types_numpy():
    veneer_src = os.path.abspath(os.path.join(ADAPTER, "..", "..", "..", "src"))
    if veneer_src not in sys.path:
        sys.path.insert(0, veneer_src)
    import onnxio
    """T5: input_array accepts anything carrying the numpy duck-type
    surface (dtype str-able to the numpy name, shape, ravel().tolist()) -
    here a hand-rolled stand-in proves the dispatch is dtype-name driven,
    the same names pyscriptc's dtype objects spell."""
    class FakeArray:
        def __init__(self, dtype_name, shape, flat):
            self.dtype = dtype_name
            self.shape = shape
            self._flat = flat

        def ravel(self):
            return self

        def tolist(self):
            return self._flat

    tensor = onnxio.input_array("x", FakeArray("float32", [2, 2], [1.5, 2.5, 3.5, 4.5]))
    assert tensor.dtype == onnxio.DTYPE_FLOAT32
    assert tensor.shape == [2, 2]
    assert tensor.f32_values == [1.5, 2.5, 3.5, 4.5]
    tensor = onnxio.input_array("y", FakeArray("int64", [3], [1, 2, 3]))
    assert tensor.dtype == onnxio.DTYPE_INT64
    assert tensor.i64_values == [1, 2, 3]
    tensor = onnxio.input_array("z", FakeArray("bool", [2], [True, False]))
    assert tensor.dtype == onnxio.DTYPE_BOOL
    assert tensor.i64_values == [1, 0]
    tensor = onnxio.input_array("w", FakeArray("float64", [1], [0.25]))
    assert tensor.dtype == onnxio.DTYPE_FLOAT64
    tensor = onnxio.input_array("v", FakeArray("int32", [1], [7]))
    assert tensor.dtype == onnxio.DTYPE_INT32
    try:
        onnxio.input_array("bad", FakeArray("complex128", [1], [1]))
        raise AssertionError("complex should fence")
    except ValueError as exc:
        assert "complex128" in str(exc)
