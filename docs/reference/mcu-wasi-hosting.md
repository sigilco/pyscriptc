# Hosting the WASI artifacts on devices

`--target wasm32-wasi-musl` emits a WASI preview1 command module and `--target wasm32-wasi-p2` wraps the same module into a WASI 0.2 component.
Both are verified end to end in `examples/multitarget/` against the real wasmtime, and the CI multitarget lane reruns those legs on every compiler change, so the contract this page describes is executable, not aspirational.
This page is the deployment half: which runtime fits which device class, what the host must provide, and what the artifact can and cannot do.

The rule behind the design (issue #496): the compiler never replicates a platform and never invents one.
The device-side runtime is the ecosystem's runtime, wasmtime or WAMR, and the artifact is the only thing pyscriptc ships to the device.

## Picking a runtime by device class

| Device class | Runtime | Notes |
| --- | --- | --- |
| Embedded Linux gateway (ARM64 or x86, a libc, systemd or not) | wasmtime, either the binary or the embedded library | The shape `examples/multitarget/wasi_host/host.py` demonstrates: the runtime as a library in the device process, the compiled module as the artifact, the compiler never on the device |
| Larger Cortex-M class (an RTOS or bare metal with enough RAM for a wasm linear memory plus the interpreter, order of hundreds of KB) | WAMR (wasm-micro-runtime) in interpreter or fast-interpreter mode | WAMR implements the preview1 host surface the musl target needs, including preopens; its C API is the embedding shape |
| Tiny MCUs (tens of KB of RAM, no libc) | neither | The honest line: the artifact is a musl-linked WASI command, so the runtime needs a libc-grade host surface below it. Devices this small stay MicroPython, CircuitPython or C; pyscriptc does not target them and the compiler does not pretend to |

## The artifact contract

### What the module is

A `wasm32-wasi-musl` build is a preview1 **command** module: it exports `_start` (emitted as `@__main_argc_argv`, since wasm-ld resolves a C-style `main` only through that name) and imports the preview1 host functions.
A `wasm32-wasi-p2` build is the same core module wrapped by `wasm-tools component new --adapt` into a WASI 0.2 component that imports `wasi:cli/run@0.2.x` instead of the raw preview1 functions.
The wrap uses the preview1 adapter **pinned** in `src/pyscriptc/wasm_adapter.py`: the exact wasmtime release (v50.0.0), the URL, and the sha256 of the bytes, and a fetched adapter whose digest does not match the pin is refused, never used.
The adapter is a pure wasm module, so one copy serves every host architecture.

### What the host must provide

For the p2 component, a host that implements the `wasi:cli` world at 0.2.x: stdout and stderr (or explicit discarding), stdin or its absence, the monotonic and wall clocks, the random source, the exit code path, and the filesystem preopens the program needs.
wasmtime 50.x provides all of it; WAMR's 0.2 support is newer, so on WAMR prefer the preview1 module, which every WASI runtime has implemented for years.
For the preview1 module, the host provides the same surface through the preview1 ABI: `fd_write` and friends, `path_open` inside preopens, `clock_time_get`, `random_get`, `proc_exit`.

### The filesystem is preopen-only (divergence 31)

There is no ambient filesystem in WASI.
The runtime invocation must pass preopens for anything the program should see: `wasmtime --dir . module.wasm` on the CLI, `-S dir::/path` spellings for a guest path that differs from the host path, or the equivalent `preopen_dir` call on the embedded API.
`os.getcwd` answers inside whatever is preopened, and the tempfile helpers (`tempfile.NamedTemporaryFile`, `tempfile.mkstemp`) create their files in the preopen that holds the temp directory, through an `open(O_CREAT|O_EXCL)` port because wasi-libc declares no `mkstemp`.

The rest of divergence 31 is the preview1 surface being smaller than POSIX, and every constraint applies unchanged to the p2 wrap (divergence 32):

- no subprocess: `fork`/`exec` has no WASI story, so `subprocess` calls are refused at link time with a diagnostic naming the target;
- no `dlopen`, so the native-to-embedded call path (for example `zlib.crc32` through the system library) is refused the same way;
- no symbolic links: `os.symlink` and `os.readlink` are refused at link time;
- no pipe or descriptor copy: `os.pipe`, `os.dup` and `os.dup2` are refused at link time;
- no threads: the primitives that compile everywhere (`Lock`, `RLock`, `get_ident`, `active_count`, `current_thread().name`) work on the one thread a WASI program has, and `threading.Thread` is refused on every target;
- no fallback mode, which is refused for every cross target.

Everything else is unchanged from the native build of the same source, and the smoke lane proves stdout byte-identical between the two.

### The embedded shape

The device process owns the runtime; the artifact is data to it.
The reference host (`examples/multitarget/wasi_host/host.py`) is thirty lines against the wasmtime Python binding: create the engine, define WASI on the linker, configure stdio inheritance or capture, instantiate, call `_start`.
The same shape in C against the wasmtime or WAMR embedding API is what a real gateway or microcontroller service runs: one engine per process, one store per invocation, preopens configured per the deployment's data directories, stdout inherited or piped into the device's logging.

## Verifying a deployment

The fastest honest check is the byte comparison the CI lane runs: compile `examples/multitarget/ingest_logic.py` native and to `wasm32-wasi-musl`, run both, diff the output.
A device host that prints the same three lines implements enough of the contract for the typed-core class of programs; the link-time refusals above tell the user at compile time when a program steps outside it, never at run time on the device.
