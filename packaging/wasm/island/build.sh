#!/bin/bash
# Build the island component reproducibly: componentize-py (embedded
# CPython, wasm32-wasi) packages island_impl.py against island.wit into
# island.wasm. Runs in docker so the host needs nothing but docker itself.
#
# Pin policy: componentize-py v0.26.0, the version the PoC validated.
# The binary is fetched into .toolcache/ (gitignored) on first use.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cache="$here/.toolcache"
cpy="$cache/componentize-py"
version="0.26.0"

if [ ! -x "$cpy" ]; then
    mkdir -p "$cache"
    echo "fetching componentize-py $version"
    curl -sL -o "$cache/cpy.tgz" \
        "https://github.com/bytecodealliance/componentize-py/releases/download/v$version/componentize-py-v$version-linux-amd64.tar.gz"
    tar xzf "$cache/cpy.tgz" -C "$cache"
    # the tarball layout: a componentize-py binary at top level or one dir down
    if [ ! -x "$cpy" ]; then
        found="$(find "$cache" -name componentize-py -type f | head -1)"
        if [ -n "$found" ]; then
            cp "$found" "$cpy"
            chmod +x "$cpy"
        fi
    fi
fi

if [ ! -x "$cpy" ]; then
    echo "componentize-py fetch failed - place a v$version binary at $cpy" >&2
    exit 1
fi

# The componentize-py binary embeds the CPython build; it runs on the host
# directly when glibc allows, else in docker. Try host first.
if "$cpy" --version >/dev/null 2>&1; then
    "$cpy" -d "$here/island.wit" -w island componentize "$here/island_impl" -o "$here/island.wasm"
else
    docker run --rm -v "$here":/work -w /work -v "$cache":/cpy-cache ubuntu:24.04 \
        /cpy-cache/componentize-py -d island.wit -w island componentize island_impl -o island.wasm
fi
ls -la "$here/island.wasm"
