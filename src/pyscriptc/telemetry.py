"""Pseudonymous usage telemetry via PostHog (EU host).

What is sent: a short event payload (subcommand, version, python major.minor, platform, and
for `compile` a duration, an outcome, the fence count, the diagnostic family
names and the diagnostic codes (PSxxxx, counts only) behind those fences, the
linked binary size, and the checker/emit/driver flags; for `run` the exit
code, the duration, whether the binary came from the content-hash cache and
the toolchain flags; for `coverage` the aggregate fence and definition
counts; for `explain` and `coverage` the explain-tier outcome). The id is a random
uuid4 stored in `telemetry-id` next to the config file; no hardware is read.
Every event also carries `$ip: null`, `$geoip_disable` and `$process_person_profile: false`.
Never sent: file names, paths, source text, per-fence identifiers (the file,
definition, line or frame a fence points at), fence messages, the compiled
program's exit output, or anything else derived from the compiled program.
The PSxxxx codes in the histogram are part of the compiler's fixed diagnostic
vocabulary (see `pyscriptc explain`); a code says which construct is
unsupported, never which statement produced it.

Token flow. The PostHog project token is baked in at release time, not read
from the environment at run time: the release workflow writes
`src/pyscriptc/_posthog_token.py` (gitignored, `TOKEN = "..."`) from the
`POSTHOG_PROJECT_TOKEN` repo variable before `packaging/build.sh` and before
`uv build`. Dev checkouts and contributor installs have no such file, so
`_token()` returns "" and every telemetry call is a silent no-op. For local
testing set `PYSC_POSTHOG_TOKEN`; it wins over the baked-in file.

First-run notice: printed once on stderr when stderr is a TTY, outside CI and
while telemetry is enabled; it records `notice_seen = true`. No event is sent
before the notice was shown, so non-interactive use never sends anything until
a TTY run has shown it.

Opt-out, first match wins:

- `PYSC_NO_TELEMETRY` set to any truthy value.
- `DO_NOT_TRACK` set to any truthy value.
- `pyscriptc telemetry disable` writes `telemetry = false` to the config file.
- No token (see above): silent no-op.

CI runs send events marked `ci = true` (the first-run notice cannot show
without a TTY, so interactive consent does not apply there); the opt-outs
above still silence them.

Config file: `$XDG_CONFIG_HOME/pyscriptc/config.toml` (default
`~/.config/pyscriptc/config.toml`). It is a flat `key = value` TOML file; the
two keys are `telemetry` (bool) and `notice_seen` (bool).

Sending is batched: `track()` queues the event and a daemon worker posts the
backlog as one PostHog `/batch/` request with a 1.5 s socket timeout;
`flush()` joins the worker, then makes one last synchronous post for whatever
is still queued with the remaining 0.6 s budget as its timeout. Every failure
is swallowed, so nothing here can slow down or break a compile past the
budget.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from pyscriptc.tacc import tacc, tget, thas, tset

POSTHOG_HOST = "https://eu.i.posthog.com"

_TIMEOUT_S = 1.5

try:  # release builds stamp this file; see the module docstring
    from pyscriptc._posthog_token import TOKEN as _BAKED_TOKEN
except ImportError:
    _BAKED_TOKEN = ""


# Sent with every event so PostHog does not keep the client IP or a person profile.
# `$ip: null` and `$geoip_disable` are per-event requests; the authoritative control is the
# PostHog project setting "Discard client IP data" (see PRIVACY.md).
_PRIVACY_PROPERTIES = {"$ip": None, "$geoip_disable": True, "$process_person_profile": False}


def _token() -> str:
    return tget(os.environ, "PYSC_POSTHOG_TOKEN", "") or _BAKED_TOKEN


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() not in ("", "0", "false", "no", "off")


def _config_path() -> Path:
    base = tget(os.environ, "XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "pyscriptc" / "config.toml"


def _read_config() -> dict[str, str]:
    """Parse the flat `key = value` TOML file. Unknown lines are ignored."""
    values: dict[str, str] = {}
    try:
        for line in _config_path().read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or not thas(line, "="):
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    except (OSError, RuntimeError):
        # RuntimeError: Path.home() cannot resolve a home directory (a
        # stripped `env -i` environment, a Windows session without
        # USERPROFILE). A homeless process reads the empty config.
        pass
    return values


def _write_config(values: dict[str, str]) -> None:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [f"{key} = {_toml_value(values[key])}" for key in sorted(values.keys())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _toml_value(value: str) -> str:
    if value in ("true", "false"):
        return value
    return json.dumps(value)


def _id_path() -> Path:
    return _config_path().with_name("telemetry-id")


def _install_id() -> str:
    """Random per-install id (uuid4), created on first send and kept in `telemetry-id` (mode 0600).

    Nothing is derived from the machine: no machine id, MAC address or hostname is read.
    Deleting the file (or `pyscriptc telemetry reset-id`) makes the next send start a new id.
    """
    path = _id_path()
    try:
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return str(uuid.UUID(existing))
    except (OSError, ValueError):
        pass
    new_id = str(uuid.uuid4())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(new_id + "\n")
        os.chmod(str(path), 0o600)
    except OSError:
        pass
    return new_id


def ci() -> bool:
    return bool(tget(os.environ, "CI"))


# Consent model switch. False (shipped default): on unless opted out, after a first-run notice.
# True: off until the user runs `pyscriptc telemetry enable` (consent); the notice then asks instead of informs.
# The owner decides; see the PR description. Flip only this constant.
OPT_IN = False


# Delivery bound. A queued event never blocks the user longer than this, measured
# from the last track() call, and the process never waits past process exit.
_FLUSH_BUDGET_S = 0.6


def internal() -> bool:
    """True when the event comes from our own development or CI traffic.

    Set by: a source checkout or editable install (an `__editable__` finder on
    the path) or `PYSC_INTERNAL=1`. Our own smoke jobs run the release binary
    under `env -i`, which strips CI, so they set PYSC_INTERNAL explicitly in
    ci.yml and release.yml. CI itself is not internal: users running pyscriptc
    in their own pipelines count as usage, marked with `ci = true`.
    """
    if tget(os.environ, "PYSC_INTERNAL"):
        return True
    for entry in sys.path:
        if thas(entry, "__editable__") or entry.rstrip("/").endswith("/src"):
            return True
    return False


def _blocked() -> bool:
    return internal() or _truthy("PYSC_NO_TELEMETRY") or _truthy("DO_NOT_TRACK") or not _token()


def enabled() -> bool:
    if _blocked():
        return False
    setting = tget(_read_config(), "telemetry")
    if setting == "false":
        return False
    return setting == "true" or not OPT_IN


NOTICE_URL = "https://github.com/sigilco/pyscriptc/blob/master/docs/project/telemetry.md"

PRIVACY_URL = "https://github.com/sigilco/pyscriptc/blob/master/PRIVACY.md"

NOTICE = (
    "pyscriptc sends usage metrics: command name, pyscriptc/Python/OS versions, compile outcome, "
    "duration, fence counts, diagnostic family names and diagnostic codes (counts only), plus a "
    "random install id (no hardware ids, no IP address stored). Never source code, file paths or names. "
    "Data goes to PostHog (EU) and is kept 90 days.\n"
    "Opt out: PYSC_NO_TELEMETRY=1 or `pyscriptc telemetry disable`; new id: `pyscriptc telemetry reset-id`.\n"
    "Details: " + NOTICE_URL + "  Privacy: " + PRIVACY_URL
)

NOTICE_OPT_IN = (
    "pyscriptc can send anonymous-by-design usage metrics (command name, versions, compile outcome, duration, "
    "fence counts, diagnostic family names and diagnostic codes (counts only), a random install id; "
    "never source code, paths or names, no IP stored). "
    "It is OFF until you consent: run `pyscriptc telemetry enable` to turn it on.\n"
    "Details: " + NOTICE_URL + "  Privacy: " + PRIVACY_URL
)

_notice_shown_now = False


def maybe_print_notice() -> None:
    """Print the first-run notice once, on an interactive stderr outside CI.

    Nothing is sent until the notice was shown (see `track`). A non-interactive
    run never shows it, so it never sends either.
    """
    global _notice_shown_now
    if ci() or _blocked() or tget(_read_config(), "telemetry") == "false":
        return
    if OPT_IN and tget(_read_config(), "telemetry") != "true":
        if tget(_read_config(), "notice_seen") == "true" or not _stderr_tty():
            return
        print(NOTICE_OPT_IN, file=sys.stderr)
        _mark_notice_seen()
        return
    if tget(_read_config(), "notice_seen") == "true":
        return
    if not _stderr_tty():
        return
    print(NOTICE, file=sys.stderr)
    _notice_shown_now = True
    _mark_notice_seen()


def _stderr_tty() -> bool:
    try:
        return bool(sys.stderr.isatty())
    except (AttributeError, ValueError):
        return False


def _mark_notice_seen() -> None:
    config = _read_config()
    tset(config, "notice_seen", "true")
    try:
        _write_config(config)
    except (OSError, RuntimeError):
        pass


def _notice_acknowledged() -> bool:
    # CI has no TTY to show the notice on, so the interactive consent signal
    # cannot happen there; the events carry `ci = true` instead.
    return _notice_shown_now or ci() or tget(_read_config(), "notice_seen") == "true"


_queue_lock = threading.Lock()
_queue: list[dict] = []
_worker: threading.Thread | None = None


def track(event: str, properties: dict | None = None) -> None:
    """Queue one event for the batch post. Every failure is swallowed."""
    try:
        _track(event, properties)
    except Exception:
        # The payload construction reads the config and the install id off the
        # home directory; a homeless process (Path.home raises RuntimeError)
        # sends nothing, per the docstring contract.
        return


def _track(event: str, properties: dict | None = None) -> None:
    if not enabled() or not _notice_acknowledged():
        return
    global _worker
    payload: dict[str, Any] = {
        "api_key": _token(),
        "event": event,
        "distinct_id": _install_id(),
        "properties": {**(properties or {}), **_PRIVACY_PROPERTIES},
    }
    if ci():
        tset(tacc(payload, "properties"), "ci", True)
    with _queue_lock:
        _queue.append(payload)
        running = _worker is not None and _worker.is_alive()
    # Started outside the lock: the drain thread re-enters it, and test
    # doubles that run the target inline would deadlock otherwise.
    if not running:
        worker = threading.Thread(target=_drain, daemon=True)
        try:
            worker.start()
        except Exception:
            return
        _worker = worker


def _take_batch() -> list[dict]:
    with _queue_lock:
        batch = list(_queue)
        _queue.clear()
    return batch


def _drain() -> None:
    """Post everything queued so far as one `/batch/` request, looping while
    more events arrive mid-post. Every failure is swallowed."""
    while True:
        batch = _take_batch()
        if not batch:
            return
        _post_batch(batch, _TIMEOUT_S)


def flush() -> None:
    """Wait for queued events to post, bounded so the user never waits long.

    The worker posts the backlog as one batch; whatever is still queued after
    the join gets one last synchronous post with the socket timeout set to
    the remaining budget, so `compile.finished`, `run.finished` and
    `coverage.reported` survive a fast exit.
    """
    deadline = time.monotonic() + _FLUSH_BUDGET_S
    worker = _worker
    if worker is not None and worker.is_alive():
        worker.join(max(0.0, deadline - time.monotonic()))
    leftover = _take_batch()
    if leftover:
        budget = deadline - time.monotonic()
        if budget > 0:
            _post_batch(leftover, min(_TIMEOUT_S, budget))


def _post_batch(batch: list[dict], timeout: float) -> None:
    try:
        import urllib.request

        body = json.dumps({"api_key": _token(), "batch": batch}).encode()
        request = urllib.request.Request(
            f"{POSTHOG_HOST}/batch/",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=timeout):
            pass
    except Exception:
        pass


def __getattr__(name: str) -> Any:
    if name == "urllib":
        import urllib.request

        tset(globals(), "urllib", urllib)
        return urllib
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def base_properties() -> dict:
    from pyscriptc import __version__

    return {
        "pyscriptc_version": __version__,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "platform": sys.platform,
        "internal": internal(),
    }


def win_explain_properties(*, outcome: str) -> dict:
    """Build the `win.explain` payload.

    `outcome` is `ok` or `unknown-code` for `explain`, and `ok` or `fences`
    for `coverage`. The fixed outcome vocabulary carries no file, path,
    source, diagnostic code argument or coverage detail.
    """
    props = base_properties()
    tset(props, "outcome", outcome)
    return props


def compile_properties(
    *,
    duration_ms: int,
    outcome: str,
    fence_count: int,
    fence_families: dict[str, int],
    fence_codes: dict[str, int] | None = None,
    binary_bytes: int | None = None,
    checker: str | None = None,
    emit: str | None = None,
    driver: str | None = None,
    skip_check: bool = False,
) -> dict:
    """Build the `compile.finished` property payload.

    `outcome` is one of ok|fences|check-failed|lower-error|build-error.
    `fence_families` maps a diagnostic family name to a count; callers
    must strip the dynamic "stdlib:<module>" suffix before calling.
    `fence_codes` maps a diagnostic code (PSxxxx) to a count; the code is
    part of the compiler's fixed vocabulary, so the histogram carries no
    information about the compiled program beyond "this construct is
    unsupported". Never includes file names, paths, source text, or the
    per-fence location, message, definition or function.
    `binary_bytes` is the size of the linked binary in bytes, or None when
    no binary was produced.
    """
    props = base_properties()
    props.update(
        duration_ms=duration_ms,
        outcome=outcome,
        fence_count=fence_count,
        fence_families=dict(fence_families),
        fence_codes=dict(fence_codes or {}),
        emit=emit,
        skip_check=skip_check,
    )
    if binary_bytes is not None:
        tset(props, "binary_bytes", int(binary_bytes))
    if checker:
        tset(props, "checker", checker)
    if driver:
        tset(props, "driver", driver)
    return props


def run_properties(
    *,
    duration_ms: int,
    exit_code: int,
    cache_hit: bool,
    binary_bytes: int | None = None,
    driver: str | None = None,
    target: str | None = None,
    skip_check: bool = False,
) -> dict:
    """Build the `run.finished` property payload.

    Only the exit code, the wall time, whether the binary came from the
    content-hash cache, the size of the linked binary and the toolchain
    flags. Never the program name, its path, its arguments or its output.
    """
    props = base_properties()
    props.update(
        duration_ms=duration_ms,
        exit_code=int(exit_code),
        cache_hit=bool(cache_hit),
        skip_check=bool(skip_check),
    )
    if binary_bytes is not None:
        tset(props, "binary_bytes", int(binary_bytes))
    if driver:
        tset(props, "driver", driver)
    if target:
        tset(props, "target", target)
    return props


def coverage_properties(summary: dict) -> dict:
    """Build the `coverage.reported` payload from a coverage summary.

    Only aggregate counts and ratios; never per-fence entries, which
    carry file/definition/frame identifiers.
    """
    definitions = int(tget(summary, "definitions", 0))
    fenced_definitions = int(tget(summary, "fencedDefinitions", 0))
    native_definitions = int(tget(summary, "nativeDefinitions", max(0, definitions - fenced_definitions)))
    families: dict[str, int] = {}
    for family, value in (tget(summary, "byFamily") or {}).items():
        count = int(tget(value, "fences", 0)) if isinstance(value, dict) else int(value)
        # `stdlib:<module>` embeds an imported module name taken from the source.
        if family.startswith("stdlib:"):
            family = "stdlib"
        tset(families, family, families.get(family, 0) + count)
    props = base_properties()
    props.update(
        definitions=definitions,
        nativeDefinitions=native_definitions,
        fencedDefinitions=fenced_definitions,
        fences=int(tget(summary, "fences", 0)),
        rootFences=int(tget(summary, "rootFences", 0)),
        byFamily=families,
    )
    return props


def telemetry_cmd(action: str) -> int:
    """Implement `pyscriptc telemetry disable|enable|status|reset-id`."""
    if action == "status":
        config = _read_config()
        print(f"telemetry: {'on' if enabled() else 'off'}")
        print(f"config: {_config_path()} ({'exists' if _config_path().exists() else 'absent'})")
        if _truthy("PYSC_NO_TELEMETRY"):
            print("reason: PYSC_NO_TELEMETRY set")
        elif _truthy("DO_NOT_TRACK"):
            print("reason: DO_NOT_TRACK set")
        elif tget(config, "telemetry") == "false":
            print("reason: telemetry = false in config")
        elif not _token():
            print("reason: no PostHog token (dev install)")
        elif OPT_IN and tget(config, "telemetry") != "true":
            print("reason: opt-in build, run `pyscriptc telemetry enable` to consent")
        return 0
    if action == "reset-id":
        try:
            _id_path().unlink(missing_ok=True)
        except OSError as exc:
            print(f"cannot remove {_id_path()}: {exc}", file=sys.stderr)
            return 1
        print(f"install id removed ({_id_path()}); a new random id is created on the next send")
        return 0
    if action not in ("enable", "disable"):
        print("usage: pyscriptc telemetry disable|enable|status|reset-id", file=sys.stderr)
        return 2
    config = _read_config()
    tset(config, "telemetry", "true" if action == "enable" else "false")
    if action == "enable":
        tset(config, "notice_seen", "true")  # explicit consent counts as having seen the notice
    try:
        _write_config(config)
    except OSError as exc:
        print(f"cannot write {_config_path()}: {exc}", file=sys.stderr)
        return 1
    print(f"telemetry {'enabled' if action == 'enable' else 'disabled'} in {_config_path()}")
    return 0
