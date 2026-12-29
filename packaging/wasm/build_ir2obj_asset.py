# SPDX-License-Identifier: Apache-2.0
"""Build the pinned wasm-only LLVM ir2obj browser artifact.

The expensive prerequisite is a wasm32-wasi LLVM 22 build of `opt` with
`LLVM_TARGETS_TO_BUILD=WebAssembly`, using the wasi-sdk cross recipe used for
the browser toolchain. This script then compiles `llvm_ir2obj.cpp` with the
same compile command as `opt.cpp`, links it in place of the stock `opt` main
object, strips the result, runs wasm-opt, and writes the deterministic zstd
asset consumed by the browser worker.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from zstd_compress import compress_zstd

OPT_OBJECT = "tools/opt/CMakeFiles/opt.dir/opt.cpp.o"


def run(argv: list[str] | str, cwd: Path) -> None:
    proc = subprocess.run(argv, cwd=cwd, shell=isinstance(argv, str))
    if proc.returncode:
        raise RuntimeError(f"command failed with exit {proc.returncode}: {argv}")


def opt_compile_command(build: Path) -> tuple[str, str, Path]:
    compile_commands = json.loads((build / "compile_commands.json").read_text(encoding="utf-8"))
    for row in compile_commands:
        if row["file"].endswith("/tools/opt/opt.cpp"):
            return row["command"], row["file"], Path(row["directory"])
    raise RuntimeError(f"{build}/compile_commands.json has no opt.cpp row")


def compile_driver(build: Path, source: Path, output: Path) -> None:
    command, original_source, directory = opt_compile_command(build)
    command = command.replace(original_source, str(source))
    command = command.replace(f"-o {OPT_OBJECT}", f"-o {output}")
    command = command.replace(f"-MT {OPT_OBJECT}", f"-MT {output}")
    command = command.replace(f"-MF {OPT_OBJECT}.d", f"-MF {output}.d")
    if str(source) not in command or str(output) not in command:
        raise RuntimeError("could not rewrite the opt.cpp compile command")
    run(command, directory)


def link_driver(build: Path, object_file: Path, output: Path) -> None:
    proc = subprocess.run(
        ["ninja", "-t", "commands", "bin/opt"],
        cwd=build,
        capture_output=True,
        text=True,
    )
    if proc.returncode:
        raise RuntimeError(proc.stderr)
    command = proc.stdout.strip().splitlines()[-1]
    command = command.replace(OPT_OBJECT, str(object_file))
    command = command.replace("-o bin/opt", f"-o {output}")
    if str(object_file) not in command or str(output) not in command:
        raise RuntimeError("could not rewrite the opt link command")
    run(command, build)


def build_asset(
    build: Path,
    source: Path,
    output: Path,
    llvm_strip: Path,
    wasm_opt: Path,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pysc-ir2obj-") as td:
        tmp = Path(td)
        object_file = tmp / "llvm_ir2obj.o"
        linked = tmp / "llvm-ir2obj.wasm"
        stripped = tmp / "llvm-ir2obj-stripped.wasm"
        optimized = tmp / "llvm-ir2obj-opt.wasm"
        compile_driver(build, source, object_file)
        link_driver(build, object_file, linked)
        run([str(llvm_strip), "-o", str(stripped), str(linked)], build)
        run(
            [
                str(wasm_opt),
                "-Oz",
                "--all-features",
                "--disable-compact-imports",
                str(stripped),
                "-o",
                str(optimized),
            ],
            build,
        )
        output.write_bytes(compress_zstd(optimized.read_bytes()))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--llvm-build",
        type=Path,
        required=True,
        help="wasm32-wasi LLVM build directory containing compile_commands.json and bin/opt",
    )
    parser.add_argument("--source", type=Path, default=Path(__file__).with_name("llvm_ir2obj.cpp"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--llvm-strip", type=Path, required=True)
    parser.add_argument("--wasm-opt", type=Path, required=True)
    args = parser.parse_args()
    missing = [path for path in (args.llvm_strip, args.wasm_opt) if not path.exists()]
    if missing:
        raise RuntimeError(f"missing postprocess tools: {', '.join(map(str, missing))}")
    if shutil.which("ninja") is None:
        raise RuntimeError("ninja is required")
    build_asset(args.llvm_build, args.source, args.output, args.llvm_strip, args.wasm_opt)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
