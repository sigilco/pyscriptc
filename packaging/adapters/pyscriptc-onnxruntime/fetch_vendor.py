"""Fetch the pinned ONNX Runtime artifacts into vendor/ (see VENDOR.toml).

linux+windows consume the official prebuilt tarballs as-is; macOS builds
from source with CMAKE_OSX_DEPLOYMENT_TARGET=11.0 (issue #2102 - the
prebuilts stamp the CI runner's floor, not an API need). Only the pin is
committed; the artifacts are gitignored.
"""

import hashlib
import os
import shutil
import sys
import tarfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

PIN = {
    "version": "1.32.0",
    "linux-x64": {
        "url": "https://github.com/microsoft/onnxruntime/releases/download/v1.32.0/onnxruntime-linux-x64-1.32.0.tgz",
        "sha256": "bb169b7e374731730d2ae406fb39de7be4b315f413a9132efe896261c31bb503",
    },
}


def main() -> None:
    key = "linux-x64" if sys.platform == "linux" else sys.platform
    if key not in PIN or not PIN[key]["url"]:
        print("fetch_vendor: no prebuilt pin for", key, "- the macOS lane builds from source (#2102)")
        sys.exit(1)
    entry = PIN[key]
    dest = os.path.join(HERE, "vendor")
    libdir = os.path.join(dest, "lib")
    incdir = os.path.join(dest, "include")
    if os.path.exists(os.path.join(libdir, "libonnxruntime.so")):
        print("vendor artifacts present")
        return
    tgz = os.path.join(dest, "ort.tgz")
    print("downloading", entry["url"])
    urllib.request.urlretrieve(entry["url"], tgz)
    if entry["sha256"]:
        digest = hashlib.sha256(open(tgz, "rb").read()).hexdigest()
        if digest != entry["sha256"]:
            print("fetch_vendor: sha256 mismatch:", digest)
            sys.exit(1)
    tmp = os.path.join(dest, "extract")
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(tgz) as tf:
        tf.extractall(tmp)
    root = os.path.join(tmp, os.listdir(tmp)[0])
    os.makedirs(libdir, exist_ok=True)
    os.makedirs(incdir, exist_ok=True)
    for name in os.listdir(os.path.join(root, "lib")):
        src = os.path.join(root, "lib", name)
        if name.startswith("libonnxruntime") and os.path.isfile(src):
            shutil.copy2(src, os.path.join(libdir, name))
    for name in os.listdir(os.path.join(root, "include")):
        src = os.path.join(root, "include", name)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(incdir, name), dirs_exist_ok=True)
        else:
            shutil.copy2(src, os.path.join(incdir, name))
    shutil.rmtree(tmp)
    os.unlink(tgz)
    print("vendored onnxruntime", PIN["version"])


if __name__ == "__main__":
    main()
