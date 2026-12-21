# SPDX-License-Identifier: Apache-2.0
# Issue #2403: shutil.copyfile stays byte-exact when the Linux runtime is
# compiled for a glibc floor without copy_file_range declarations and the
# sendfile/buffered fallback path carries the bytes.
import os
import shutil
import tempfile

root = tempfile.mkdtemp()
src = os.path.join(root, "src.bin")
dst = os.path.join(root, "dst.bin")
with open(src, "wb") as handle:
    handle.write(b"fallback payload" * 30000)
copied = shutil.copyfile(src, dst)
print(copied == dst)
print(os.path.getsize(dst) == os.path.getsize(src))
with open(dst, "rb") as handle:
    print(handle.read() == b"fallback payload" * 30000)
