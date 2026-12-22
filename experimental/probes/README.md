# Verification probe battery

Each probe exercises one verdict shape of the evidence toolchain. Run:

    uv run --with z3-solver python experimental/pscverify.py experimental/probes/vprobe1.py ...

- vprobe1: the i64-min OverflowError crash in wrapping-looking arithmetic; clamp verified
- vprobe2: loop incompleteness honesty, negative-input counterexample, max2 verified
- vprobe3: requires() preconditions - clamp verifies only because lo <= hi is load-bearing
- vprobe4: the division lane - floor semantics, false-identity detection, the r*3 overflow
- vprobe6: requires+ensures close the verify-and-fix loop (absdone)
- vprobe7: the container slice - aliasing, construction, unguarded-index crash
- vprobe8: loops over containers - findfirst verified exhaustively, accumulation overflow found
- vprobe9: the dict slice - write-read roundtrip, conditional insert length, unguarded KeyError
