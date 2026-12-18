"""The mobile triples: what they are, what they refuse, and what they exclude.

A mobile triple is a target a native app links against: the iOS device, the
iOS simulator and Android, all aarch64. Three rules follow from the shape of
those platforms and they live here so every call site agrees:

- An executable build is refused. An iOS or Android app has no use for a
  standalone binary, and the linker shapes differ enough that a binary that
  links on a desktop says nothing about the library that will actually ship.
  The refusal carries the stable code PS4101.
- The driver is clang with an explicit sysroot, never zig. Zig bundles libc
  for its tier-A desktop targets, but not bionic and not the Apple SDKs, so
  the iOS path reads the sysroot from `xcrun --show-sdk-path` and the Android
  path from the NDK the user points at. The spike (#353/#354) confirms which
  of these needs tuning; the shape is fixed.
- The host-only runtime surface is excluded. `ps_sub.c` forks and execs,
  `ps_osfd.c` opens raw file descriptors, and neither exists in an app
  sandbox. The exclusion is at build time, so the symbols are absent from the
  archive instead of failing at the first call.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tacc, thas
from pyscriptc.targetfamilies import is_mobile_target_name

# The stable diagnostic code for "this target has no executable build".
# Registered in `pyscriptc.diagnostics`, so `pyscriptc explain PS4101` works.
MOBILE_REFUSAL_CODE = "PS4101"

# The Android API level the NDK sysroot targets. 24 is the modern minSdk
# floor: over 96 percent device coverage, matching the AndroidX default.
ANDROID_API_DEFAULT = 24

# The runtime files a mobile build does not carry. `ps_sub.c` forks and execs,
# `ps_osfd.c` opens raw file descriptors: neither has a meaning inside an app
# sandbox, and both pull in headers a phone SDK does not ship. `ps_aproc.c`
# is the async subprocess (issue #1224): it forks and execs too. `ps_popen.c`
# is the sync child handle (issue #1345): it forks and execs as well.
# `ps_sock.c`
# is the TCP socket surface (issue #1270): an app sandbox does not open
# listening sockets either. `ps_http_server.c` is the http.server surface
# (issue #1270, slice 2): it sits on the listening socket, so the sandbox
# has no story for it either. `ps_stream.c` is the asyncio stream surface
# (issue #1281): it rides the same socket, so the sandbox has no story
# for it either.
MOBILE_EXCLUDED_SOURCES: list[str] = [
    "ps_osfd.c",
    "ps_sub.c",
    "ps_aproc.c",
    "ps_popen.c",
    "ps_sock.c",
    "ps_http_server.c",
    "ps_stream.c",
]

# The 16 KB page-alignment link flags Google Play requires of any shared
# object built for Android 15+ (the 2025-11-01 rule). A static archive has no
# ELF program headers of its own, so it inherits the consumer's alignment;
# these flags belong on the shared-object outputs a consumer links the
# archive into.
ANDROID_PAGE_FLAGS: list[str] = [
    "-Wl,-z,max-page-size=16384",
    "-Wl,-z,common-page-size=16384",
]


class MobileRefusal(SpikeError):
    """A mobile target was asked for something it does not have.

    `code` is the stable code callers match on; the message names the fix.
    """

    def __init__(self, message: str, code: str = MOBILE_REFUSAL_CODE) -> None:
        super().__init__(code, message)


@dataclass(frozen=True)
class MobileTarget:
    """One mobile triple and the toolchain facts a build needs for it."""

    # The triple as the user writes it and as cc sees it.
    name: str
    cc_target: str
    # `ios` or `android`: picks the archive tool and the sysroot source.
    family: str


def _mobile_targets() -> dict[str, MobileTarget]:
    """The three supported mobile triples. Module scope cannot hold a dict of
    records (module assignments must be constants), so the table is built per
    call; callers treat it as read-only."""

    return {
        "aarch64-apple-ios": MobileTarget(
            "aarch64-apple-ios",
            "aarch64-apple-ios15.0",
            "ios",
        ),
        "aarch64-apple-ios-simulator": MobileTarget(
            "aarch64-apple-ios-simulator",
            "aarch64-apple-ios15.0-simulator",
            "ios",
        ),
        "aarch64-linux-android": MobileTarget(
            "aarch64-linux-android",
            "aarch64-linux-android",
            "android",
        ),
    }


def normalize_target(target: str | None) -> str | None:
    """The canonical triple for `target`, or None when there is no target."""
    if target is None:
        return None
    targets = _mobile_targets()
    if target in targets:
        return targets[target].name
    return target


def is_mobile_target(target: str | None) -> bool:
    """True when `target` is one of the three mobile triples."""
    return is_mobile_target_name(target)


def mobile_target(target: str) -> MobileTarget:
    """The resolved target record for a mobile triple.

    A triple carrying its own minimum version (`aarch64-apple-ios15.0`) still
    resolves when it names a supported platform; the version the compiler
    stamps is our choice, not the user's spelling.
    """
    targets = _mobile_targets()
    if target in targets:
        return targets[target]
    for known in targets.values():
        if target == known.cc_target or target.startswith(known.name.split("-ios")[0] + "-ios"):
            return known
    raise MobileRefusal(f"{target!r} is not a mobile target: one of {', '.join(sorted(targets.keys()))}")


def require_mobile_target(target: str | None, what: str) -> MobileTarget:
    """The resolved target, or a refusal naming the three supported ones.

    `what` names the operation that needs a mobile target, so the message
    says which one failed.
    """
    names = ", ".join(sorted(_mobile_targets().keys()))
    if target is None:
        raise MobileRefusal(f"{what} needs a mobile target: one of {names} (got None)")
    if not is_mobile_target(target):
        raise MobileRefusal(f"{what} needs a mobile target: one of {names} (got {target!r})")
    return mobile_target(target)


def excluded_sources(runtime: Path) -> list[Path]:
    """The runtime files a mobile build leaves out."""
    out: list[Path] = []
    for name in MOBILE_EXCLUDED_SOURCES:
        path = runtime / name
        if path.is_file():
            out.append(path)
    return out


# Lowered surfaces whose runtime lives in a file the mobile archive excludes.
# The fence carries the same code the desktop build would give for a broken
# surface use, but the message says what the mobile target is missing, so the
# failure lands at compile time instead of as an undefined symbol at link.
MOBILE_FENCE_HINTS: dict[str, str] = {
    "subprocess": (
        "subprocess spawns processes, and a mobile sandbox has no fork/exec: the mobile archive leaves ps_sub.c out"
    ),
    "osfd": ("raw file descriptors have no meaning inside an app sandbox: the mobile archive leaves ps_osfd.c out"),
    "sock": ("a socket server has no meaning inside an app sandbox: the mobile archive leaves ps_sock.c out"),
    "httpsrv": ("an HTTP server has no meaning inside an app sandbox: the mobile archive leaves ps_http_server.c out"),
}


# The runtime symbols the excluded files define. A lowered call that reaches
# one of them cannot link into a mobile archive, so the lowering fences it.
MOBILE_EXCLUDED_SYMBOLS: dict[str, str] = {
    "ps_sub_run": "subprocess",
    "ps_sub_call": "subprocess",
    "ps_sub_check_call": "subprocess",
    "ps_aproc_new": "subprocess",
    # The pipe form of the async subprocess (issue #1266): the same
    # excluded file owns the spawn and the two capture reads.
    "ps_aproc_stdout": "subprocess",
    "ps_aproc_stderr": "subprocess",
    # The sync child handle (issue #1345): the spawn, the process surface
    # and the pipe helpers live in the same excluded file, and an app
    # sandbox has no fork/exec either.
    "ps_popen_new": "subprocess",
    "ps_popen_pid": "subprocess",
    "ps_popen_poll": "subprocess",
    "ps_popen_reaped": "subprocess",
    "ps_popen_wait": "subprocess",
    "ps_popen_signal": "subprocess",
    "ps_popen_terminate": "subprocess",
    "ps_popen_kill": "subprocess",
    "ps_popen_pipe": "subprocess",
    "ps_pipe_read": "subprocess",
    "ps_pipe_out_readline": "subprocess",
    "ps_pipe_write": "subprocess",
    "ps_pipe_flush": "subprocess",
    "ps_pipe_close": "subprocess",
    "ps_pipe_text_read": "subprocess",
    "ps_pipe_text_readline": "subprocess",
    "ps_pipe_text_write": "subprocess",
    # os.system shells out, so its helper lives in the same excluded file
    # (issue #503): an app sandbox has no fork/exec either.
    "ps_os_system": "subprocess",
    # The socket surface (issue #1270): every helper lives in the excluded
    # ps_sock.c, and an app sandbox has no listening socket either.
    "ps_sock_new": "sock",
    "ps_sock_setsockopt_reuseaddr": "sock",
    "ps_sock_bind": "sock",
    "ps_sock_listen": "sock",
    "ps_sock_accept": "sock",
    "ps_sock_getsockname": "sock",
    "ps_sock_peer_host": "sock",
    "ps_sock_peer_port": "sock",
    "ps_sock_connect": "sock",
    # The nonblocking-connect pair (issue #177): the same socket story,
    # the same excluded file.
    "ps_sock_connect_nb": "sock",
    "ps_sock_connect_done": "sock",
    "ps_sock_recv": "sock",
    "ps_sock_send": "sock",
    "ps_sock_sendall": "sock",
    "ps_sock_close": "sock",
    "ps_sock_fileno": "sock",
    "ps_sock_fd": "sock",
    "ps_sock_wrap": "sock",
    # The asyncio stream surface (issue #1281) rides the same excluded
    # file's socket: every helper lives in ps_stream.c, and the open
    # connection is a socket story an app sandbox does not carry either.
    "ps_stream_open": "sock",
    "ps_stream_connect_park": "sock",
    "ps_stream_park": "sock",
    "ps_stream_want": "sock",
    "ps_stream_read": "sock",
    "ps_stream_readline": "sock",
    "ps_stream_readexactly": "sock",
    "ps_stream_write_buf": "sock",
    "ps_stream_drain": "sock",
    "ps_stream_close": "sock",
    "ps_stream_wait_closed": "sock",
    # The asyncio server surface (issue #1281, slice 2) rides the same
    # excluded file's socket: every helper lives in ps_stream.c, and a
    # listening socket has no meaning inside an app sandbox either.
    "ps_server_open": "sock",
    "ps_server_set_callback": "sock",
    "ps_server_callback": "sock",
    "ps_server_park": "sock",
    "ps_server_accepted": "sock",
    "ps_server_close": "sock",
    "ps_server_is_serving": "sock",
    "ps_server_closed": "sock",
    "ps_server_socket": "sock",
    "ps_server_port": "sock",
    # The http.server surface (issue #1270, slice 2): every helper lives in
    # the excluded ps_http_server.c, and an app sandbox has no listening
    # socket for the server to sit on either.
    "ps_httpsrv_new": "httpsrv",
    "ps_httpsrv_shutdown": "httpsrv",
    "ps_httpsrv_host": "httpsrv",
    "ps_httpsrv_port": "httpsrv",
    "ps_httpsrv_serve_one": "httpsrv",
    "ps_httpsrv_finish": "httpsrv",
    "ps_httpsrv_close": "httpsrv",
    "ps_httpsrv_stopped": "httpsrv",
    "ps_httpresp_new": "httpsrv",
    "ps_httpresp_send_response": "httpsrv",
    "ps_httpresp_send_header": "httpsrv",
    "ps_httpresp_end_headers": "httpsrv",
    "ps_httpresp_wfile_write": "httpsrv",
    "ps_httpresp_wfile_flush": "httpsrv",
    "ps_httpresp_wfile": "httpsrv",
    "ps_httpresp_status": "httpsrv",
    "ps_httpreq_method": "httpsrv",
    "ps_httpreq_path": "httpsrv",
    "ps_httpreq_body": "httpsrv",
    "ps_httpreq_header": "httpsrv",
    "ps_httpreq_header_hit": "httpsrv",
    "ps_httpreq_headers": "httpsrv",
    "ps_httpreq_rfile": "httpsrv",
    "ps_httpreq_rfile_read": "httpsrv",
    "ps_os_open": "osfd",
    "ps_os_close": "osfd",
    "ps_os_read": "osfd",
    "ps_os_write": "osfd",
    "ps_os_fstat": "osfd",
    "ps_os_lstat": "osfd",
    "ps_os_utime": "osfd",
    "ps_os_pipe": "osfd",
    "ps_os_dup": "osfd",
    "ps_os_dup2": "osfd",
}


def mobile_fence_hint(text: str) -> str | None:
    """The mobile sentence for a lowered surface, or None when it is not one.

    Matched on the surface key (`subprocess`, `osfd`), not on fence messages,
    so wording changes cannot silently unhook it.
    """
    if thas(text.lower(), "subprocess"):
        return tacc(MOBILE_FENCE_HINTS, "subprocess")
    if thas(text.lower(), "osfd"):
        return tacc(MOBILE_FENCE_HINTS, "osfd")
    if thas(text.lower(), "sock"):
        return tacc(MOBILE_FENCE_HINTS, "sock")
    if thas(text.lower(), "httpsrv"):
        return tacc(MOBILE_FENCE_HINTS, "httpsrv")
    return None
