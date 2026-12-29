"""Call lowering for the modules in `stdmore`.

The lowerer evaluates arguments and reports fences. This module decides which
calls are in the closed surface and which symbol implements them: per-module
handlers live in the sibling `_*.py` modules, and this file keeps only the
`(module, attr)` registry, the `builtin_call` table and the shared table
consults (`CALL_FENCES`, `FOR_ONLY`, `WITH_ONLY`, `fixed_spec`).
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from typing import Any

from pyscriptc.reflection import inspect_note
from pyscriptc.restlower._archive import _archive_method, _tarfile_open, _zipfile_open
from pyscriptc.restlower._argparse import _parser
from pyscriptc.restlower._asyncio import (
    _asyncio_create_task,
    _asyncio_gather,
    _asyncio_get_running_loop,
    _asyncio_run,
    _asyncio_sleep,
    _asyncio_timeout,
    _asyncio_wait_for,
    _run_coroutine_threadsafe,
)
from pyscriptc.restlower._asyncio_proc import (
    _create_subprocess_exec,
)
from pyscriptc.restlower._asyncio_server import (
    _start_server,
)
from pyscriptc.restlower._asyncio_streams import (
    _open_connection,
)
from pyscriptc.restlower._asyncio_sync import (
    _prim_call,
    _to_thread,
)
from pyscriptc.restlower._builtins import (
    _abs,
    _base_repr,
    _chr,
    _divmod,
    _getattr,
    _hasattr,
    _isinstance,
    _ord,
    _pow_call,
    _repr,
    _round,
    _type_call,
)
from pyscriptc.restlower._collections import _counter, _defaultdict, _deque, _ordered
from pyscriptc.restlower._copy import _copy_call
from pyscriptc.restlower._csv import _csv_call
from pyscriptc.restlower._ctypes import _sizeof
from pyscriptc.restlower._dataclasses import _dataclass_asdict, _dataclass_field, _dataclass_fields, _dataclass_replace
from pyscriptc.restlower._datetime import _datetime_ctor, _fromtimestamp, _ints, _now, _timedelta, _timezone_ctor
from pyscriptc.restlower._dotenv import _dotenv_call
from pyscriptc.restlower._email import _email_call, _email_method
from pyscriptc.restlower._folds import _eval_fold, _hash_fold, _static_builtin_fold
from pyscriptc.restlower._functools import _reduce
from pyscriptc.restlower._gen_base64 import _base64_call
from pyscriptc.restlower._gen_binascii import _binascii_call
from pyscriptc.restlower._gen_calendar import _calendar_call
from pyscriptc.restlower._gen_copy import _copy_call as _gen_copy_call
from pyscriptc.restlower._gen_datetime import _datetime_call as _gen_datetime_call
from pyscriptc.restlower._gen_fnmatch import _fnmatch_call
from pyscriptc.restlower._gen_hashlib import _hashlib_call as _gen_hashlib_call
from pyscriptc.restlower._gen_html import _html_call
from pyscriptc.restlower._gen_inspect import _inspect_call as _gen_inspect_call
from pyscriptc.restlower._gen_logging import _logging_call
from pyscriptc.restlower._gen_os import _os_call
from pyscriptc.restlower._gen_pathlib import _pathlib_call as _gen_pathlib_call
from pyscriptc.restlower._gen_platform import _platform_call
from pyscriptc.restlower._gen_posixpath import _posixpath_call
from pyscriptc.restlower._gen_secrets import _secrets_call
from pyscriptc.restlower._gen_shutil import _shutil_call
from pyscriptc.restlower._gen_socket import _socket_call as _gen_socket_call
from pyscriptc.restlower._gen_stat import _stat_call
from pyscriptc.restlower._gen_subprocess import _subprocess_call as _gen_subprocess_call
from pyscriptc.restlower._gen_sys import _sys_call
from pyscriptc.restlower._gen_tarfile import _tarfile_call
from pyscriptc.restlower._gen_tempfile import _tempfile_call
from pyscriptc.restlower._gen_textwrap import _textwrap_call as _gen_textwrap_call
from pyscriptc.restlower._gen_threading import _threading_call as _gen_threading_call
from pyscriptc.restlower._gen_time import _time_call
from pyscriptc.restlower._gen_unicodedata import _unicodedata_call
from pyscriptc.restlower._gen_urllib_parse import _urllib_parse_call
from pyscriptc.restlower._gen_uuid import _uuid_call as _gen_uuid_call
from pyscriptc.restlower._gen_warnings import _warnings_call
from pyscriptc.restlower._gen_zipfile import _zipfile_call
from pyscriptc.restlower._hashlib import _hashlib_call, _hashlib_method
from pyscriptc.restlower._heapq import _heapq_call
from pyscriptc.restlower._hmac import _hmac, _hmac_compare
from pyscriptc.restlower._httpserver import _httpserver_call, _httpserver_method
from pyscriptc.restlower._inspect import _inspect_call
from pyscriptc.restlower._io import _input, _mkstemp, _named_temp, _open, _print
from pyscriptc.restlower._iterators import (
    _enumerate_value,
    _filter,
    _iter,
    _map,
    _mk_iter,
    _next,
    _range_value,
    _reversed,
    _zip_value,
)
from pyscriptc.restlower._itertools import _itertools
from pyscriptc.restlower._jwt import _jwt_call
from pyscriptc.restlower._minmax import _minmax, _sorted, _sum
from pyscriptc.restlower._ndarray import _ndarray_call
from pyscriptc.restlower._operator import _bisect, _join, _operator
from pyscriptc.restlower._orjson import _orjson_call
from pyscriptc.restlower._ospath import (
    _commonpath,
    _os_dup,
    _os_dup2,
    _os_open,
    _os_pipe,
    _os_read,
    _relpath,
    _split,
    _splitdrive,
    _splitext,
    _walk,
)
from pyscriptc.restlower._pathlib import _buffer, _one
from pyscriptc.restlower._popen import _popen_new
from pyscriptc.restlower._queue import _queue_call, _queue_method
from pyscriptc.restlower._random import _random_call
from pyscriptc.restlower._selectors import _selector_method, _selectors_call
from pyscriptc.restlower._shlex import _shlex_call
from pyscriptc.restlower._signal import _signal_call
from pyscriptc.restlower._socket import _socket_call, _socket_method
from pyscriptc.restlower._statistics import _statistics_call
from pyscriptc.restlower._subprocess import _call as _sub_call
from pyscriptc.restlower._subprocess import _check_call as _sub_check_call
from pyscriptc.restlower._subprocess import _run as _sub_run
from pyscriptc.restlower._system import (
    _as_file_value,
    _atexit_register,
    _exit,
    _getenv,
    _getrefcount,
    _resource_files,
    _unicode_name,
)
from pyscriptc.restlower._textwrap import _textwrap_call
from pyscriptc.restlower._threading import _lock_method, _thread_method, _threading_call
from pyscriptc.restlower._time import _clock, _sleep, _strftime
from pyscriptc.restlower._tomllib import _tomllib_call
from pyscriptc.restlower._tui import _tui_call
from pyscriptc.restlower._urllib import _urllib_parse_wave, _urllib_request_call
from pyscriptc.restlower._uuid import _uuid5_call
from pyscriptc.restlower._yaml import _yaml_call
from pyscriptc.sigrec import Sig, sig_for, type_to_dict
from pyscriptc.stdmore import (
    CALL_FENCES,
    CLASS_METHODS,
    CTYPES,
    FOR_ONLY,
    OPERATORS,
    PATH_ATTRS,
    WITH_ONLY,
    fixed_spec,
    type_alias,
)

__all__ = [
    "_archive_method",
    "_email_method",
    "_hashlib_method",
    "_httpserver_method",
    "_lock_method",
    "_mk_iter",
    "_queue_method",
    "_selector_method",
    "_socket_method",
    "_thread_method",
    "_static_builtin_fold",
    "alias_name",
    "builtin_call",
    "method_spec",
    "path_attr",
    "rest_call",
]

# A registered handler takes the lowerer, the call, its span, the expected type
# and the attribute name, whatever subset of those it actually needs.
Handler = Callable[[Any, ast.Call, dict[str, Any], "dict[str, Any] | None", str], dict[str, Any]]

_DATETIME_ROWS = {
    "date": ("ps_date_ymd", "Date", 3, ["year", "month", "day"]),
    "datetime": (
        "ps_dt_new",
        "DateTime",
        3,
        ["year", "month", "day", "hour", "minute", "second", "microsecond"],
    ),
    "time": ("ps_tod_new", "Time", 0, ["hour", "minute", "second", "microsecond"]),
}


def _datetime_row(attr: str) -> Handler:
    symbol, cls, minimum, names = _DATETIME_ROWS[attr]
    return lambda lo, node, span, expect, _attr: _ints(lo, node, span, "datetime", attr, symbol, cls, minimum, names)


def _namedtuple_only(lo: Any, node: ast.Call, span: dict[str, Any], expect: Any, attr: str) -> dict[str, Any]:
    lo.fail(node, "PS2002", "collections.namedtuple is only lowered in a Name = namedtuple(...) assignment")
    raise AssertionError("unreachable")


# Consulted before the fence tables and before `fixed_spec`.
_EARLY: dict[tuple[str, str], Handler] = {
    # makedirs is the first keyword-default row: the generated handler of
    # lowering/os.toml binds exist_ok positionally or by keyword and
    # inlines the false default when the caller omits it.
    ("os", "makedirs"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    # shutil.rmtree binds ignore_errors through the generated row, the same
    # shape as makedirs: positional or keyword, the false default inlined.
    ("shutil", "rmtree"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    ("shutil", "copy"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    ("shutil", "copy2"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    ("shutil", "copyfile"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    ("shutil", "copytree"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    ("shutil", "move"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    ("shutil", "which"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    ("shutil", "get_terminal_size"): lambda lo, node, span, expect, attr: _shutil_call(lo, node, span, attr),
    # base64 is the first codec-wave migration: the generated handlers keep
    # the module-family symbol implicit so the typed IR does not move.
    ("base64", "b64encode"): lambda lo, node, span, expect, attr: _base64_call(lo, node, span, attr),
    ("base64", "standard_b64encode"): lambda lo, node, span, expect, attr: _base64_call(lo, node, span, attr),
    ("base64", "urlsafe_b64encode"): lambda lo, node, span, expect, attr: _base64_call(lo, node, span, attr),
    ("base64", "b64decode"): lambda lo, node, span, expect, attr: _base64_call(lo, node, span, attr),
    ("base64", "standard_b64decode"): lambda lo, node, span, expect, attr: _base64_call(lo, node, span, attr),
    ("base64", "urlsafe_b64decode"): lambda lo, node, span, expect, attr: _base64_call(lo, node, span, attr),
    # urllib.parse: the fixed positional rows and the fill rows are generated here.
    ("urllib.parse", "quote"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    ("urllib.parse", "quote_plus"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    ("urllib.parse", "unquote"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    ("urllib.parse", "unquote_plus"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    ("urllib.parse", "urlencode"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    ("urllib.parse", "parse_qs"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    ("urllib.parse", "urlsplit"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    ("urllib.parse", "urlparse"): lambda lo, node, span, expect, attr: _urllib_parse_call(lo, node, span, attr),
    # copy.copy is the first templated row: the generated handler dispatches
    # on the argument's type kind - identity for scalars, ps_copy_seq/map
    # per container. deepcopy stays handwritten in the module fallback.
    ("copy", "copy"): lambda lo, node, span, expect, attr: _gen_copy_call(lo, node, span, attr),
    ("logging", "getLogger"): lambda lo, node, span, expect, attr: _logging_call(lo, node, span, attr),
    ("logging", "debug"): lambda lo, node, span, expect, attr: _logging_call(lo, node, span, attr),
    ("logging", "info"): lambda lo, node, span, expect, attr: _logging_call(lo, node, span, attr),
    ("logging", "warning"): lambda lo, node, span, expect, attr: _logging_call(lo, node, span, attr),
    ("logging", "error"): lambda lo, node, span, expect, attr: _logging_call(lo, node, span, attr),
    ("logging", "critical"): lambda lo, node, span, expect, attr: _logging_call(lo, node, span, attr),
    ("sys", "stdout.write"): lambda lo, node, span, expect, attr: _sys_call(lo, node, span, attr),
    ("sys", "stderr.write"): lambda lo, node, span, expect, attr: _sys_call(lo, node, span, attr),
    ("sys", "stdin.readline"): lambda lo, node, span, expect, attr: _sys_call(lo, node, span, attr),
    ("sys", "stdout.flush"): lambda lo, node, span, expect, attr: _sys_call(lo, node, span, attr),
    ("sys", "stderr.flush"): lambda lo, node, span, expect, attr: _sys_call(lo, node, span, attr),
    ("sys", "exit"): lambda lo, node, span, expect, attr: _exit(lo, node, span),
    ("sys", "getrefcount"): lambda lo, node, span, expect, attr: _getrefcount(lo, node, span),
    ("importlib.resources", "as_file"): lambda lo, node, span, expect, attr: _as_file_value(lo, node, span),
    # 0-arg is the naive local datetime it always was; the tz form reads
    # the fixed offset into the datetime tzoff field (issue #1819).
    ("datetime", "datetime.now"): lambda lo, node, span, expect, attr: _now(lo, node, span),
    # The bare form is the naive local wall reading; the tz form renders
    # the instant in the fixed offset, keyword or positional (issue #1819 tail).
    ("datetime", "datetime.fromtimestamp"): lambda lo, node, span, expect, attr: _fromtimestamp(lo, node, span),
    ("datetime", "timezone"): lambda lo, node, span, expect, attr: _timezone_ctor(lo, node, span),
    # The 1-arg form returns the tagged `str | None`; the 2-arg form returns the default instead.
    ("os", "getenv"): lambda lo, node, span, expect, attr: _getenv(lo, node, span),
    ("time", "strftime"): lambda lo, node, span, expect, attr: _strftime(lo, node, span),
    ("tempfile", "NamedTemporaryFile"): lambda lo, node, span, expect, attr: _named_temp(lo, node, span),
    ("tempfile", "mkstemp"): lambda lo, node, span, expect, attr: _mkstemp(lo, node, span),
    ("functools", "partial"): lambda lo, node, span, expect, attr: lo._partial_callable(node, span),
    ("asyncio", "run"): _asyncio_run,
    ("asyncio", "get_running_loop"): _asyncio_get_running_loop,
    ("asyncio", "run_coroutine_threadsafe"): _run_coroutine_threadsafe,
    ("asyncio", "sleep"): _asyncio_sleep,
    ("asyncio", "gather"): _asyncio_gather,
    ("asyncio", "create_task"): _asyncio_create_task,
    ("asyncio", "wait_for"): _asyncio_wait_for,
    ("asyncio", "timeout"): _asyncio_timeout,
    ("asyncio", "timeout_at"): _asyncio_timeout,
    ("asyncio", "open_connection"): _open_connection,
    ("asyncio", "start_server"): _start_server,
    ("asyncio", "to_thread"): _to_thread,
    ("asyncio", "create_subprocess_exec"): _create_subprocess_exec,
    ("asyncio", "Lock"): _prim_call,
    ("asyncio", "Event"): _prim_call,
    ("asyncio", "Semaphore"): _prim_call,
    ("asyncio", "Queue"): _prim_call,
    ("asyncio", "TaskGroup"): _prim_call,
    ("secrets", "token_hex"): lambda lo, node, span, expect, attr: _secrets_call(lo, node, span, attr),
    ("secrets", "token_urlsafe"): lambda lo, node, span, expect, attr: _secrets_call(lo, node, span, attr),
    ("secrets", "token_bytes"): lambda lo, node, span, expect, attr: _secrets_call(lo, node, span, attr),
    ("secrets", "randbelow"): lambda lo, node, span, expect, attr: _secrets_call(lo, node, span, attr),
    ("shlex", "split"): lambda lo, node, span, expect, attr: _shlex_call(lo, node, span, attr),
    ("shlex", "quote"): lambda lo, node, span, expect, attr: _shlex_call(lo, node, span, attr),
    ("shlex", "join"): lambda lo, node, span, expect, attr: _shlex_call(lo, node, span, attr),
    ("posixpath", "basename"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "dirname"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "normpath"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "normcase"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "isabs"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "abspath"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "exists"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "isfile"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "isdir"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "expanduser"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "expandvars"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "realpath"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "getmtime"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "getsize"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "getatime"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("posixpath", "islink"): lambda lo, node, span, expect, attr: _posixpath_call(lo, node, span, attr),
    ("tarfile", "is_tarfile"): lambda lo, node, span, expect, attr: _tarfile_call(lo, node, span, attr),
    ("tempfile", "gettempdir"): lambda lo, node, span, expect, attr: _tempfile_call(lo, node, span, attr),
    ("tempfile", "gettempprefix"): lambda lo, node, span, expect, attr: _tempfile_call(lo, node, span, attr),
    ("tempfile", "mkdtemp"): lambda lo, node, span, expect, attr: _tempfile_call(lo, node, span, attr),
    ("textwrap", "dedent"): lambda lo, node, span, expect, attr: _gen_textwrap_call(lo, node, span, attr),
    ("textwrap", "indent"): lambda lo, node, span, expect, attr: _gen_textwrap_call(lo, node, span, attr),
    ("time", "time"): lambda lo, node, span, expect, attr: _time_call(lo, node, span, attr),
    ("time", "monotonic"): lambda lo, node, span, expect, attr: _time_call(lo, node, span, attr),
    ("time", "perf_counter"): lambda lo, node, span, expect, attr: _time_call(lo, node, span, attr),
    ("time", "process_time"): lambda lo, node, span, expect, attr: _time_call(lo, node, span, attr),
    ("time", "mktime"): lambda lo, node, span, expect, attr: _time_call(lo, node, span, attr),
    ("unicodedata", "bidirectional"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "category"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "combining"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "decimal"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "decomposition"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "digit"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "east_asian_width"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "is_normalized"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "lookup"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "mirrored"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "normalize"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("unicodedata", "numeric"): lambda lo, node, span, expect, attr: _unicodedata_call(lo, node, span, attr),
    ("calendar", "isleap"): lambda lo, node, span, expect, attr: _calendar_call(lo, node, span, attr),
    ("calendar", "leapdays"): lambda lo, node, span, expect, attr: _calendar_call(lo, node, span, attr),
    ("calendar", "weekday"): lambda lo, node, span, expect, attr: _calendar_call(lo, node, span, attr),
    ("fnmatch", "fnmatch"): lambda lo, node, span, expect, attr: _fnmatch_call(lo, node, span, attr),
    ("fnmatch", "filter"): lambda lo, node, span, expect, attr: _fnmatch_call(lo, node, span, attr),
    ("hashlib", "md5"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha1"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha256"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha384"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha512"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "blake2b"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "blake2s"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha3_224"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha3_256"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha3_384"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("hashlib", "sha3_512"): lambda lo, node, span, expect, attr: _gen_hashlib_call(lo, node, span, attr),
    ("html", "unescape"): lambda lo, node, span, expect, attr: _html_call(lo, node, span, attr),
    ("platform", "machine"): lambda lo, node, span, expect, attr: _platform_call(lo, node, span, attr),
    ("platform", "platform"): lambda lo, node, span, expect, attr: _platform_call(lo, node, span, attr),
    ("platform", "python_version"): lambda lo, node, span, expect, attr: _platform_call(lo, node, span, attr),
    ("platform", "system"): lambda lo, node, span, expect, attr: _platform_call(lo, node, span, attr),
    ("stat", "S_ISREG"): lambda lo, node, span, expect, attr: _stat_call(lo, node, span, attr),
    ("stat", "S_ISDIR"): lambda lo, node, span, expect, attr: _stat_call(lo, node, span, attr),
    ("stat", "S_ISLNK"): lambda lo, node, span, expect, attr: _stat_call(lo, node, span, attr),
    ("os", "getcwd"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "getpid"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "fspath"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "readlink"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "access"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "chmod"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "kill"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "killpg"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "rename"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "symlink"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "replace"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "remove"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "unlink"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "chdir"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "mkdir"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "rmdir"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "removedirs"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "utime"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "close"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "write"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "system"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "listdir"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "stat"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "fstat"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("os", "lstat"): lambda lo, node, span, expect, attr: _os_call(lo, node, span, attr),
    ("subprocess", "check_output"): lambda lo, node, span, expect, attr: _gen_subprocess_call(lo, node, span, attr),
    ("inspect", "cleandoc"): lambda lo, node, span, expect, attr: _gen_inspect_call(lo, node, span, attr),
    ("socket", "gethostname"): lambda lo, node, span, expect, attr: _gen_socket_call(lo, node, span, attr),
    ("threading", "active_count"): lambda lo, node, span, expect, attr: _gen_threading_call(lo, node, span, attr),
    ("warnings", "warn"): lambda lo, node, span, expect, attr: _warnings_call(lo, node, span, attr),
    ("zipfile", "is_zipfile"): lambda lo, node, span, expect, attr: _zipfile_call(lo, node, span, attr),
}

# Whole-module handlers, consulted before `fixed_spec`.
_MODULES_BEFORE_SPEC: dict[str, Handler] = {
    "itertools": lambda lo, node, span, expect, attr: _itertools(lo, node, span, attr),
    "threading": lambda lo, node, span, expect, attr: _threading_call(lo, node, span, attr),
    "queue": lambda lo, node, span, expect, attr: _queue_call(lo, node, span, expect, attr),
    "selectors": lambda lo, node, span, expect, attr: _selectors_call(lo, node, span, expect, attr),
    "hashlib": lambda lo, node, span, expect, attr: _hashlib_call(lo, node, span, attr),
    # The closed signal subset is constants only: every call is a
    # handler-registration form, and the handler names the boundary (#1244).
    "signal": lambda lo, node, span, expect, attr: _signal_call(lo, node, span, attr),
}

# Whole-module handlers, consulted after `fixed_spec`.
_MODULES_AFTER_SPEC: dict[str, Handler] = {
    # The socket subset (#1270): the generated gethostname row answers first,
    # and the TCP surface answers the rest.
    "inspect": lambda lo, node, span, expect, attr: _inspect_call(lo, node, span, expect, attr),
    "socket": lambda lo, node, span, expect, attr: _socket_call(lo, node, span, expect, attr),
    # The http.server handler subset (issue #1270): the server class and
    # the handler base bind as classes, the rest of the module is refused.
    "http.server": lambda lo, node, span, expect, attr: _httpserver_call(lo, node, span, expect, attr),
    "random": lambda lo, node, span, expect, attr: _random_call(lo, node, span, attr),
    "csv": lambda lo, node, span, expect, attr: _csv_call(lo, node, span, attr),
    "statistics": lambda lo, node, span, expect, attr: _statistics_call(lo, node, span, attr),
    "heapq": lambda lo, node, span, expect, attr: _heapq_call(lo, node, span, expect, attr),
    "textwrap": lambda lo, node, span, expect, attr: _textwrap_call(lo, node, span, attr),
    "copy": lambda lo, node, span, expect, attr: _copy_call(lo, node, span, attr),
    "tomllib": lambda lo, node, span, expect, attr: _tomllib_call(lo, node, span, expect, attr),
    "dotenv": lambda lo, node, span, expect, attr: _dotenv_call(lo, node, span, expect, attr),
    "_tui": lambda lo, node, span, expect, attr: _tui_call(lo, node, span, expect, attr),
    "email": lambda lo, node, span, expect, attr: _email_call(lo, node, span, attr),
    "yaml": lambda lo, node, span, expect, attr: _yaml_call(lo, node, span, expect, attr),
    "urllib.request": lambda lo, node, span, expect, attr: _urllib_request_call(lo, node, span, expect, attr),
    "urllib.parse": lambda lo, node, span, expect, attr: _urllib_parse_wave(lo, node, span, expect, attr),
    "jwt": lambda lo, node, span, expect, attr: _jwt_call(lo, node, span, expect, attr),
    "orjson": lambda lo, node, span, expect, attr: _orjson_call(lo, node, span, expect, attr),
    "pyscriptc_ndarray": lambda lo, node, span, expect, attr: _ndarray_call(lo, node, span, expect, attr),
}

# Per-attribute handlers that run before keyword arguments are rejected.
_BEFORE_KEYWORDS: dict[tuple[str, str], Handler] = {
    **{("datetime", attr): _datetime_row(attr) for attr in _DATETIME_ROWS},
    # The constructor itself carries the optional tzinfo past the generic
    # row: the aware form composes the naive construction with the
    # replace-tz ABI row (issue #1819 tail).
    ("datetime", "datetime"): lambda lo, node, span, expect, attr: _datetime_ctor(lo, node, span),
    ("datetime", "timedelta"): lambda lo, node, span, expect, attr: _timedelta(lo, node, span),
    ("tarfile", "open"): _tarfile_open,
    ("tarfile", "TarFile"): _tarfile_open,
    ("zipfile", "ZipFile"): _zipfile_open,
    ("collections", "OrderedDict"): lambda lo, node, span, expect, attr: _ordered(lo, node, span, expect),
    ("collections", "Counter"): lambda lo, node, span, expect, attr: _counter(lo, node, span, expect),
    ("collections", "defaultdict"): lambda lo, node, span, expect, attr: _defaultdict(lo, node, span, expect),
    ("collections", "namedtuple"): _namedtuple_only,
    # The dataclass field marker (issue #1279): the keyword carries the
    # per-instance default, so the handler runs before the keyword
    # rejection.
    ("dataclasses", "field"): _dataclass_field,
    # replace(obj, **changes) reads its keywords as the change set, so it
    # answers before the keyword rejection like field does.
    ("dataclasses", "replace"): _dataclass_replace,
    ("dataclasses", "fields"): _dataclass_fields,
    ("dataclasses", "asdict"): _dataclass_asdict,
    ("subprocess", "run"): lambda lo, node, span, expect, attr: _sub_run(lo, node, span),
    ("subprocess", "call"): lambda lo, node, span, expect, attr: _sub_call(lo, node, span),
    ("subprocess", "check_call"): lambda lo, node, span, expect, attr: _sub_check_call(lo, node, span),
    # The sync child handle (issue #1345): the constructor takes the argv
    # list and the pipe keywords, so it answers before the keyword
    # rejection.
    ("subprocess", "Popen"): lambda lo, node, span, expect, attr: _popen_new(lo, node, span),
    ("argparse", "ArgumentParser"): lambda lo, node, span, expect, attr: _parser(lo, node, span),
}

# Per-attribute handlers that run after keyword arguments are rejected.
_AFTER_KEYWORDS: dict[tuple[str, str], Handler] = {
    **{
        ("operator", attr): (lambda lo, node, span, expect, name: _operator(lo, node, span, name)) for attr in OPERATORS
    },
    ("bisect", "bisect_left"): lambda lo, node, span, expect, attr: _bisect(lo, node, span, attr),
    ("bisect", "bisect_right"): lambda lo, node, span, expect, attr: _bisect(lo, node, span, attr),
    ("bisect", "insort"): lambda lo, node, span, expect, attr: _bisect(lo, node, span, attr),
    ("bisect", "insort_left"): lambda lo, node, span, expect, attr: _bisect(lo, node, span, attr),
    ("bisect", "insort_right"): lambda lo, node, span, expect, attr: _bisect(lo, node, span, attr),
    ("time", "sleep"): lambda lo, node, span, expect, attr: _sleep(lo, node, span),
    ("time", "gmtime"): lambda lo, node, span, expect, attr: _clock(lo, node, span, attr),
    ("time", "localtime"): lambda lo, node, span, expect, attr: _clock(lo, node, span, attr),
    ("collections", "deque"): lambda lo, node, span, expect, attr: _deque(lo, node, span, expect),
    ("functools", "reduce"): lambda lo, node, span, expect, attr: _reduce(lo, node, span),
    ("posixpath", "join"): lambda lo, node, span, expect, attr: _join(lo, node, span),
    ("posixpath", "relpath"): lambda lo, node, span, expect, attr: _relpath(lo, node, span),
    ("posixpath", "commonpath"): lambda lo, node, span, expect, attr: _commonpath(lo, node, span),
    ("posixpath", "split"): lambda lo, node, span, expect, attr: _split(lo, node, span),
    ("posixpath", "splitext"): lambda lo, node, span, expect, attr: _splitext(lo, node, span),
    ("posixpath", "splitdrive"): lambda lo, node, span, expect, attr: _splitdrive(lo, node, span),
    ("os", "open"): lambda lo, node, span, expect, attr: _os_open(lo, node, span),
    ("os", "read"): lambda lo, node, span, expect, attr: _os_read(lo, node, span),
    ("os", "walk"): lambda lo, node, span, expect, attr: _walk(lo, node, span),
    ("os", "pipe"): lambda lo, node, span, expect, attr: _os_pipe(lo, node, span),
    ("os", "dup"): lambda lo, node, span, expect, attr: _os_dup(lo, node, span),
    ("os", "dup2"): lambda lo, node, span, expect, attr: _os_dup2(lo, node, span),
    ("pathlib", "Path"): lambda lo, node, span, expect, attr: _one(
        lo, node, span, "pathlib", "Path", "ps_path_new", {"kind": "str"}, {"kind": "class", "name": "Path"}
    ),
    ("io", "StringIO"): lambda lo, node, span, expect, attr: _buffer(
        lo, node, span, "io", "StringIO", "ps_io_string", "str", "TextIO"
    ),
    ("io", "BytesIO"): lambda lo, node, span, expect, attr: _buffer(
        lo, node, span, "io", "BytesIO", "ps_io_bytes", "bytes", "BytesIO"
    ),
    ("ctypes", "sizeof"): lambda lo, node, span, expect, attr: _sizeof(lo, node, span),
    ("hmac", "digest"): lambda lo, node, span, expect, attr: _hmac(lo, node, span, attr),
    ("hmac", "new"): lambda lo, node, span, expect, attr: _hmac(lo, node, span, attr),
    ("hmac", "compare_digest"): lambda lo, node, span, expect, attr: _hmac_compare(lo, node, span),
    ("unicodedata", "name"): lambda lo, node, span, expect, attr: _unicode_name(lo, node, span),
    ("importlib.resources", "files"): lambda lo, node, span, expect, attr: _resource_files(lo, node, span),
    ("atexit", "register"): lambda lo, node, span, expect, attr: _atexit_register(lo, node, span),
    ("datetime", "date.fromisoformat"): lambda lo, node, span, expect, attr: _gen_datetime_call(lo, node, span, attr),
    ("datetime", "date.fromordinal"): lambda lo, node, span, expect, attr: _gen_datetime_call(lo, node, span, attr),
    ("datetime", "date.fromtimestamp"): lambda lo, node, span, expect, attr: _gen_datetime_call(lo, node, span, attr),
    ("datetime", "datetime.combine"): lambda lo, node, span, expect, attr: _gen_datetime_call(lo, node, span, attr),
    ("datetime", "date.today"): lambda lo, node, span, expect, attr: _gen_datetime_call(lo, node, span, attr),
    ("datetime", "datetime.fromisoformat"): lambda lo, node, span, expect, attr: _gen_datetime_call(
        lo, node, span, attr
    ),
    ("datetime", "datetime.strptime"): lambda lo, node, span, expect, attr: _gen_datetime_call(lo, node, span, attr),
    ("datetime", "datetime.utcnow"): lambda lo, node, span, expect, attr: _gen_datetime_call(lo, node, span, attr),
    ("pathlib", "Path.cwd"): lambda lo, node, span, expect, attr: _gen_pathlib_call(lo, node, span, attr),
    ("pathlib", "Path.home"): lambda lo, node, span, expect, attr: _gen_pathlib_call(lo, node, span, attr),
    ("uuid", "uuid1"): lambda lo, node, span, expect, attr: _gen_uuid_call(lo, node, span, attr),
    ("uuid", "uuid4"): lambda lo, node, span, expect, attr: _gen_uuid_call(lo, node, span, attr),
    ("uuid", "uuid5"): lambda lo, node, span, expect, attr: _uuid5_call(lo, node, span),
    ("uuid", "UUID"): lambda lo, node, span, expect, attr: _gen_uuid_call(lo, node, span, attr),
    ("binascii", "unhexlify"): lambda lo, node, span, expect, attr: _binascii_call(lo, node, span, attr),
    ("binascii", "hexlify"): lambda lo, node, span, expect, attr: _binascii_call(lo, node, span, attr),
}


def rest_call(
    lo: Any,
    node: ast.Call,
    span: dict[str, Any],
    module: str,
    attr: str,
    expect: dict[str, Any] | None,
) -> dict[str, Any]:
    key = (module, attr)
    handler = _EARLY.get(key)
    if handler is not None:
        return handler(lo, node, span, expect, attr)
    message = CALL_FENCES.get(key)
    if message:
        lo.fail(node, "PS2001", message)
    if key in FOR_ONLY:
        lo.fail(node, "PS2002", f"{module}.{attr} is only lowered as the iterator of a for")
    if key in WITH_ONLY:
        lo.fail(node, "PS2002", f"{module}.{attr} is only lowered as a with context")
    if module == "ctypes" and attr in CTYPES:
        lo.fail(node, "PS2001", f"ctypes.{attr} is not callable in this subset")
    handler = _MODULES_BEFORE_SPEC.get(module)
    if handler is not None:
        return handler(lo, node, span, expect, attr)
    spec = fixed_spec(module, attr)
    if spec is not None:
        return lo._fixed_call(node, span, module, attr, spec)
    handler = _MODULES_AFTER_SPEC.get(module)
    if handler is not None:
        return handler(lo, node, span, expect, attr)
    handler = _BEFORE_KEYWORDS.get(key)
    if handler is not None:
        return handler(lo, node, span, expect, attr)
    lo._reject_keywords(node)
    handler = _AFTER_KEYWORDS.get(key)
    if handler is not None:
        return handler(lo, node, span, expect, attr)
    note = inspect_note(attr) if module == "inspect" else None
    if note is not None:
        lo.fail(node, "PS2001", note)
    lo.fail(node, "PS2001", f"{module}.{attr} is not in the lowered subset of {module}")
    raise AssertionError("unreachable")


BuiltinHandler = Callable[[Any, ast.Call, dict[str, Any], str], "dict[str, Any] | None"]

# Builtins whose keyword arguments are rejected before the handler runs.
_NO_KEYWORDS = frozenset({"isinstance", "getattr", "hasattr", "abs", "ord", "chr", "round"})

_BUILTINS: dict[str, BuiltinHandler] = {
    "open": lambda lo, node, span, name: _open(lo, node, span),
    "print": lambda lo, node, span, name: _print(lo, node, span),
    "input": lambda lo, node, span, name: _input(lo, node, span),
    "isinstance": lambda lo, node, span, name: _isinstance(lo, node, span),
    "getattr": lambda lo, node, span, name: _getattr(lo, node, span),
    "hasattr": lambda lo, node, span, name: _hasattr(lo, node, span),
    "abs": lambda lo, node, span, name: _abs(lo, node, span),
    "min": _minmax,
    "max": _minmax,
    "sum": lambda lo, node, span, name: _sum(lo, node, span),
    "sorted": lambda lo, node, span, name: _sorted(lo, node, span),
    "divmod": lambda lo, node, span, name: _divmod(lo, node, span),
    "hex": _base_repr,
    "oct": _base_repr,
    "bin": _base_repr,
    "pow": lambda lo, node, span, name: _pow_call(lo, node, span),
    "repr": lambda lo, node, span, name: _repr(lo, node, span),
    "type": lambda lo, node, span, name: _type_call(lo, node, span),
    "ord": lambda lo, node, span, name: _ord(lo, node, span),
    "chr": lambda lo, node, span, name: _chr(lo, node, span),
    "round": lambda lo, node, span, name: _round(lo, node, span),
    "iter": lambda lo, node, span, name: _iter(lo, node, span),
    "next": lambda lo, node, span, name: _next(lo, node, span),
    "map": lambda lo, node, span, name: _map(lo, node, span),
    "filter": lambda lo, node, span, name: _filter(lo, node, span),
    "reversed": lambda lo, node, span, name: _reversed(lo, node, span),
    "range": lambda lo, node, span, name: _range_value(lo, node, span),
    "enumerate": lambda lo, node, span, name: _enumerate_value(lo, node, span),
    "zip": lambda lo, node, span, name: _zip_value(lo, node, span),
    "eval": lambda lo, node, span, name: _eval_fold(lo, node, span),
    "hash": lambda lo, node, span, name: _hash_fold(lo, node, span),
}


def builtin_call(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any] | None:
    assert isinstance(node.func, ast.Name)
    name = node.func.id
    handler = _BUILTINS.get(name)
    if handler is None:
        return None
    if node.keywords and name in _NO_KEYWORDS:
        lo._reject_keywords(node)
    return handler(lo, node, span, name)


def method_spec(class_name: str, name: str) -> dict[str, Any] | None:
    """The dict row of a synthetic class method, `sig_for`-cached.

    `CLASS_METHODS` rows are the `Sig` records of the typing-hygiene slice
    where they have been named and plain dicts where they have not (the
    deque rows carry an `elem` placeholder no record can express yet); the
    lowerer reads the dict shape, so this accessor is the boundary.
    """

    row = CLASS_METHODS.get(class_name, {}).get(name)
    if row is None:
        return None
    return sig_for(row) if isinstance(row, Sig) else row


def path_attr(name: str) -> tuple[dict[str, Any], str] | None:
    """The dict row of a Path property, the record-to-dict boundary.

    `PATH_ATTRS` stores the `T` records of the typing-hygiene slice; the
    lowerer reads the `{kind, ...}` dict shape.
    """

    found = PATH_ATTRS.get(name)
    if found is None:
        return None
    typ, symbol = found
    return (type_to_dict(typ), symbol)


def alias_name(module: str, member: str) -> str | None:
    found = type_alias(module, member)
    if found is not None:
        return found
    # The submodule spelling of a class the parent module lowers
    # (`email.message.Message` names the EmailMessage the `email` table
    # holds): the dotted member keeps its path, the leaf answers the alias.
    head, _, tail = member.rpartition(".")
    return type_alias(module, tail) if head else None
