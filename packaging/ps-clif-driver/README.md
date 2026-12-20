# ps-clif-driver: the CLIF text → object shim of the dev-tier backend

The cranelift lane of the dev-tier backend (issue #2298, the stage-0
iteration-speed lane of the 0.13.0 rearchitecture). Cranelift ships as Rust
libraries, not binaries: this shim is the ~100-line driver that reads CLIF
text and writes a `.o` for the system linker, the piece the compiler shells
out to in the dev tier. The compiler's CLIF emitter produces the text; this
binary compiles it.

```
ps-clif-driver <input.clif> -o <output.o> [--triple <target-triple>]
```

The triple defaults to the host. `%`-sigil function names in the CLIF text
map to their plain symbol names in the object.

## Validating

`test/smoke.sh` builds the shim with cargo, compiles `test/probe.clif` to
an object, links it against `test/main.c` and checks the output:

```
cargo build --release && test/smoke.sh
```

## Distribution

The release lane will ship per-platform binaries as a wheel alongside the
ziglang wheel the compile already depends on — same artifact type, same
install path. That lane is the follow-up; this slice is the validated shim
itself.
