"""twinenative: twine's upload core, compile-native in both worlds.

twine's publishing flow reduces to: read the distribution metadata out of
the wheel/sdist archive, encode the multipart/form-data body the PyPI
legacy upload API expects, POST it with basic auth, interpret the status.
Every element is a pure typed transform or an already-lowered lane
(zipfile/tarfile archives, urllib POST), so the whole core compiles
native - and the same file runs under CPython for debugging.

Credential resolution rides keyringnative's closed-world backends; the
receipt harness injects the password through the environment override,
which is the CI publishing shape anyway.
"""

from __future__ import annotations

import os
import sys
import tarfile
import urllib.request
import zipfile
from dataclasses import dataclass

_B64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def b64encode_text(text: str) -> str:
    """base64 over ASCII text - the basic-auth encoding.

    Hand-rolled because the base64 module is not in the lowered subset;
    the transform is exactly the static-table scan shape the compiler
    exists for. ASCII-only: the token user:pass pairs PyPI consumes are.
    """
    data = text.encode("utf-8")
    out = ""
    i = 0
    n = len(data)
    while i + 3 <= n:
        chunk = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
        out += _B64_ALPHABET[(chunk >> 18) & 63]
        out += _B64_ALPHABET[(chunk >> 12) & 63]
        out += _B64_ALPHABET[(chunk >> 6) & 63]
        out += _B64_ALPHABET[chunk & 63]
        i += 3
    rem = n - i
    if rem == 1:
        chunk = data[i] << 16
        out += _B64_ALPHABET[(chunk >> 18) & 63]
        out += _B64_ALPHABET[(chunk >> 12) & 63]
        out += "=="
    elif rem == 2:
        chunk = (data[i] << 16) | (data[i + 1] << 8)
        out += _B64_ALPHABET[(chunk >> 18) & 63]
        out += _B64_ALPHABET[(chunk >> 12) & 63]
        out += _B64_ALPHABET[(chunk >> 6) & 63]
        out += "="
    return out


def parse_metadata(text: str) -> list[tuple[str, str]]:
    """Parse the RFC-822-style metadata headers of METADATA/PKG-INFO.

    Answers the ordered (name, value) pairs; continuation lines (leading
    whitespace) join onto the previous value, and parsing stops at the
    blank line that separates the headers from the long description.
    """
    pairs: list[tuple[str, str]] = []
    for line in text.splitlines():
        if line == "":
            break
        if line[0] in (" ", "\t") and pairs:
            name, value = pairs[-1]
            pairs[-1] = (name, value + "\n" + line.strip())
        elif ":" in line:
            name, _, value = line.partition(":")
            pairs.append((name.strip(), value.strip()))
    return pairs


def metadata_value(pairs: list[tuple[str, str]], name: str) -> str:
    for key, value in pairs:
        if key.lower() == name.lower():
            return value
    return ""


def read_metadata_text(dist_path: str) -> str:
    """Read the METADATA/PKG-INFO text out of a wheel or sdist.

    Wheels are zips with `<name>-<ver>.dist-info/METADATA`; sdists are
    (compressed) tars with `PKG-INFO` at the top level. The archive
    surface is read-only in the subset, which is all publishing needs.
    """
    if dist_path.endswith(".whl") or dist_path.endswith(".zip"):
        zf = zipfile.ZipFile(dist_path)
        names = zf.namelist()
        for name in names:
            if name.endswith(".dist-info/METADATA"):
                data = zf.read(name)
                zf.close()
                return data.decode("utf-8")
        zf.close()
        return ""
    tf = tarfile.open(dist_path)
    names = tf.getnames()
    for name in names:
        if name.endswith("PKG-INFO"):
            member = tf.extractfile(name)
            if member is None:
                tf.close()
                return ""
            data = member.read()
            tf.close()
            return data.decode("utf-8")
    tf.close()
    return ""


