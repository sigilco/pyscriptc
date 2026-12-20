#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# End-to-end shim validation: CLIF text -> object -> linked binary -> output.
set -e
here=$(dirname "$0")
driver=$(cd "$here/.." && pwd)/target/release/ps-clif-driver
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
"$driver" "$here/probe.clif" -o "$work/probe.o"
cc "$here/main.c" "$work/probe.o" -o "$work/probe"
out=$("$work/probe")
expected="45
42"
if [ "$out" != "$expected" ]; then
    echo "smoke FAILED: got [$out] want [$expected]" >&2
    exit 1
fi
"$driver" "$here/ovf.clif" -o "$work/ovf.o"
cc "$here/ovfmain.c" "$work/ovf.o" -o "$work/ovftest" 2>"$work/link.log"
if grep -q DT_TEXTREL "$work/link.log"; then
    echo "smoke FAILED: text relocation in the linked binary" >&2
    exit 1
fi
out=$("$work/ovftest") && rc=0 || rc=$?
expected="42
raise 1"
if [ "$out" != "$expected" ] || [ "$rc" != 3 ]; then
    echo "smoke FAILED: overflow path got [$out] rc=$rc" >&2
    exit 1
fi
echo "smoke ok: add42 direct, checked_add extern-call overflow trap clean"
