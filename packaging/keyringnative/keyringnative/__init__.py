"""keyringnative: the compile-native credential store, both worlds.

The keyring API surface the publishing tools actually use — twine and
poetry consume exactly four verbs keyed by (service, username):
get_password, set_password, delete_password, get_credential. This package
answers them in pure Python so the same file runs under CPython for
debugging and lowers unmodified through pyscriptc.

Backend resolution is closed-world by design:

1. Environment override: KEYRINGNATIVE_PASSWORD_<SERVICE> (service
   uppercased, non-alphanumerics folded to _) answers get_password for
   any username under that service — the CI publishing shape, where the
   token is injected as a secret env var and no store file exists.
2. The file store: a flat tab-separated file at $KEYRINGNATIVE_STORE,
   or ~/.local/share/keyringnative/store by default, written with 0600
   permissions — the keyrings.alt file-backend shape, which is what
   headless publishing uses in practice.

The OS keychain backends (secret-service over dbus, macOS Security,
Windows Credential Manager) are deliberately out of scope: they are
FFI+IPC integrations whose cost buys nothing for the publishing
workload, where headless CI is the center of gravity.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass


@dataclass
class Credential:
    username: str
    password: str


def _store_path() -> str:
    override = os.environ.get("KEYRINGNATIVE_STORE")
    if override:
        return override
    home = os.environ.get("HOME")
    if not home:
        home = "."
    return home + "/.local/share/keyringnative/store"


def _env_key(service: str) -> str:
    out = ""
    for ch in service.upper():
        if ch.isalnum():
            out += ch
        else:
            out += "_"
    return "KEYRINGNATIVE_PASSWORD_" + out


def _read_rows(path: str) -> list[list[str]]:
    rows: list[list[str]] = []
    if not os.path.isfile(path):
        return rows
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 3:
                rows.append(parts)
    return rows


def _write_rows(path: str, rows: list[list[str]]) -> None:
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    text = ""
    for row in rows:
        text += row[0] + "\t" + row[1] + "\t" + row[2] + "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, 0o600)


def get_password(service: str, username: str) -> str | None:
    """Answer the stored password for (service, username), or None."""
    envval = os.environ.get(_env_key(service))
    if envval:
        return envval
    path = _store_path()
    rows = _read_rows(path)
    for row in rows:
        if row[0] == service and row[1] == username:
            return row[2]
    return None


def set_password(service: str, username: str, password: str) -> None:
    """Store the password for (service, username) in the file store."""
    path = _store_path()
    rows = _read_rows(path)
    out: list[list[str]] = []
    replaced = False
    for row in rows:
        if row[0] == service and row[1] == username:
            out.append([service, username, password])
            replaced = True
        else:
            out.append(row)
    if not replaced:
        out.append([service, username, password])
    _write_rows(path, out)


def delete_password(service: str, username: str) -> None:
    """Remove the stored password for (service, username)."""
    path = _store_path()
    rows = _read_rows(path)
    out: list[list[str]] = []
    for row in rows:
        if row[0] != service or row[1] != username:
            out.append(row)
    _write_rows(path, out)


def get_credential(service: str, username: str | None) -> Credential | None:
    """Answer the first credential stored under the service.

    Mirrors keyring.get_credential: when username is None the first
    stored entry for the service answers; otherwise the exact pair.
    """
    path = _store_path()
    rows = _read_rows(path)
    for row in rows:
        if row[0] != service:
            continue
        if username is None or row[1] == username:
            return Credential(username=row[1], password=row[2])
    envval = os.environ.get(_env_key(service))
    if envval:
        return Credential(username=username or "__env__", password=envval)
    return None


def main(argv: list[str]) -> int:
    """CLI receipt: the four verbs exercised end-to-end."""
    set_password("pypi", "__token__", "pypi-secret-1")
    got = get_password("pypi", "__token__")
    print("get:", got)
    cred = get_credential("pypi", None)
    if cred is not None:
        print("cred:", cred.username, cred.password)
    set_password("pypi", "__token__", "pypi-secret-2")
    print("rotated:", get_password("pypi", "__token__"))
    delete_password("pypi", "__token__")
    after = get_password("pypi", "__token__")
    print("after-delete:", "none" if after is None else after)
    envval = os.environ.get(_env_key("envsvc"))
    print("env-override:", "set" if envval else "unset")
    print("env-get:", get_password("envsvc", "anyone"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
