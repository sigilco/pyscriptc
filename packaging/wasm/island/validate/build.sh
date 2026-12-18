#!/bin/bash
# Build the validation caller component, compose it with island.wasm, run
# the composed component under wasmtime. docker-only like build.sh.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cache="$here/../.toolcache"
cpy="$cache/componentize-py"

if [ ! -f "$here/../island.wasm" ]; then
    echo "island.wasm missing - run ../build.sh first" >&2
    exit 1
fi

# wasmtime + wasm-tools ride in docker; fetch static binaries once
wt="$cache/wasmtime"
wtools="$cache/wasm-tools"
if [ ! -x "$wt" ]; then
    mkdir -p "$cache"
    echo "fetching wasmtime 50.0.0"
    curl -sL -o "$cache/wt.tar.xz" "https://github.com/bytecodealliance/wasmtime/releases/download/v50.0.0/wasmtime-v50.0.0-x86_64-linux.tar.xz"
    tar xJf "$cache/wt.tar.xz" -C "$cache"
    cp "$cache/wasmtime-v50.0.0-x86_64-linux/wasmtime" "$wt"
    chmod +x "$wt"
fi
if [ ! -x "$wtools" ]; then
    echo "fetching wasm-tools"
    curl -sL -o "$cache/wtools.tar.gz" "https://github.com/bytecodealliance/wasm-tools/releases/download/v1.243.0/wasm-tools-1.243.0-x86_64-linux.tar.gz"
    tar xzf "$cache/wtools.tar.gz" -C "$cache"
    cp "$cache/wasm-tools-1.243.0-x86_64-linux/wasm-tools" "$wtools"
    chmod +x "$wtools"
fi

# componentize-py needs a newer glibc than some hosts carry; the docker
# fallback is the same shape build.sh uses.
if "$cpy" --version >/dev/null 2>&1; then
    "$cpy" -d "$here/cwit" -w caller componentize "$here/caller_impl" -o "$here/caller.wasm"
else
    docker run --rm -v "$here":/work -w /work -v "$cache":/cpy-cache ubuntu:24.04         /cpy-cache/componentize-py -d cwit -w caller componentize caller_impl -o caller.wasm
fi
"$wtools" compose "$here/caller.wasm" -d "$here/../island.wasm" -o "$here/composed.wasm"
"$wt" run --invoke 'run()' "$here/composed.wasm"