def multipart_encode(fields: list[tuple[str, str]], boundary: str) -> bytes:
    """Encode the multipart/form-data body.

    File content travels as a field of its own in this encoding pass:
    the caller places the (already bytes-valued) file payload in the
    fields list with the content marker - publishing distributions are
    small enough that the in-memory encoding is the honest shape (twine
    streams, but the wire format is identical).
    """
    body = b""
    for name, value in fields:
        body += ("--" + boundary + "\r\n").encode("utf-8")
        body += ('Content-Disposition: form-data; name="' + name + '"\r\n\r\n').encode("utf-8")
        body += value.encode("utf-8")
        body += b"\r\n"
    body += ("--" + boundary + "--\r\n").encode("utf-8")
    return body


def multipart_encode_with_file(
    fields: list[tuple[str, str]],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    boundary: str,
) -> bytes:
    """Encode multipart/form-data with the distribution file payload."""
    body = b""
    for name, value in fields:
        body += ("--" + boundary + "\r\n").encode("utf-8")
        body += ('Content-Disposition: form-data; name="' + name + '"\r\n\r\n').encode("utf-8")
        body += value.encode("utf-8")
        body += b"\r\n"
    body += ("--" + boundary + "\r\n").encode("utf-8")
    body += ('Content-Disposition: form-data; name="' + file_field + '"; filename="' + filename + '"\r\n').encode(
        "utf-8"
    )
    body += b"Content-Type: application/octet-stream\r\n\r\n"
    body += file_bytes
    body += b"\r\n"
    body += ("--" + boundary + "--\r\n").encode("utf-8")
    return body


@dataclass
class UploadResult:
    status: int
    reason: str
    dist_name: str
    version: str


def build_upload_fields(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Assemble the PyPI legacy-upload form fields from the metadata."""
    fields: list[tuple[str, str]] = []
    fields.append((":action", "file_upload"))
    fields.append(("protocol_version", "1"))
    for key, value in pairs:
        if key in ("Name", "Version", "Summary", "License", "Author"):
            fields.append((key.lower(), value))
        elif key == "Metadata-Version":
            fields.append(("metadata_version", value))
    return fields


def upload(
    url: str,
    dist_path: str,
    username: str,
    password: str,
) -> UploadResult:
    """Upload one distribution to the index, answering the status.

    The wire shape: multipart/form-data POST with the metadata fields
    plus the `content` file part, basic auth over the credential pair.
    """
    meta_text = read_metadata_text(dist_path)
    pairs = parse_metadata(meta_text)
    dist_name = metadata_value(pairs, "Name")
    version = metadata_value(pairs, "Version")
    fields = build_upload_fields(pairs)
    with open(dist_path, "rb") as fh:
        file_bytes = fh.read()
    filename = os.path.basename(dist_path)
    boundary = "twinenative-boundary-7f3a9c"
    body = multipart_encode_with_file(fields, "content", filename, file_bytes, boundary)
    auth = b64encode_text(username + ":" + password)
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "content-type": "multipart/form-data; boundary=" + boundary,
            "authorization": "Basic " + auth,
        },
        method="POST",
    )
    # Error-path note: urllib.error.HTTPError is raised for non-2xx, but
    # the exception payload attributes (exc.code) do not yet lower - the
    # #1896 family. The success path carries the receipt; a rejected
    # upload surfaces as the raised exception, honestly loud.
    resp = urllib.request.urlopen(req)
    status = resp.status
    resp.read()
    return UploadResult(status=status, reason="ok", dist_name=dist_name, version=version)


def main(argv: list[str]) -> int:
    """CLI receipt: extract metadata, encode, upload, report the status."""
    if len(argv) < 3:
        print("usage: twinenative <index-url> <dist-path>")
        return 2
    url = argv[1]
    dist_path = argv[2]
    meta_text = read_metadata_text(dist_path)
    pairs = parse_metadata(meta_text)
    print("name:", metadata_value(pairs, "Name"))
    print("version:", metadata_value(pairs, "Version"))
    print("summary:", metadata_value(pairs, "Summary"))
    print("fields:", len(build_upload_fields(pairs)))
    password = os.environ.get("KEYRINGNATIVE_PASSWORD_PYPI")
    if not password:
        password = "no-token"
    result = upload(url, dist_path, "__token__", password)
    print("status:", result.status)
    print("reason:", result.reason)
    print("auth-b64:", b64encode_text("__token__:x"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
