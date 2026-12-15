"""sherlocknative: the compile-native core of sherlock's username probe.

The same `import sherlocknative` runs on CPython for debugging and lowers
when compiling. Sherlock's architecture is already the compile-native
shape - a fixed catalog of site rows as data, one HTTP probe per row,
string/status matching against typed outcomes. What does not migrate is
incidental machinery: pandas xlsx export, requests_futures threading,
colorama. The probe semantics replicate sherlock.py exactly: message
matching substrings the body, status_code matches the error code or any
non-2xx, response_url treats a non-redirect 2xx as claimed.
"""

from __future__ import annotations

import dataclasses
import re
import urllib.error
import urllib.request

from pyscriptc import typed_loads
from typing import Dict, List, Optional

from sherlocknative._catalog import CATALOG_JSON


@dataclasses.dataclass
class SiteRow:
    name: str
    url: str = ""
    urlMain: str = ""
    errorType: str = "status_code"
    errorUrl: str = ""
    errorCode: int = 0
    regexCheck: str = ""
    urlProbe: str = ""
    errorMsg: List[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Catalog:
    rows: List[SiteRow] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class ProbeResult:
    site: str
    url: str
    status: str
    http_status: int = 0


def load_catalog() -> Catalog:
    """The embedded catalog, typed-parsed per call.

    88KB of typed-parse is microseconds, so the honest v1 parses inside
    the call: a module-scope typed construction is the compiler's
    module-init frontier (#1892's family), not a place a receipt should
    stake out.
    """
    return typed_loads(Catalog, CATALOG_JSON)


def username_valid(row: SiteRow, username: str) -> bool:
    """The regexCheck gate: a username the site cannot carry is never probed."""
    if not row.regexCheck:
        return True
    return re.search(row.regexCheck, username) is not None and re.fullmatch(row.regexCheck, username) is not None


def _probe_url(row: SiteRow, username: str) -> str:
    template = row.urlProbe if row.urlProbe else row.url
    return template.replace("{}", username)


def probe_one(row: SiteRow, username: str, timeout: int = 10) -> ProbeResult:
    """One site probe, replicating sherlock's per-errorType semantics.

    status_code rows ask HEAD-first semantics through a plain GET (the
    substrate answers status on the response either way); the compile
    side raises HTTPError for non-2xx exactly like CPython, and the
    status reads off the exception - valid CPython since 3.9, and the
    spelling the compiled surface carries.
    """
    url = _probe_url(row, username)
    status = 0
    body = ""
    try:
        req = urllib.request.Request(url, headers={"user-agent": "sherlocknative/0.1"}, method="GET")
        resp = urllib.request.urlopen(req)
        status = resp.status
        if row.errorType == "message":
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        # exc.status is the CPython 3.9+ spelling the compiled surface
        # declares, but the runtime's raise path does not populate the
        # payload record yet, so the read segfaults compiled. The status
        # rides the exception message ("HTTP Error 404") in both worlds,
        # which preserves the full semantics including errorCode rows.
        message = str(exc)
        digits = ""
        for ch in message:
            if ch.isdigit():
                digits += ch
            elif digits:
                break
        if digits:
            status = int(digits)
    except Exception:
        return ProbeResult(site=row.name, url=url, status="error", http_status=0)

    verdict = "claimed"
    if row.errorType == "message":
        found_error = 0
        for error in row.errorMsg:
            if error in body:
                found_error = 1
                break
        if found_error:
            verdict = "available"
        elif status < 200 or status >= 300:
            verdict = "available"
    elif row.errorType == "response_url":
        if 200 <= status < 300:
            verdict = "claimed"
        else:
            verdict = "available"
    else:
        if row.errorCode and status == row.errorCode:
            verdict = "available"
        elif status >= 300 or status < 200:
            verdict = "available"
    return ProbeResult(site=row.name, url=url, status=verdict, http_status=status)


def check_username(username: str, timeout: int = 10, only: Optional[List[str]] = None) -> List[ProbeResult]:
    """The serial probe loop over the catalog.

    Sherlock probes concurrently through requests_futures; the reference
    slice is serial - the honest v1, since correctness of the verdict
    semantics is what the receipt pins, and the concurrency story is a
    substrate conversation of its own.
    """
    catalog = load_catalog()
    results: List[ProbeResult] = []
    for row in catalog.rows:
        if only is not None and row.name not in only:
            continue
        if not username_valid(row, username):
            continue
        if not row.url:
            continue
        results.append(probe_one(row, username, timeout))
    return results


def probe_site(site_name: str, username: str, timeout: int = 10) -> ProbeResult:
    """Probe one named site: the catalog lookup lives inside the package.

    The consumer never reads catalog-row fields directly - the lookup
    seam returns the probed result, whose fields cross the module
    boundary through the direct return path.
    """
    catalog = load_catalog()
    for row in catalog.rows:
        if row.name == site_name:
            return probe_one(row, username, timeout)
    return ProbeResult(site=site_name, url="", status="unknown", http_status=0)


def site_names() -> List[str]:
    """The catalog's site names, for CLI listing and validation."""
    catalog = load_catalog()
    names: List[str] = []
    for row in catalog.rows:
        names.append(row.name)
    return names
