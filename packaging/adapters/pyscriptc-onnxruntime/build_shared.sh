#!/bin/sh
# Build the ctypes twin's shared shim. The compiled world links the shim
# statically through the ffi manifest; the CPython world dlopens this.
set -e
here="$(cd "$(dirname "$0")" && pwd)"
cc -shared -fPIC -O2 -DORT_STANDALONE -I "$here/vendor/include" \
    -o "$here/libort-shim.so" "$here/ps_ffi_ort.c" -ldl
echo "built $here/libort-shim.so"
