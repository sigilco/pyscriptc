"""Closed surface for the rest of the stdlib queue, paths, io, and the island.

Names that are not listed stay fences. Constants are read from the lowering
interpreter so a baked `sys.platform` matches the CPython oracle on this host,
except `sys.version`: the version string describes the target the program
claims to be, not the machine that compiled it, so a 3.11-3.15 tool host
bakes the target's answer.
"""

from __future__ import annotations

import socket
import ssl
import stat
import sys
from typing import Any

from pyscriptc.builtins import RESERVED_EXCEPTIONS
from pyscriptc.sigrec import Sig, T, sig, sig_for, t_class, t_dict, t_leaf, t_list, type_to_dict
from pyscriptc.tacc import tacc, tset

_I: T = t_leaf("int")
_F: T = t_leaf("float")
_B: T = t_leaf("bool")
_S: T = t_leaf("str")
_BY: T = t_leaf("bytes")
_N: T = t_leaf("none")
_LS: T = t_list(_S)
_LS_VARTUPLE: T = t_list(_S, vartuple=True)
_LLS: T = t_list(_LS)
_DATE: T = t_class("Date")
_DT: T = t_class("DateTime")
_TOD: T = t_class("Time")
_TZ: T = t_class("TimeZone")
_DELTA: T = t_class("TimeDelta")
_STM: T = t_class("StructTime")
_PATH: T = t_class("Path")
_STAT: T = t_class("Stat")
_TEXT: T = t_class("TextIO")
_BIN: T = t_class("BytesIO")
_STR_LIST: T = t_list(_S)
_DSS: T = t_dict(_S, _S)
_LDSS: T = t_list(_DSS)


def _plain_fields(*names: str) -> list[tuple[str, T]]:
    """`(name, int)` rows: most synthetic classes are flat int records."""
    return [(name, _I) for name in names]


_MISSING: Any = object()


def _host_attr(owner: Any, name: str) -> Any:
    """`getattr(owner, name)`, or `_MISSING` when this host does not define it.

    Many surface names are platform specific: EADV, CLONE_* and AF_CAN are Linux
    only, and pathlib re-exports errno names on Linux but not on macOS. CPython
    raises AttributeError for an absent name, so the table leaves it out instead
    of failing the import on hosts that lack it.
    """
    return getattr(owner, name, _MISSING)


_ERRNO = (
    "EACCES",
    "EAGAIN",
    "EBUSY",
    "ECHILD",
    "EEXIST",
    "EINTR",
    "EINVAL",
    "EIO",
    "EISDIR",
    "ENOENT",
    "ENOSPC",
    "ENOTDIR",
    "ENOTEMPTY",
    "ENOTTY",
    "EPERM",
    "EPIPE",
    "EROFS",
    "ESRCH",
    "EWOULDBLOCK",
    "EXDEV",
)


# Harness probes whose body is `return module.NAME`, whose CPython value is an
# int that fits in signed 64-bit, on a module the 043 snapshot already marks
# lowered. Values are read from this interpreter in `_load_constants`.
_INT_SURFACE: dict[str, tuple[str, ...]] = {
    "selectors": ("EVENT_READ", "EVENT_WRITE"),
    # The asyncio subprocess capture constants (issue #1266): PIPE is -1,
    # the value CPython uses, and the runtime's pipe mask reads it whole.
    "asyncio.subprocess": ("PIPE",),
    # The POSIX signal constants the watchdog surface carries (issue #1244).
    # Values are read from the host interpreter; they are the kernel numbers,
    # so the CPython 3.14 oracle and the binary agree on every platform.
    # The two dispositions join them for issue #1347: `SIG_DFL` is 0 and
    # `SIG_IGN` is 1, the values CPython's `Handlers` enum spells, and the
    # `signal.signal` lowering reads the spelling so the disposition does not
    # collide with the `SIGHUP` number.
    "signal": (
        "SIGKILL",
        "SIGTERM",
        "SIGINT",
        "SIGCONT",
        "SIGUSR1",
        "SIGUSR2",
        "SIG_DFL",
        "SIG_IGN",
    ),
    "calendar": (
        "MONDAY",
        "TUESDAY",
        "WEDNESDAY",
        "THURSDAY",
        "FRIDAY",
        "SATURDAY",
        "SUNDAY",
    ),
    "zipfile": (
        "ZIP_STORED",
        "ZIP_DEFLATED",
        "ZIP_BZIP2",
        "ZIP_LZMA",
    ),
    "base64": (
        "MAXBINSIZE",
        "MAXLINESIZE",
    ),
    "csv": (
        "QUOTE_ALL",
        "QUOTE_MINIMAL",
        "QUOTE_NONE",
        "QUOTE_NONNUMERIC",
        "QUOTE_NOTNULL",
        "QUOTE_STRINGS",
    ),
    "ctypes": (
        "DEFAULT_MODE",
        "RTLD_GLOBAL",
        "RTLD_LOCAL",
        "SIZEOF_TIME_T",
    ),
    "datetime": (
        "MAXYEAR",
        "MINYEAR",
    ),
    "errno": (
        "E2BIG",
        "EADDRINUSE",
        "EADDRNOTAVAIL",
        "EADV",
        "EAFNOSUPPORT",
        "EALREADY",
        "EBADE",
        "EBADF",
        "EBADFD",
        "EBADMSG",
        "EBADR",
        "EBADRQC",
        "EBADSLT",
        "EBFONT",
        "ECANCELED",
        "ECHRNG",
        "ECOMM",
        "ECONNABORTED",
        "ECONNREFUSED",
        "ECONNRESET",
        "EDEADLK",
        "EDEADLOCK",
        "EDESTADDRREQ",
        "EDOM",
        "EDOTDOT",
        "EDQUOT",
        "EFAULT",
        "EFBIG",
        "EHOSTDOWN",
        "EHOSTUNREACH",
        "EHWPOISON",
        "EIDRM",
        "EILSEQ",
        "EINPROGRESS",
        "EISCONN",
        "EISNAM",
        "EKEYEXPIRED",
        "EKEYREJECTED",
        "EKEYREVOKED",
        "EL2HLT",
        "EL2NSYNC",
        "EL3HLT",
        "EL3RST",
        "ELIBACC",
        "ELIBBAD",
        "ELIBEXEC",
        "ELIBMAX",
        "ELIBSCN",
        "ELNRNG",
        "ELOOP",
        "EMEDIUMTYPE",
        "EMFILE",
        "EMLINK",
        "EMSGSIZE",
        "EMULTIHOP",
        "ENAMETOOLONG",
        "ENAVAIL",
        "ENETDOWN",
        "ENETRESET",
        "ENETUNREACH",
        "ENFILE",
        "ENOANO",
        "ENOBUFS",
        "ENOCSI",
        "ENODATA",
        "ENODEV",
        "ENOEXEC",
        "ENOKEY",
        "ENOLCK",
        "ENOLINK",
        "ENOMEDIUM",
        "ENOMEM",
        "ENOMSG",
        "ENONET",
        "ENOPKG",
        "ENOPROTOOPT",
        "ENOSR",
        "ENOSTR",
        "ENOSYS",
        "ENOTBLK",
        "ENOTCONN",
        "ENOTNAM",
        "ENOTRECOVERABLE",
        "ENOTSOCK",
        "ENOTSUP",
        "ENOTUNIQ",
        "ENXIO",
        "EOPNOTSUPP",
        "EOVERFLOW",
        "EOWNERDEAD",
        "EPFNOSUPPORT",
        "EPROTO",
        "EPROTONOSUPPORT",
        "EPROTOTYPE",
        "ERANGE",
        "EREMCHG",
        "EREMOTE",
        "EREMOTEIO",
        "ERESTART",
        "ERFKILL",
        "ESHUTDOWN",
        "ESOCKTNOSUPPORT",
        "ESPIPE",
        "ESRMNT",
        "ESTALE",
        "ESTRPIPE",
        "ETIME",
        "ETIMEDOUT",
        "ETOOMANYREFS",
        "ETXTBSY",
        "EUCLEAN",
        "EUNATCH",
        "EUSERS",
        "EXFULL",
    ),
    "inspect": (
        "CO_ASYNC_GENERATOR",
        "CO_COROUTINE",
        "CO_GENERATOR",
        "CO_HAS_DOCSTRING",
        "CO_ITERABLE_COROUTINE",
        "CO_METHOD",
        "CO_NESTED",
        "CO_NEWLOCALS",
        "CO_NOFREE",
        "CO_OPTIMIZED",
        "CO_VARARGS",
        "CO_VARKEYWORDS",
        "TPFLAGS_IS_ABSTRACT",
    ),
    "io": (
        "DEFAULT_BUFFER_SIZE",
        "SEEK_CUR",
        "SEEK_END",
        "SEEK_SET",
    ),
    "logging": (
        "CRITICAL",
        "DEBUG",
        "ERROR",
        "FATAL",
        "INFO",
        "NOTSET",
        "WARN",
        "WARNING",
    ),
    "os": (
        "CLD_CONTINUED",
        "CLD_DUMPED",
        "CLD_EXITED",
        "CLD_KILLED",
        "CLD_STOPPED",
        "CLD_TRAPPED",
        "CLONE_FILES",
        "CLONE_FS",
        "CLONE_NEWCGROUP",
        "CLONE_NEWIPC",
        "CLONE_NEWNET",
        "CLONE_NEWNS",
        "CLONE_NEWPID",
        "CLONE_NEWTIME",
        "CLONE_NEWUSER",
        "CLONE_NEWUTS",
        "CLONE_SIGHAND",
        "CLONE_SYSVSEM",
        "CLONE_THREAD",
        "CLONE_VM",
        "EFD_CLOEXEC",
        "EFD_NONBLOCK",
        "EFD_SEMAPHORE",
        "EX_CANTCREAT",
        "EX_CONFIG",
        "EX_DATAERR",
        "EX_IOERR",
        "EX_NOHOST",
        "EX_NOINPUT",
        "EX_NOPERM",
        "EX_NOUSER",
        "EX_OK",
        "EX_OSERR",
        "EX_OSFILE",
        "EX_PROTOCOL",
        "EX_SOFTWARE",
        "EX_TEMPFAIL",
        "EX_UNAVAILABLE",
        "EX_USAGE",
        "F_LOCK",
        "F_OK",
        "F_TEST",
        "F_TLOCK",
        "F_ULOCK",
        "GRND_NONBLOCK",
        "GRND_RANDOM",
        "MFD_ALLOW_SEALING",
        "MFD_CLOEXEC",
        "MFD_HUGETLB",
        "MFD_HUGE_16GB",
        "MFD_HUGE_16MB",
        "MFD_HUGE_1GB",
        "MFD_HUGE_1MB",
        "MFD_HUGE_256MB",
        "MFD_HUGE_2GB",
        "MFD_HUGE_2MB",
        "MFD_HUGE_32MB",
        "MFD_HUGE_512KB",
        "MFD_HUGE_512MB",
        "MFD_HUGE_64KB",
        "MFD_HUGE_8MB",
        "MFD_HUGE_MASK",
        "MFD_HUGE_SHIFT",
        "NGROUPS_MAX",
        "O_ACCMODE",
        "O_APPEND",
        "O_ASYNC",
        "O_CLOEXEC",
        "O_CREAT",
        "O_DIRECT",
        "O_DIRECTORY",
        "O_DSYNC",
        "O_EXCL",
        "O_FSYNC",
        "O_LARGEFILE",
        "O_NDELAY",
        "O_NOATIME",
        "O_NOCTTY",
        "O_NOFOLLOW",
        "O_NONBLOCK",
        "O_PATH",
        "O_RDONLY",
        "O_RDWR",
        "O_RSYNC",
        "O_SYNC",
        "O_TMPFILE",
        "O_TRUNC",
        "O_WRONLY",
        "POSIX_FADV_DONTNEED",
        "POSIX_FADV_NOREUSE",
        "POSIX_FADV_NORMAL",
        "POSIX_FADV_RANDOM",
        "POSIX_FADV_SEQUENTIAL",
        "POSIX_FADV_WILLNEED",
        "POSIX_SPAWN_CLOSE",
        "POSIX_SPAWN_DUP2",
        "POSIX_SPAWN_OPEN",
        "PRIO_PGRP",
        "PRIO_PROCESS",
        "PRIO_USER",
        "P_ALL",
        "P_NOWAIT",
        "P_NOWAITO",
        "P_PGID",
        "P_PID",
        "P_PIDFD",
        "P_WAIT",
        "RTLD_DEEPBIND",
        "RTLD_GLOBAL",
        "RTLD_LAZY",
        "RTLD_LOCAL",
        "RTLD_NODELETE",
        "RTLD_NOLOAD",
        "RTLD_NOW",
        "R_OK",
        "SCHED_BATCH",
        "SCHED_DEADLINE",
        "SCHED_FIFO",
        "SCHED_IDLE",
        "SCHED_NORMAL",
        "SCHED_OTHER",
        "SCHED_RESET_ON_FORK",
        "SCHED_RR",
        "SEEK_CUR",
        "SEEK_DATA",
        "SEEK_END",
        "SEEK_HOLE",
        "SEEK_SET",
        "SPLICE_F_MORE",
        "SPLICE_F_MOVE",
        "SPLICE_F_NONBLOCK",
        "ST_APPEND",
        "ST_MANDLOCK",
        "ST_NOATIME",
        "ST_NODEV",
        "ST_NODIRATIME",
        "ST_NOEXEC",
        "ST_NOSUID",
        "ST_RDONLY",
        "ST_RELATIME",
        "ST_SYNCHRONOUS",
        "ST_WRITE",
        "TFD_CLOEXEC",
        "TFD_NONBLOCK",
        "TFD_TIMER_ABSTIME",
        "TMP_MAX",
        "WCONTINUED",
        "WEXITED",
        "WNOHANG",
        "WNOWAIT",
        "WSTOPPED",
        "WUNTRACED",
        "W_OK",
        "XATTR_CREATE",
        "XATTR_REPLACE",
        "XATTR_SIZE_MAX",
        "X_OK",
    ),
    "pathlib": (
        "E2BIG",
        "EACCES",
        "EADDRINUSE",
        "EADDRNOTAVAIL",
        "EADV",
        "EAFNOSUPPORT",
        "EAGAIN",
        "EALREADY",
        "EBADE",
        "EBADF",
        "EBADFD",
        "EBADMSG",
        "EBADR",
        "EBADRQC",
        "EBADSLT",
        "EBFONT",
        "EBUSY",
        "ECANCELED",
        "ECHILD",
        "ECHRNG",
        "ECOMM",
        "ECONNABORTED",
        "ECONNREFUSED",
        "ECONNRESET",
        "EDEADLK",
        "EDEADLOCK",
        "EDESTADDRREQ",
        "EDOM",
        "EDOTDOT",
        "EDQUOT",
        "EEXIST",
        "EFAULT",
        "EFBIG",
        "EHOSTDOWN",
        "EHOSTUNREACH",
        "EHWPOISON",
        "EIDRM",
        "EILSEQ",
        "EINPROGRESS",
        "EINTR",
        "EINVAL",
        "EIO",
        "EISCONN",
        "EISDIR",
        "EISNAM",
        "EKEYEXPIRED",
        "EKEYREJECTED",
        "EKEYREVOKED",
        "EL2HLT",
        "EL2NSYNC",
        "EL3HLT",
        "EL3RST",
        "ELIBACC",
        "ELIBBAD",
        "ELIBEXEC",
        "ELIBMAX",
        "ELIBSCN",
        "ELNRNG",
        "ELOOP",
        "EMEDIUMTYPE",
        "EMFILE",
        "EMLINK",
        "EMSGSIZE",
        "EMULTIHOP",
        "ENAMETOOLONG",
        "ENAVAIL",
        "ENETDOWN",
        "ENETRESET",
        "ENETUNREACH",
        "ENFILE",
        "ENOANO",
        "ENOBUFS",
        "ENOCSI",
        "ENODATA",
        "ENODEV",
        "ENOENT",
        "ENOEXEC",
        "ENOKEY",
        "ENOLCK",
        "ENOLINK",
        "ENOMEDIUM",
        "ENOMEM",
        "ENOMSG",
        "ENONET",
        "ENOPKG",
        "ENOPROTOOPT",
        "ENOSPC",
        "ENOSR",
        "ENOSTR",
        "ENOSYS",
        "ENOTBLK",
        "ENOTCONN",
        "ENOTDIR",
        "ENOTEMPTY",
        "ENOTNAM",
        "ENOTRECOVERABLE",
        "ENOTSOCK",
        "ENOTSUP",
        "ENOTTY",
        "ENOTUNIQ",
        "ENXIO",
        "EOPNOTSUPP",
        "EOVERFLOW",
        "EOWNERDEAD",
        "EPERM",
        "EPFNOSUPPORT",
        "EPIPE",
        "EPROTO",
        "EPROTONOSUPPORT",
        "EPROTOTYPE",
        "ERANGE",
        "EREMCHG",
        "EREMOTE",
        "EREMOTEIO",
        "ERESTART",
        "ERFKILL",
        "EROFS",
        "ESHUTDOWN",
        "ESOCKTNOSUPPORT",
        "ESPIPE",
        "ESRCH",
        "ESRMNT",
        "ESTALE",
        "ESTRPIPE",
        "ETIME",
        "ETIMEDOUT",
        "ETOOMANYREFS",
        "ETXTBSY",
        "EUCLEAN",
        "EUNATCH",
        "EUSERS",
        "EWOULDBLOCK",
        "EXDEV",
        "EXFULL",
    ),
    "re": (
        "I",
        "IGNORECASE",
        "L",
        "LOCALE",
        "M",
        "MULTILINE",
        "NOFLAG",
        "S",
        "U",
        "UNICODE",
        "VERBOSE",
        "X",
    ),
    "shutil": ("COPY_BUFSIZE",),
    "socket": (
        "AF_ALG",
        "AF_APPLETALK",
        "AF_ASH",
        "AF_ATMPVC",
        "AF_ATMSVC",
        "AF_AX25",
        "AF_BRIDGE",
        "AF_CAN",
        "AF_DECnet",
        "AF_ECONET",
        "AF_IPX",
        "AF_IRDA",
        "AF_KEY",
        "AF_LLC",
        "AF_NETBEUI",
        "AF_NETLINK",
        "AF_NETROM",
        "AF_PACKET",
        "AF_PPPOX",
        "AF_RDS",
        "AF_ROSE",
        "AF_ROUTE",
        "AF_SECURITY",
        "AF_SNA",
        "AF_TIPC",
        "AF_UNIX",
        "AF_UNSPEC",
        "AF_VSOCK",
        "AF_WANPIPE",
        "AF_X25",
        "AI_ADDRCONFIG",
        "AI_ALL",
        "AI_CANONNAME",
        "AI_NUMERICHOST",
        "AI_NUMERICSERV",
        "AI_PASSIVE",
        "AI_V4MAPPED",
        "ALG_OP_DECRYPT",
        "ALG_OP_ENCRYPT",
        "ALG_OP_SIGN",
        "ALG_OP_VERIFY",
        "ALG_SET_AEAD_ASSOCLEN",
        "ALG_SET_AEAD_AUTHSIZE",
        "ALG_SET_IV",
        "ALG_SET_KEY",
        "ALG_SET_OP",
        "ALG_SET_PUBKEY",
        "CAN_BCM",
        "CAN_BCM_CAN_FD_FRAME",
        "CAN_BCM_RX_ANNOUNCE_RESUME",
        "CAN_BCM_RX_CHANGED",
        "CAN_BCM_RX_CHECK_DLC",
        "CAN_BCM_RX_DELETE",
        "CAN_BCM_RX_FILTER_ID",
        "CAN_BCM_RX_NO_AUTOTIMER",
        "CAN_BCM_RX_READ",
        "CAN_BCM_RX_RTR_FRAME",
        "CAN_BCM_RX_SETUP",
        "CAN_BCM_RX_STATUS",
        "CAN_BCM_RX_TIMEOUT",
        "CAN_BCM_SETTIMER",
        "CAN_BCM_STARTTIMER",
        "CAN_BCM_TX_ANNOUNCE",
        "CAN_BCM_TX_COUNTEVT",
        "CAN_BCM_TX_CP_CAN_ID",
        "CAN_BCM_TX_DELETE",
        "CAN_BCM_TX_EXPIRED",
        "CAN_BCM_TX_READ",
        "CAN_BCM_TX_RESET_MULTI_IDX",
        "CAN_BCM_TX_SEND",
        "CAN_BCM_TX_SETUP",
        "CAN_BCM_TX_STATUS",
        "CAN_EFF_FLAG",
        "CAN_EFF_MASK",
        "CAN_ERR_FLAG",
        "CAN_ERR_MASK",
        "CAN_ISOTP",
        "CAN_J1939",
        "CAN_RAW",
        "CAN_RAW_ERR_FILTER",
        "CAN_RAW_FD_FRAMES",
        "CAN_RAW_FILTER",
        "CAN_RAW_JOIN_FILTERS",
        "CAN_RAW_LOOPBACK",
        "CAN_RAW_RECV_OWN_MSGS",
        "CAN_RTR_FLAG",
        "CAN_SFF_MASK",
        "EAGAIN",
        "EAI_ADDRFAMILY",
        "EAI_AGAIN",
        "EAI_BADFLAGS",
        "EAI_FAIL",
        "EAI_FAMILY",
        "EAI_MEMORY",
        "EAI_NODATA",
        "EAI_NONAME",
        "EAI_OVERFLOW",
        "EAI_SERVICE",
        "EAI_SOCKTYPE",
        "EAI_SYSTEM",
        "EBADF",
        "ETHERTYPE_ARP",
        "ETHERTYPE_IP",
        "ETHERTYPE_IPV6",
        "ETHERTYPE_VLAN",
        "ETH_P_ALL",
        "EWOULDBLOCK",
        "INADDR_ALLHOSTS_GROUP",
        "INADDR_ANY",
        "INADDR_BROADCAST",
        "INADDR_LOOPBACK",
        "INADDR_MAX_LOCAL_GROUP",
        "INADDR_NONE",
        "INADDR_UNSPEC_GROUP",
        "IOCTL_VM_SOCKETS_GET_LOCAL_CID",
        "IPPORT_RESERVED",
        "IPPORT_USERRESERVED",
        "IPPROTO_AH",
        "IPPROTO_DSTOPTS",
        "IPPROTO_EGP",
        "IPPROTO_ESP",
        "IPPROTO_FRAGMENT",
        "IPPROTO_GRE",
        "IPPROTO_HOPOPTS",
        "IPPROTO_ICMP",
        "IPPROTO_ICMPV6",
        "IPPROTO_IDP",
        "IPPROTO_IGMP",
        "IPPROTO_IP",
        "IPPROTO_IPIP",
        "IPPROTO_IPV6",
        "IPPROTO_NONE",
        "IPPROTO_PIM",
        "IPPROTO_PUP",
        "IPPROTO_RAW",
        "IPPROTO_ROUTING",
        "IPPROTO_RSVP",
        "IPPROTO_SCTP",
        "IPPROTO_TCP",
        "IPPROTO_TP",
        "IPPROTO_UDP",
        "IPPROTO_UDPLITE",
        "IPV6_CHECKSUM",
        "IPV6_DONTFRAG",
        "IPV6_DSTOPTS",
        "IPV6_HOPLIMIT",
        "IPV6_HOPOPTS",
        "IPV6_JOIN_GROUP",
        "IPV6_LEAVE_GROUP",
        "IPV6_MULTICAST_HOPS",
        "IPV6_MULTICAST_IF",
        "IPV6_MULTICAST_LOOP",
        "IPV6_NEXTHOP",
        "IPV6_PATHMTU",
        "IPV6_PKTINFO",
        "IPV6_RECVDSTOPTS",
        "IPV6_RECVERR",
        "IPV6_RECVHOPLIMIT",
        "IPV6_RECVHOPOPTS",
        "IPV6_RECVPATHMTU",
        "IPV6_RECVPKTINFO",
        "IPV6_RECVRTHDR",
        "IPV6_RECVTCLASS",
        "IPV6_RTHDR",
        "IPV6_RTHDRDSTOPTS",
        "IPV6_RTHDR_TYPE_0",
        "IPV6_TCLASS",
        "IPV6_UNICAST_HOPS",
        "IPV6_V6ONLY",
        "IP_ADD_MEMBERSHIP",
        "IP_ADD_SOURCE_MEMBERSHIP",
        "IP_BIND_ADDRESS_NO_PORT",
        "IP_BLOCK_SOURCE",
        "IP_DEFAULT_MULTICAST_LOOP",
        "IP_DEFAULT_MULTICAST_TTL",
        "IP_DROP_MEMBERSHIP",
        "IP_DROP_SOURCE_MEMBERSHIP",
        "IP_FREEBIND",
        "IP_HDRINCL",
        "IP_MAX_MEMBERSHIPS",
        "IP_MULTICAST_IF",
        "IP_MULTICAST_LOOP",
        "IP_MULTICAST_TTL",
        "IP_OPTIONS",
        "IP_PKTINFO",
        "IP_RECVERR",
        "IP_RECVOPTS",
        "IP_RECVORIGDSTADDR",
        "IP_RECVRETOPTS",
        "IP_RECVTOS",
        "IP_RECVTTL",
        "IP_RETOPTS",
        "IP_TOS",
        "IP_TRANSPARENT",
        "IP_TTL",
        "IP_UNBLOCK_SOURCE",
        "J1939_EE_INFO_NONE",
        "J1939_EE_INFO_TX_ABORT",
        "J1939_FILTER_MAX",
        "J1939_IDLE_ADDR",
        "J1939_MAX_UNICAST_ADDR",
        "J1939_NLA_BYTES_ACKED",
        "J1939_NLA_PAD",
        "J1939_NO_ADDR",
        "J1939_NO_NAME",
        "J1939_NO_PGN",
        "J1939_PGN_ADDRESS_CLAIMED",
        "J1939_PGN_ADDRESS_COMMANDED",
        "J1939_PGN_MAX",
        "J1939_PGN_PDU1_MAX",
        "J1939_PGN_REQUEST",
        "MSG_CMSG_CLOEXEC",
        "MSG_CONFIRM",
        "MSG_CTRUNC",
        "MSG_DONTROUTE",
        "MSG_DONTWAIT",
        "MSG_EOR",
        "MSG_ERRQUEUE",
        "MSG_FASTOPEN",
        "MSG_MORE",
        "MSG_NOSIGNAL",
        "MSG_OOB",
        "MSG_PEEK",
        "MSG_TRUNC",
        "MSG_WAITALL",
        "NETLINK_CRYPTO",
        "NETLINK_DNRTMSG",
        "NETLINK_FIREWALL",
        "NETLINK_IP6_FW",
        "NETLINK_NFLOG",
        "NETLINK_ROUTE",
        "NETLINK_USERSOCK",
        "NETLINK_XFRM",
        "NI_DGRAM",
        "NI_IDN",
        "NI_MAXHOST",
        "NI_MAXSERV",
        "NI_NAMEREQD",
        "NI_NOFQDN",
        "NI_NUMERICHOST",
        "NI_NUMERICSERV",
        "PACKET_BROADCAST",
        "PACKET_FASTROUTE",
        "PACKET_HOST",
        "PACKET_LOOPBACK",
        "PACKET_MULTICAST",
        "PACKET_OTHERHOST",
        "PACKET_OUTGOING",
        "PF_CAN",
        "PF_PACKET",
        "PF_RDS",
        "SCM_CREDENTIALS",
        "SCM_J1939_DEST_ADDR",
        "SCM_J1939_DEST_NAME",
        "SCM_J1939_ERRQUEUE",
        "SCM_J1939_PRIO",
        "SCM_RIGHTS",
        "SHUT_RD",
        "SHUT_RDWR",
        "SHUT_WR",
        "SOCK_CLOEXEC",
        "SOCK_NONBLOCK",
        "SOCK_RAW",
        "SOCK_RDM",
        "SOCK_SEQPACKET",
        "SOL_ALG",
        "SOL_CAN_BASE",
        "SOL_CAN_RAW",
        "SOL_IP",
        "SOL_SOCKET",
        "SOL_TCP",
        "SOL_TIPC",
        "SOL_UDP",
        "SOMAXCONN",
        "SO_ACCEPTCONN",
        "SO_BINDTODEVICE",
        "SO_BINDTOIFINDEX",
        "SO_BROADCAST",
        "SO_DEBUG",
        "SO_DOMAIN",
        "SO_DONTROUTE",
        "SO_ERROR",
        "SO_INCOMING_CPU",
        "SO_J1939_ERRQUEUE",
        "SO_J1939_FILTER",
        "SO_J1939_PROMISC",
        "SO_J1939_SEND_PRIO",
        "SO_KEEPALIVE",
        "SO_LINGER",
        "SO_MARK",
        "SO_OOBINLINE",
        "SO_ORIGINAL_DST",
        "SO_PASSCRED",
        "SO_PASSSEC",
        "SO_PEERCRED",
        "SO_PEERSEC",
        "SO_PRIORITY",
        "SO_PROTOCOL",
        "SO_RCVBUF",
        "SO_RCVLOWAT",
        "SO_RCVTIMEO",
        "SO_REUSEADDR",
        "SO_REUSEPORT",
        "SO_SNDBUF",
        "SO_SNDLOWAT",
        "SO_SNDTIMEO",
        "SO_TYPE",
        "SO_VM_SOCKETS_BUFFER_MAX_SIZE",
        "SO_VM_SOCKETS_BUFFER_MIN_SIZE",
        "SO_VM_SOCKETS_BUFFER_SIZE",
        "TCP_CONGESTION",
        "TCP_CORK",
        "TCP_DEFER_ACCEPT",
        "TCP_FASTOPEN",
        "TCP_INFO",
        "TCP_KEEPCNT",
        "TCP_KEEPIDLE",
        "TCP_KEEPINTVL",
        "TCP_LINGER2",
        "TCP_MAXSEG",
        "TCP_MD5SIG",
        "TCP_NODELAY",
        "TCP_QUEUE_SEQ",
        "TCP_QUICKACK",
        "TCP_REPAIR",
        "TCP_REPAIR_OPTIONS",
        "TCP_REPAIR_QUEUE",
        "TCP_SYNCNT",
        "TCP_THIN_DUPACK",
        "TCP_THIN_LINEAR_TIMEOUTS",
        "TCP_TIMESTAMP",
        "TCP_USER_TIMEOUT",
        "TCP_WINDOW_CLAMP",
        "TIPC_ADDR_ID",
        "TIPC_ADDR_NAME",
        "TIPC_ADDR_NAMESEQ",
        "TIPC_CFG_SRV",
        "TIPC_CLUSTER_SCOPE",
        "TIPC_CONN_TIMEOUT",
        "TIPC_CRITICAL_IMPORTANCE",
        "TIPC_DEST_DROPPABLE",
        "TIPC_HIGH_IMPORTANCE",
        "TIPC_IMPORTANCE",
        "TIPC_LOW_IMPORTANCE",
        "TIPC_MEDIUM_IMPORTANCE",
        "TIPC_NODE_SCOPE",
        "TIPC_PUBLISHED",
        "TIPC_SRC_DROPPABLE",
        "TIPC_SUBSCR_TIMEOUT",
        "TIPC_SUB_CANCEL",
        "TIPC_SUB_PORTS",
        "TIPC_SUB_SERVICE",
        "TIPC_TOP_SRV",
        "TIPC_WAIT_FOREVER",
        "TIPC_WITHDRAWN",
        "TIPC_ZONE_SCOPE",
        "UDPLITE_RECV_CSCOV",
        "UDPLITE_SEND_CSCOV",
        "VMADDR_CID_ANY",
        "VMADDR_CID_HOST",
        "VMADDR_CID_LOCAL",
        "VMADDR_PORT_ANY",
        "VM_SOCKETS_INVALID_VERSION",
    ),
    "ssl": (
        "ALERT_DESCRIPTION_ACCESS_DENIED",
        "ALERT_DESCRIPTION_BAD_CERTIFICATE",
        "ALERT_DESCRIPTION_BAD_CERTIFICATE_HASH_VALUE",
        "ALERT_DESCRIPTION_BAD_CERTIFICATE_STATUS_RESPONSE",
        "ALERT_DESCRIPTION_BAD_RECORD_MAC",
        "ALERT_DESCRIPTION_CERTIFICATE_EXPIRED",
        "ALERT_DESCRIPTION_CERTIFICATE_REVOKED",
        "ALERT_DESCRIPTION_CERTIFICATE_UNKNOWN",
        "ALERT_DESCRIPTION_CERTIFICATE_UNOBTAINABLE",
        "ALERT_DESCRIPTION_CLOSE_NOTIFY",
        "ALERT_DESCRIPTION_DECODE_ERROR",
        "ALERT_DESCRIPTION_DECOMPRESSION_FAILURE",
        "ALERT_DESCRIPTION_DECRYPT_ERROR",
        "ALERT_DESCRIPTION_HANDSHAKE_FAILURE",
        "ALERT_DESCRIPTION_ILLEGAL_PARAMETER",
        "ALERT_DESCRIPTION_INSUFFICIENT_SECURITY",
        "ALERT_DESCRIPTION_INTERNAL_ERROR",
        "ALERT_DESCRIPTION_NO_RENEGOTIATION",
        "ALERT_DESCRIPTION_PROTOCOL_VERSION",
        "ALERT_DESCRIPTION_RECORD_OVERFLOW",
        "ALERT_DESCRIPTION_UNEXPECTED_MESSAGE",
        "ALERT_DESCRIPTION_UNKNOWN_CA",
        "ALERT_DESCRIPTION_UNKNOWN_PSK_IDENTITY",
        "ALERT_DESCRIPTION_UNRECOGNIZED_NAME",
        "ALERT_DESCRIPTION_UNSUPPORTED_CERTIFICATE",
        "ALERT_DESCRIPTION_UNSUPPORTED_EXTENSION",
        "ALERT_DESCRIPTION_USER_CANCELLED",
        "CERT_NONE",
        "CERT_OPTIONAL",
        "CERT_REQUIRED",
        "OPENSSL_VERSION_NUMBER",
        "OP_ALL",
        "OP_CIPHER_SERVER_PREFERENCE",
        "OP_ENABLE_KTLS",
        "OP_ENABLE_MIDDLEBOX_COMPAT",
        "OP_IGNORE_UNEXPECTED_EOF",
        "OP_LEGACY_SERVER_CONNECT",
        "OP_NO_COMPRESSION",
        "OP_NO_RENEGOTIATION",
        "OP_NO_SSLv2",
        "OP_NO_SSLv3",
        "OP_NO_TICKET",
        "OP_NO_TLSv1",
        "OP_NO_TLSv1_1",
        "OP_NO_TLSv1_2",
        "OP_NO_TLSv1_3",
        "OP_SINGLE_DH_USE",
        "OP_SINGLE_ECDH_USE",
        "PROTOCOL_SSLv23",
        "PROTOCOL_TLS",
        "PROTOCOL_TLS_CLIENT",
        "PROTOCOL_TLS_SERVER",
        "PROTOCOL_TLSv1",
        "PROTOCOL_TLSv1_1",
        "PROTOCOL_TLSv1_2",
        "SOCK_STREAM",
        "SOL_SOCKET",
        "SO_TYPE",
        "SSL_ERROR_EOF",
        "SSL_ERROR_INVALID_ERROR_CODE",
        "SSL_ERROR_SSL",
        "SSL_ERROR_SYSCALL",
        "SSL_ERROR_WANT_CONNECT",
        "SSL_ERROR_WANT_READ",
        "SSL_ERROR_WANT_WRITE",
        "SSL_ERROR_WANT_X509_LOOKUP",
        "SSL_ERROR_ZERO_RETURN",
        "VERIFY_ALLOW_PROXY_CERTS",
        "VERIFY_CRL_CHECK_CHAIN",
        "VERIFY_CRL_CHECK_LEAF",
        "VERIFY_DEFAULT",
        "VERIFY_X509_PARTIAL_CHAIN",
        "VERIFY_X509_STRICT",
        "VERIFY_X509_TRUSTED_FIRST",
    ),
    "stat": (
        "FILE_ATTRIBUTE_ARCHIVE",
        "FILE_ATTRIBUTE_COMPRESSED",
        "FILE_ATTRIBUTE_DEVICE",
        "FILE_ATTRIBUTE_DIRECTORY",
        "FILE_ATTRIBUTE_ENCRYPTED",
        "FILE_ATTRIBUTE_HIDDEN",
        "FILE_ATTRIBUTE_INTEGRITY_STREAM",
        "FILE_ATTRIBUTE_NORMAL",
        "FILE_ATTRIBUTE_NOT_CONTENT_INDEXED",
        "FILE_ATTRIBUTE_NO_SCRUB_DATA",
        "FILE_ATTRIBUTE_OFFLINE",
        "FILE_ATTRIBUTE_READONLY",
        "FILE_ATTRIBUTE_REPARSE_POINT",
        "FILE_ATTRIBUTE_SPARSE_FILE",
        "FILE_ATTRIBUTE_SYSTEM",
        "FILE_ATTRIBUTE_TEMPORARY",
        "FILE_ATTRIBUTE_VIRTUAL",
        "SF_APPEND",
        "SF_ARCHIVED",
        "SF_DATALESS",
        "SF_FIRMLINK",
        "SF_IMMUTABLE",
        "SF_NOUNLINK",
        "SF_RESTRICTED",
        "SF_SETTABLE",
        "SF_SNAPSHOT",
        "ST_ATIME",
        "ST_CTIME",
        "ST_DEV",
        "ST_GID",
        "ST_INO",
        "ST_MODE",
        "ST_MTIME",
        "ST_NLINK",
        "ST_SIZE",
        "ST_UID",
        "S_ENFMT",
        "S_IEXEC",
        "S_IFBLK",
        "S_IFCHR",
        "S_IFDOOR",
        "S_IFIFO",
        "S_IFPORT",
        "S_IFSOCK",
        "S_IFWHT",
        "S_IREAD",
        "S_IRGRP",
        "S_IROTH",
        "S_IRWXG",
        "S_IRWXO",
        "S_IRWXU",
        "S_ISGID",
        "S_ISUID",
        "S_ISVTX",
        "S_IWGRP",
        "S_IWOTH",
        "S_IWRITE",
        "S_IWUSR",
        "S_IXGRP",
        "S_IXOTH",
        "S_IXUSR",
        "UF_APPEND",
        "UF_COMPRESSED",
        "UF_DATAVAULT",
        "UF_HIDDEN",
        "UF_IMMUTABLE",
        "UF_NODUMP",
        "UF_NOUNLINK",
        "UF_OPAQUE",
        "UF_SETTABLE",
        "UF_TRACKED",
    ),
    # The subprocess pipe constants: PIPE is -1 and STDOUT is -2,
    # CPython's numbers. The Popen spawn (issue #1345) reads PIPE whole
    # to decide which stream to pipe.
    "subprocess": (
        "PIPE",
        "STDOUT",
    ),
    "sys": (
        "api_version",
        "hexversion",
        "maxunicode",
    ),
    "tempfile": ("TMP_MAX",),
    "time": (
        "CLOCK_BOOTTIME",
        "CLOCK_MONOTONIC",
        "CLOCK_MONOTONIC_RAW",
        "CLOCK_PROCESS_CPUTIME_ID",
        "CLOCK_REALTIME",
        "CLOCK_THREAD_CPUTIME_ID",
        "altzone",
        "daylight",
        "timezone",
    ),
}


# Harness str probes on modules the 044 snapshot already marks lowered.
# The fold is len * 1000 + ord(first), or 0 when the string is empty.
# Values are read from this interpreter. Code points above Latin-1 are omitted.
_STR_SURFACE: dict[str, tuple[str, ...]] = {
    "asyncio": (
        "FIRST_COMPLETED",
        "FIRST_EXCEPTION",
    ),
    "inspect": (
        "AGEN_CREATED",
        "AGEN_RUNNING",
        "AGEN_SUSPENDED",
        "CORO_CLOSED",
        "CORO_CREATED",
        "CORO_RUNNING",
        "CORO_SUSPENDED",
        "GEN_CLOSED",
        "GEN_CREATED",
        "GEN_RUNNING",
        "GEN_SUSPENDED",
    ),
    "os": (
        "curdir",
        "defpath",
        "devnull",
        "extsep",
        "linesep",
        "name",
        "pardir",
        "pathsep",
        "sep",
    ),
    "posixpath": (
        "curdir",
        "defpath",
        "devnull",
        "extsep",
        "pardir",
        "pathsep",
        "sep",
    ),
    "ssl": (
        "PEM_FOOTER",
        "PEM_HEADER",
    ),
    "sys": (
        "abiflags",
        "base_exec_prefix",
        "base_prefix",
        "byteorder",
        "copyright",
        "exec_prefix",
        "float_repr_style",
        "platlibdir",
        "prefix",
    ),
    "tempfile": ("template",),
}


# Harness bool probes on modules the 045 snapshot already marks lowered.
# The probe is `if module.NAME: return 1` else `return 0`.
_BOOL_SURFACE: dict[str, tuple[str, ...]] = {
    "logging": (
        "logAsyncioTasks",
        "logMultiprocessing",
        "logProcesses",
        "logThreads",
        "raiseExceptions",
    ),
    "os": ("supports_bytes_environ",),
    "posixpath": ("supports_unicode_filenames",),
    "socket": ("has_ipv6",),
    "ssl": (
        "HAS_ALPN",
        "HAS_ECDH",
        "HAS_NEVER_CHECK_COMMON_NAME",
        "HAS_NPN",
        "HAS_PHA",
        "HAS_PSK",
        "HAS_SSLv2",
        "HAS_SSLv3",
        "HAS_TLSv1",
        "HAS_TLSv1_1",
        "HAS_TLSv1_2",
        "HAS_TLSv1_3",
    ),
    "sys": ("dont_write_bytecode",),
}


# Synthetic classes installed when their module is imported. TextIO and BytesIO
# are installed for every module because builtin open returns them.
ALWAYS_CLASSES: tuple[str, ...] = ("TextIO", "BytesIO")


MODULE_CLASSES: dict[str, tuple[str, ...]] = {
    "pyscriptc_ndarray": ("ndarray",),
    "datetime": ("Date", "DateTime", "Time", "TimeDelta", "TimeZone"),
    "time": ("StructTime",),
    "pathlib": ("Path", "Stat"),
    "os": ("Stat", "TerminalSize"),
    "shutil": ("TerminalSize",),
    "subprocess": (
        "CompletedProcess",
        "CompletedProcessText",
        "TimeoutExpired",
        "Popen",
        "PopenPipe",
        "PopenText",
        "PopenPipeText",
    ),
    "collections": ("Deque",),
    "hmac": ("Hmac",),
    "hashlib": ("Hash",),
    "importlib.resources": ("Path",),
    "csv": ("CsvWriter", "CsvDictWriter"),
    "argparse": ("ArgParser", "Namespace", "SubParsers"),
    "logging": ("Logger",),
    "urllib.request": ("HttpRequest", "HttpResponse"),
    "urllib.error": ("HTTPError", "URLError"),
    "queue": ("Queue", "Empty", "Full"),
    "asyncio": ("CancelledError", "AsyncProcess", "StreamReader", "StreamWriter", "Server"),
    "selectors": ("DefaultSelector", "SelectorKey"),
    "socket": ("Socket",),
    # The http.server classes (issue #1270). `BaseHTTPRequestHandler` is not
    # in this table: it is a base class, and a synthetic class cannot be a
    # base (the lowering fences "subclassing a stdlib type"). The handler
    # base installs itself as a lowered class when the module is imported.
    "http.server": (
        "HTTPServer",
        "HttpServerHeaders",
        "HttpServerReader",
        "HttpServerWriter",
        "HttpServerRequest",
        "HttpServerResponse",
    ),
    "tarfile": ("TarFile", "TarInfo"),
    "zipfile": ("ZipFile",),
    "email": ("EmailMessage",),
}

CLASS_FIELDS: dict[str, list[tuple[str, T]]] = {
    # The ndarray carrier (issue #496): the value is the pointer to the
    # runtime's record, so the class has no fields.
    "ndarray": [],
    "Date": _plain_fields("year", "month", "day"),
    "DateTime": _plain_fields("year", "month", "day", "hour", "minute", "second", "microsecond", "tzoff"),
    "Time": _plain_fields("hour", "minute", "second", "microsecond"),
    "TimeDelta": _plain_fields("days", "seconds", "microseconds"),
    "TimeZone": _plain_fields("offset"),
    "StructTime": _plain_fields(
        "tm_year", "tm_mon", "tm_mday", "tm_hour", "tm_min", "tm_sec", "tm_wday", "tm_yday", "tm_isdst"
    ),
    "Path": [("_path", _S)],
    "Stat": [
        ("st_mode", _I),
        ("st_size", _I),
        ("st_mtime", _F),
    ],
    "Deque": [],
    "TextIO": [],
    "BytesIO": [],
    # The csv handles are runtime pointers: the class value is the pointer
    # the runtime owns, so the record carries no field.
    "CsvWriter": [],
    "CsvDictWriter": [],
    "Queue": [],
    "Empty": [],
    "Full": [],
    "CancelledError": [],
    "TerminalSize": [
        ("columns", _I),
        ("lines", _I),
    ],
    "CompletedProcess": [
        ("returncode", _I),
        ("stdout", _BY),
        ("stderr", _BY),
    ],
    # The text-mode record: the same three fields, with the captured
    # streams decoded to str (issue #680).
    "CompletedProcessText": [
        ("returncode", _I),
        ("stdout", _S),
        ("stderr", _S),
    ],
    # The async subprocess record (issue #1224): the runtime owns the child,
    # the class value is the record pointer, so the class has no field.
    "AsyncProcess": [],
    # The asyncio stream handles (issue #1281) are opaque runtime
    # pointers: the socket, the read buffer and the out buffer live in
    # the record, so the class carries no field.
    "StreamReader": [],
    "StreamWriter": [],
    # The asyncio server handle (issue #1281, slice 2) is an opaque runtime
    # pointer: the listening socket, the callback pair and the closed flag
    # live in the record, so the class carries no field.
    "Server": [],
    # The timeout exception (issue #1223): CPython's TimeoutExpired carries
    # the command and the bound, but the runtime's exception record holds
    # the code and the message only, so the class has no field here.
    "TimeoutExpired": [],
    # The sync child handle (issue #1345) is a runtime pointer: the child's
    # pid, the reap state and the pipe fds live in the record, so the class
    # has no field.
    "Popen": [],
    # The pipe handle (issue #1345) is a runtime pointer too: it carries the
    # child record and the stream selector, so the class has no field.
    "PopenPipe": [],
    # The text-mode variants (issue #1344): the same records with str
    # reads and writes, selected by `Popen[str]` or `text=True`.
    "PopenText": [],
    "PopenPipeText": [],
    "Hmac": [
        ("_key", _BY),
        ("_msg", _BY),
        ("_alg", _I),
    ],
    # The streaming hash record (issue #1248) is an opaque runtime pointer;
    # the algorithm id, the chaining state and the partial block ride the
    # runtime struct, not the class table.
    "Hash": [],
    # The parser holds the encoded spec rows; the namespace fields are
    # declared as the options are registered, so they start empty here.
    "ArgParser": [("_specs", _STR_LIST), ("_subs", _STR_LIST)],
    # The subcommand holder: the parent parser, the namespace slot the chosen
    # name lands in (-1 without a dest) and the required flag.
    "SubParsers": [("_parent", _STR_LIST), ("_dest", _I), ("_required", _I)],
    # The selector record is an opaque runtime pointer; the key record carries
    # the fd and the event bits, the two fields the int-fd surface exposes.
    # CPython's SelectorKey also carries `fileobj` and `data`: the typed
    # socket handle is #229, so those two stay fenced (divergence 29).
    "DefaultSelector": [],
    "SelectorKey": [("fd", _I), ("events", _I)],
    # The socket handle (issue #1270) is an opaque runtime pointer: the
    # descriptor number lives in the runtime record, so the class carries
    # no field.
    "Socket": [],
    # The http.server records (issue #1270, slice 2): the server, the
    # request, the response, the header block and the two body streams are
    # opaque runtime pointers, so every one of them carries no field.
    "HTTPServer": [],
    "HttpServerRequest": [],
    "HttpServerResponse": [],
    "HttpServerHeaders": [],
    "HttpServerReader": [],
    "HttpServerWriter": [],
    "Namespace": [],
    # The logger carries the name getLogger recorded.
    "Logger": [("_name", _S)],
    # The archive handles are opaque runtime pointers: the member list lives
    # in the runtime record the open call returns.
    "TarFile": [],
    "ZipFile": [],
    # The tar member record: name and size are the visible prefix the runtime
    # fills; the member kind rides behind them for the is-file/is-dir rows.
    "TarInfo": [("name", _S), ("size", _I)],
    # The parsed message (issue #1228): the runtime owns the header map,
    # the part tree and the payload, so the value is the record pointer.
    "EmailMessage": [],
    # The request record carries what urlopen sends; the response carries what
    # came back. The headers ride as the wire block ("Name: value\n" rows).
    "HttpRequest": [
        ("url", _S),
        ("method", _S),
        ("body", _BY),
        ("headers", _S),
        ("timeout", _F),
    ],
    # The response is the streaming shape (issue #1835, redirected): the
    # flat slots are the committed head — status and the header block —
    # and the body arrives incrementally behind them, consumed through
    # read/readline. There is no `.body` field because CPython's response
    # has none either: the file-like methods are the whole body surface.
    "HttpResponse": [
        ("status", _I),
        ("headers", _S),
    ],
    # HTTPError keeps the response the server sent: the body stays readable
    # through read(), the status is the .code CPython puts on the error.
    "HTTPError": [
        ("status", _I),
        ("headers", _S),
        ("body", _BY),
    ],
    "URLError": [],
    # JSONDecodeError carries only the message: CPython's class adds the
    # `doc` and `pos` attributes, which the lowered class keeps out of
    # scope (issue #1246).
    "JSONDecodeError": [],
}

# Classes whose fields grow while the statements lower. They are emitted
# after the functions, not with the other synthetic classes.
DEFERRED_CLASSES = frozenset({"Namespace"})

# Synthetic classes that lower as exceptions. The runtime registers each at
# module init, so `except` matches through the builtin parent chain.
# JSONDecodeError parents to ValueError (51): CPython subclasses it there,
# so `except ValueError` catches a JSON failure too.
SYNTHETIC_EXCEPTIONS: dict[str, int] = {"HTTPError": 24, "URLError": 24, "JSONDecodeError": 51}

# Synthetic classes keyed to a synthetic exception parent. `TimeoutExpired`
# derives from `SubprocessError` (an `Exception`), not from `TimeoutError`
# (an `OSError`): the parent code is what `except TimeoutError` must NOT
# match (issue #1223).
SYNTHETIC_EXCEPTION_PARENTS: dict[str, int] = {"TimeoutExpired": 7}

# Reserved-code exceptions the import binds as classes: `except Empty:` and
# `except Full:` match the runtime's reserved codes through the parent walk,
# so user codes never shift. The value is the CPython builtin parent's code.
RESERVED_CODE_EXCEPTIONS: dict[str, int] = {
    "Empty": tacc(RESERVED_EXCEPTIONS, "Empty"),
    "Full": tacc(RESERVED_EXCEPTIONS, "Full"),
    "CancelledError": tacc(RESERVED_EXCEPTIONS, "CancelledError"),
}

# i64 field packs compared lexicographically. Path compares its string.
LEX_CLASSES = frozenset({"Date", "DateTime", "Time", "TimeDelta"})
COMPARE_CLASSES = LEX_CLASSES | {"Path"}

# Class constants: `date.min` and friends read a runtime record instead of a
# baked literal, so the values stay right when the class layout changes.
CLASS_CONSTANTS: dict[tuple[str, str], tuple[T, str]] = {
    ("datetime", "date.min"): (_DATE, "ps_date_min"),
    ("datetime", "date.max"): (_DATE, "ps_date_max"),
    ("datetime", "datetime.min"): (_DT, "ps_dt_min"),
    ("datetime", "datetime.max"): (_DT, "ps_dt_max"),
    ("datetime", "timezone.utc"): (t_class("TimeZone"), "ps_tz_utc"),
    ("datetime", "UTC"): (t_class("TimeZone"), "ps_tz_utc"),
}

# The threading records are runtime pointers. A module-level binding keeps
# its identity through the global slot, not through a re-emitted call.
THREADING_CLASSES: frozenset[str] = frozenset({"Thread", "Event", "Condition", "Semaphore", "Lock"})

# The queue records are runtime pointers, one shape for Queue, LifoQueue and
# SimpleQueue: the element type rides on the class, like Deque's does.
QUEUE_CLASSES: frozenset[str] = frozenset({"Queue"})

# The asyncio primitives are runtime pointers too, one shape each: Lock,
# Event, Semaphore and Queue. The wait is cooperative, so the records hold a
# waiter list of tasks rather than a pthread condvar.
ASYNC_CLASSES: frozenset[str] = frozenset({"AsyncLock", "AsyncEvent", "AsyncSemaphore", "AsyncQueue", "AsyncTaskGroup"})

# The async subprocess record (#1224) is a runtime pointer too: the child
# lives in the runtime, the class value is the record pointer.
APROC_CLASSES: frozenset[str] = frozenset({"AsyncProcess"})

# The asyncio stream records (issue #1281): the reader and the writer
# CPython answers are two handles over one runtime record, so the value
# each carries is the record pointer.
STREAM_CLASSES: frozenset[str] = frozenset({"StreamReader", "StreamWriter"})

# The asyncio server handle (issue #1281, slice 2): the listening socket,
# the callback pair and the closed flag live in the runtime record, the
# value is its pointer.
SERVER_CLASSES: frozenset[str] = frozenset({"Server"})

# The sync child handle and its pipe handles (issue #1345): the child's
# pid, the reap state and the pipe ends live in the runtime record, so the
# class values are pointers.
POPEN_CLASSES: frozenset[str] = frozenset({"Popen", "PopenPipe", "PopenText", "PopenPipeText"})

# The records that live in a global slot: a runtime pointer whose identity
# has to hold across reads, the threading records and the queue records.
PTR_CLASSES: frozenset[str] = (
    THREADING_CLASSES
    | QUEUE_CLASSES
    | ASYNC_CLASSES
    | APROC_CLASSES
    | STREAM_CLASSES
    | SERVER_CLASSES
    | POPEN_CLASSES
    | {
        "ArgParser",
        "SubParsers",
        "DefaultSelector",
        "Hash",
        "Logger",
        # Runtime-owned pointer records already emitted as pointers; a module
        # slot keeps their identity instead of re-running the constructor.
        "BytesIO",
        "CsvDictWriter",
        "CsvWriter",
        "Deque",
        "HttpRequest",
        "HttpResponse",
        "SelectorKey",
        "TextIO",
        "ThreadCall",
        "ndarray",
        "TarFile",
        "ZipFile",
        "EmailMessage",
        "Socket",
        "HTTPServer",
        "HttpServerRequest",
        "HttpServerResponse",
        "HttpServerHeaders",
        "HttpServerReader",
        "HttpServerWriter",
    }
)

TYPE_ALIAS: dict[tuple[str, str], str] = {
    ("pyscriptc_ndarray", "ndarray"): "ndarray",
    ("datetime", "date"): "Date",
    ("datetime", "datetime"): "DateTime",
    ("datetime", "time"): "Time",
    ("datetime", "timedelta"): "TimeDelta",
    ("datetime", "timezone"): "TimeZone",
    ("pathlib", "Path"): "Path",
    ("collections", "deque"): "Deque",
    ("io", "StringIO"): "TextIO",
    ("io", "BytesIO"): "BytesIO",
    ("time", "struct_time"): "StructTime",
    ("os", "stat_result"): "Stat",
    ("csv", "_writer"): "CsvWriter",
    ("csv", "DictWriter"): "CsvDictWriter",
    ("argparse", "ArgumentParser"): "ArgParser",
    ("argparse", "Namespace"): "Namespace",
    ("logging", "Logger"): "Logger",
    ("re", "Pattern"): "Pattern",
    ("re", "Match"): "Match",
    ("hashlib", "sha256"): "Hash",
    ("hashlib", "sha1"): "Hash",
    ("hashlib", "sha224"): "Hash",
    ("hashlib", "sha384"): "Hash",
    ("hashlib", "sha512"): "Hash",
    ("hashlib", "md5"): "Hash",
    ("socket", "socket"): "Socket",
    ("http.server", "HTTPServer"): "HTTPServer",
    ("http.server", "BaseHTTPRequestHandler"): "BaseHTTPRequestHandler",
    ("threading", "Lock"): "Lock",
    ("threading", "RLock"): "Lock",
    ("os", "terminal_size"): "TerminalSize",
    ("subprocess", "CompletedProcess"): "CompletedProcess",
    ("threading", "Thread"): "Thread",
    ("threading", "Timer"): "Thread",
    ("threading", "Event"): "Event",
    ("threading", "Condition"): "Condition",
    ("threading", "Semaphore"): "Semaphore",
    ("queue", "Queue"): "Queue",
    ("queue", "LifoQueue"): "Queue",
    ("queue", "SimpleQueue"): "Queue",
    ("queue", "Empty"): "Empty",
    ("queue", "Full"): "Full",
    ("urllib.parse", "SplitResult"): "SplitResult",
    ("urllib.parse", "ParseResult"): "ParseResult",
    ("urllib.request", "HTTPResponse"): "HttpResponse",
    ("urllib.request", "HttpResponse"): "HttpResponse",
    ("urllib.request", "HttpRequest"): "HttpRequest",
    ("urllib.request", "Request"): "HttpRequest",
    ("urllib.error", "HTTPError"): "HTTPError",
    ("urllib.error", "URLError"): "URLError",
    ("subprocess", "TimeoutExpired"): "TimeoutExpired",
    # The sync child handle and its pipe handles (issue #1345).
    ("subprocess", "Popen"): "Popen",
    ("subprocess", "PopenPipe"): "PopenPipe",
    ("json", "JSONDecodeError"): "JSONDecodeError",
    ("asyncio", "Task"): "Task",
    ("asyncio", "CancelledError"): "CancelledError",
    ("asyncio", "Lock"): "AsyncLock",
    ("asyncio", "Event"): "AsyncEvent",
    ("asyncio", "Semaphore"): "AsyncSemaphore",
    ("asyncio", "Queue"): "AsyncQueue",
    ("asyncio", "TaskGroup"): "AsyncTaskGroup",
    # The asyncio stream handles (issue #1281): the reader and the writer
    # CPython answers are two handles over one runtime record.
    ("asyncio", "StreamReader"): "StreamReader",
    ("asyncio", "StreamWriter"): "StreamWriter",
    ("asyncio", "Server"): "Server",
    ("asyncio.subprocess", "Process"): "AsyncProcess",
    ("selectors", "DefaultSelector"): "DefaultSelector",
    ("selectors", "SelectorKey"): "SelectorKey",
    ("tarfile", "TarFile"): "TarFile",
    ("tarfile", "TarInfo"): "TarInfo",
    ("zipfile", "ZipFile"): "ZipFile",
    ("email", "Message"): "EmailMessage",
    ("email", "EmailMessage"): "EmailMessage",
    # The class CPython names at `email.message.Message` (the module the
    # class lives in); the subset lowers it as the one EmailMessage.
    ("email.message", "Message"): "EmailMessage",
    ("email.message", "EmailMessage"): "EmailMessage",
}

# Instance methods. `elem` means the deque's element type.
CLASS_METHODS: dict[str, dict[str, Sig]] = {
    "Date": {
        "isoformat": sig([], _S, "ps_date_iso"),
        "toordinal": sig([], _I, "ps_date_ord"),
        "weekday": sig([], _I, "ps_date_weekday"),
        "strftime": sig([_S], _S, "ps_date_strftime"),
    },
    "DateTime": {
        "isoformat": sig([], _S, "ps_dt_iso"),
        "date": sig([], _DATE, "ps_dt_date"),
        "time": sig([], _TOD, "ps_dt_time"),
        "timestamp": sig([], _F, "ps_dt_timestamp"),
        "astimezone": sig([_TZ], _DT, "ps_dt_astimezone"),
        "strftime": sig([_S], _S, "ps_dt_strftime"),
    },
    "Time": {"isoformat": sig([], _S, "ps_tod_iso"), "strftime": sig([_S], _S, "ps_tod_strftime")},
    "TimeDelta": {"total_seconds": sig([], _F, "ps_delta_total")},
    "Path": {
        "as_posix": sig([], _S, "ps_path_posix"),
        "exists": sig([], _B, "ps_path_exists_p"),
        "is_file": sig([], _B, "ps_path_isfile_p"),
        "is_dir": sig([], _B, "ps_path_isdir_p"),
        "is_symlink": sig([], _B, "ps_path_islink_p"),
        "is_absolute": sig([], _B, "ps_path_isabs_p"),
        # open's row exists for routing only: the lowering special-cases
        # every call (the mode picks TextIO or BytesIO), so the params and
        # return here never bind.
        "open": sig([], _S, "ps_path_open"),
        "read_text": sig([], _S, "ps_path_read_text"),
        "read_bytes": sig([], _BY, "ps_path_read_bytes"),
        "write_text": sig([_S], _I, "ps_path_write_text"),
        "write_bytes": sig([_BY], _I, "ps_path_write_bytes"),
        "joinpath": sig([_S], _PATH, "ps_path_joinpath"),
        "with_name": sig([_S], _PATH, "ps_path_with_name"),
        "with_suffix": sig([_S], _PATH, "ps_path_with_suffix"),
        "resolve": sig([], _PATH, "ps_path_resolve"),
        "unlink": sig([], _N, "ps_path_unlink"),
        "touch": sig([], _N, "ps_path_touch"),
        "rename": sig([_S], _PATH, "ps_path_rename"),
        "stat": sig([], _STAT, "ps_path_stat"),
        "expanduser": sig([], _PATH, "ps_path_expanduser_p"),
        # iterdir/glob return the materialized list[Path]; lowering wraps it
        # in the R24 iterator record. mkdir is special-cased for keywords.
        "iterdir": sig([], t_list(_PATH), "ps_path_iterdir"),
        "glob": sig([_S], t_list(_PATH), "ps_path_glob"),
        "rglob": sig([_S], t_list(_PATH), "ps_path_glob"),
        "relative_to": sig([_PATH], _PATH, "ps_path_relative_to"),
        "mkdir": sig([], _N, "ps_path_mkdir"),
    },
    "TextIO": {
        "read": sig([], _S, "ps_io_read"),
        "readline": sig([], _S, "ps_io_readline"),
        "write": sig([_S], _I, "ps_io_write"),
        "close": sig([], _N, "ps_io_close"),
        "getvalue": sig([], _S, "ps_io_value"),
    },
    "BytesIO": {
        "read": sig([], _BY, "ps_io_read"),
        "readline": sig([], _BY, "ps_io_readline"),
        "write": sig([_BY], _I, "ps_io_write"),
        "close": sig([], _N, "ps_io_close"),
        "getvalue": sig([], _BY, "ps_io_value"),
    },
    "Deque": {
        "append": {"params": ["elem"], "return": {"kind": "none"}, "symbol": "ps_deque_append"},
        "appendleft": {"params": ["elem"], "return": {"kind": "none"}, "symbol": "ps_deque_appendleft"},
        "pop": {"params": [], "return": "elem", "symbol": "ps_deque_pop"},
        "popleft": {"params": [], "return": "elem", "symbol": "ps_deque_popleft"},
    },
    "Hmac": {"digest": sig([], _BY, "ps_hmac_finish")},
    "Logger": {
        "debug": sig([_S], _N, "ps_log_debug"),
        "info": sig([_S], _N, "ps_log_info"),
        "warning": sig([_S], _N, "ps_log_warning"),
        "error": sig([_S], _N, "ps_log_error"),
        "critical": sig([_S], _N, "ps_log_critical"),
        "exception": sig([_S], _N, "ps_log_exception"),
    },
    "CsvWriter": {
        "writerow": sig([_LS], _N, "ps_csv_writerow"),
        "writerows": sig([_LLS], _N, "ps_csv_writerows"),
    },
    "CsvDictWriter": {
        "writeheader": sig([], _N, "ps_csv_dict_writeheader"),
        "writerow": sig([_DSS], _N, "ps_csv_dict_writerow"),
    },
    "HttpResponse": {
        "getcode": sig([], _I, "ps_http_getcode"),
        "info": sig([], _S, "ps_http_info"),
        "read": sig([], _BY, "ps_http_read"),
        # readline mirrors CPython's file spelling: the newline is kept,
        # so a blank keepalive line answers b"\n" and only EOF answers
        # empty. On the streaming transport the line arrives as it comes
        # off the wire — server-sent events are a userland parse over it,
        # no client construct needed.
        "readline": sig([], _BY, "ps_http_readline"),
        "close": sig([], _N, "ps_http_close"),
    },
    "HttpRequest": {},
    # The http.server handler surface (issue #1270, slice 2). The methods
    # live on the handler base the user's class extends; a call reads
    # through the instance's `_request` / `_response` records, so the
    # lowering spells the reads itself and these rows only type the two
    # body streams' own methods. CPython's rfile is a BufferedReader and
    # wfile a BufferedWriter; the closed surface takes read(n) and write.
    "HttpServerReader": {"read": sig([_I], _BY, "ps_httpreq_rfile_read")},
    "HttpServerWriter": {
        "write": sig([_BY], _I, "ps_httpresp_wfile_write"),
        # Compile-native extension (issue #1835): the first flush commits
        # the response head and switches the connection to chunked
        # streaming — the SSE server spelling.
        "flush": sig([], _N, "ps_httpresp_wfile_flush"),
    },
    "HttpServerHeaders": {"get": sig([_S], _S, "ps_httpreq_header")},
    "HttpServerResponse": {},
    # The archive handles: the member names, one member's bytes, the
    # extraction and the close. `TarFile.extractfile` is not here: it
    # returns CPython's `IO[bytes] | None`, so it lowers through the
    # tagged-optional path in restlower/_archive.py.
    "TarFile": {
        "getnames": sig([], _LS, "ps_archive_names"),
        "getmembers": sig([], t_list(t_class("TarInfo")), "ps_archive_getmembers"),
        "extractall": sig([_S], _N, "ps_archive_extractall"),
        "close": sig([], _N, "ps_archive_close"),
    },
    "ZipFile": {
        "namelist": sig([], _LS, "ps_archive_names"),
        "read": sig([_S], _BY, "ps_archive_read"),
        "extractall": sig([_S], _N, "ps_archive_extractall"),
        "close": sig([], _N, "ps_archive_close"),
    },
}

PATH_ATTRS: dict[str, tuple[T, str]] = {
    "name": (_S, "ps_path_name"),
    "suffix": (_S, "ps_path_suffix"),
    "stem": (_S, "ps_path_stem"),
    "parent": (_PATH, "ps_path_parent"),
    "anchor": (_S, "ps_path_anchor"),
    "parts": (_LS_VARTUPLE, "ps_path_parts"),
}

REST_FIXED: dict[str, dict[str, Sig]] = {
    "html": {
        "unescape": sig([_S], _S, "ps_html_unescape"),
    },
    "datetime": {
        "date.today": sig([], _DATE, "ps_date_today"),
        "date.fromisoformat": sig([_S], _DATE, "ps_date_fromiso"),
        "date.fromordinal": sig([_I], _DATE, "ps_date_fromord"),
        "date.fromtimestamp": sig([_F], _DATE, "ps_date_fromtimestamp"),
        "datetime.now": sig([], _DT, "ps_dt_now"),
        "datetime.utcnow": sig([], _DT, "ps_dt_utcnow"),
        "datetime.fromisoformat": sig([_S], _DT, "ps_dt_fromiso"),
        "datetime.fromtimestamp": sig([_F], _DT, "ps_dt_fromtimestamp"),
        "datetime.strptime": sig([_S, _S], _DT, "ps_dt_strptime_entry"),
        "datetime.combine": sig([_DATE, _TOD], _DT, "ps_dt_combine"),
    },
    "time": {
        "time": sig([], _F, "ps_time_time"),
        "monotonic": sig([], _F, "ps_time_monotonic"),
        "perf_counter": sig([], _F, "ps_time_perf_counter"),
        "process_time": sig([], _F, "ps_time_process_time"),
        "strftime": sig([_S, _STM], _S, "ps_time_strftime"),
        "mktime": sig([_STM], _F, "ps_time_mktime"),
    },
    "pathlib": {
        "Path.cwd": sig([], _PATH, "ps_path_cwd"),
        "Path.home": sig([], _PATH, "ps_path_home"),
    },
    "os": {
        "getcwd": sig([], _S, "ps_os_getcwd"),
        # CPython's os.fspath() on a str is the identity; a Path argument
        # answers through its own row (the Path read lowers the str field).
        "fspath": sig([_S], _S, "ps_os_fspath"),
        "listdir": sig([_S], _LS, "ps_os_listdir"),
        "getenv": sig([_S], _S, "ps_os_getenv"),
        "remove": sig([_S], _N, "ps_os_remove"),
        "rename": sig([_S, _S], _N, "ps_os_rename"),
        "makedirs": sig([_S], _N, "ps_os_makedirs"),
        "stat": sig([_S], _STAT, "ps_os_stat"),
        "access": sig([_S, _I], _B, "ps_os_access"),
        "getpid": sig([], _I, "ps_os_getpid"),
        "chdir": sig([_S], _N, "ps_os_chdir"),
        "chmod": sig([_S, _I], _N, "ps_os_chmod"),
        "symlink": sig([_S, _S], _N, "ps_os_symlink"),
        "readlink": sig([_S], _S, "ps_os_readlink"),
        "mkdir": sig([_S], _N, "ps_os_mkdir"),
        "rmdir": sig([_S], _N, "ps_os_rmdir"),
        "removedirs": sig([_S], _N, "ps_os_removedirs"),
        "replace": sig([_S, _S], _N, "ps_os_replace"),
        "unlink": sig([_S], _N, "ps_os_remove"),
        "close": sig([_I], _N, "ps_os_close"),
        "write": sig([_I, _BY], _I, "ps_os_write"),
        "fstat": sig([_I], _STAT, "ps_os_fstat"),
        "lstat": sig([_S], _STAT, "ps_os_lstat"),
        "utime": sig([_S], _N, "ps_os_utime"),
        # The process-control surface a CLI watchdog needs (issue #1244):
        # kill(pid, sig) and killpg(pgrp, sig) over the ps_os_kill runtime
        # helpers. The signal numbers come from the `signal` module rows.
        "kill": sig([_I, _I], _N, "ps_os_kill"),
        "killpg": sig([_I, _I], _N, "ps_os_killpg"),
        # The shell-out a script reaches for (issue #503): the command runs
        # through the host shell and the call answers the child's exit code.
        "system": sig([_S], _I, "ps_os_system"),
    },
    "posixpath": {
        "basename": sig([_S], _S, "ps_path_base"),
        "dirname": sig([_S], _S, "ps_path_dir"),
        "split": sig([_S], _LS, "ps_path_split"),
        "splitext": sig([_S], _LS, "ps_path_splitext"),
        "normpath": sig([_S], _S, "ps_path_norm"),
        "normcase": sig([_S], _S, "ps_path_normcase"),
        "isabs": sig([_S], _B, "ps_path_isabs"),
        "abspath": sig([_S], _S, "ps_path_abs"),
        "exists": sig([_S], _B, "ps_path_exists"),
        "isfile": sig([_S], _B, "ps_path_isfile"),
        "isdir": sig([_S], _B, "ps_path_isdir"),
        "expanduser": sig([_S], _S, "ps_path_expanduser"),
        "expandvars": sig([_S], _S, "ps_path_expandvars"),
        "realpath": sig([_S], _S, "ps_path_realpath"),
        "getmtime": sig([_S], _F, "ps_path_getmtime"),
        "getsize": sig([_S], _I, "ps_path_getsize"),
        "getatime": sig([_S], _F, "ps_path_getatime"),
        "islink": sig([_S], _B, "ps_path_islink"),
        "splitdrive": sig([_S], _LS, "ps_path_splitdrive"),
    },
    "stat": {
        "S_ISREG": sig([_I], _B, "ps_stat_isreg"),
        "S_ISDIR": sig([_I], _B, "ps_stat_isdir"),
        "S_ISLNK": sig([_I], _B, "ps_stat_islnk"),
    },
    "fnmatch": {
        "fnmatch": sig([_S, _S], _B, "ps_fnmatch"),
        "filter": sig([_LS, _S], _LS, "ps_fnfilter"),
    },
    "warnings": {"warn": sig([_S], _N, "ps_warn")},
    "inspect": {"cleandoc": sig([_S], _S, "ps_island_cleandoc")},
    "logging": {
        "getLogger": sig([_S], t_class("Logger"), "ps_log_new_ptr"),
        # basicConfig is validated in the _module_call intercept, which assembles
        # the (level, format) pair itself — the row types the emitted call.
        "basicConfig": sig([_I, _S], _N, "ps_log_basic_config"),
        "debug": sig([_S], _N, "ps_island_log_debug"),
        "info": sig([_S], _N, "ps_island_log_info"),
        "warning": sig([_S], _N, "ps_island_log_warning"),
        "error": sig([_S], _N, "ps_island_log_error"),
        "critical": sig([_S], _N, "ps_island_log_critical"),
    },
    "socket": {"gethostname": sig([], _S, "ps_island_hostname")},
    "threading": {"active_count": sig([], _I, "ps_thread_active_count")},
    "subprocess": {"check_output": sig([t_list(_S)], _BY, "ps_island_check_output")},
    "sys": {
        "stdout.write": sig([_S], _I, "ps_stdout_write"),
        "stderr.write": sig([_S], _I, "ps_stderr_write"),
        # The stdio protocol surface (issue #1225): readline is the natural
        # line read for a line-oriented peer, and flush is what makes a
        # response written through `stdout.write` reach it on a pipe.
        "stdin.readline": sig([], _S, "ps_stdin_readline"),
        "stdout.flush": sig([], _N, "ps_stdout_flush"),
        "stderr.flush": sig([], _N, "ps_stderr_flush"),
        # reconfigure is a lowering-time no-op; the rows make the dotted
        # spelling resolve so `_module_call` can validate its keywords.
        "stdout.reconfigure": sig([], _N, "ps_stdout_flush"),
        "stderr.reconfigure": sig([], _N, "ps_stderr_flush"),
    },
    "unicodedata": {
        "category": sig([_S], _S, "ps_unicode_category"),
        "combining": sig([_S], _I, "ps_unicode_combining"),
        "normalize": sig([_S, _S], _S, "ps_unicode_normalize"),
        "is_normalized": sig([_S, _S], _B, "ps_unicode_is_normalized"),
        "bidirectional": sig([_S], _S, "ps_unicode_bidirectional"),
        "east_asian_width": sig([_S], _S, "ps_unicode_east_asian_width"),
        "mirrored": sig([_S], _I, "ps_unicode_mirrored"),
        "decimal": sig([_S], _I, "ps_unicode_decimal"),
        "digit": sig([_S], _I, "ps_unicode_digit"),
        "numeric": sig([_S], _F, "ps_unicode_numeric"),
        "decomposition": sig([_S], _S, "ps_unicode_decomposition"),
        "lookup": sig([_S], _S, "ps_unicode_lookup"),
    },
    "tempfile": {
        "gettempdir": sig([], _S, "ps_temp_getdir"),
        "gettempprefix": sig([], _S, "ps_temp_prefix"),
        "mkdtemp": sig([], _S, "ps_temp_mkdtemp"),
    },
    "shutil": {
        "copyfile": sig([_S, _S], _S, "ps_shutil_copyfile"),
        "rmtree": sig([_S], _N, "ps_shutil_rmtree"),
        # `which` keeps its row for the call-table inventory (the probe
        # census counts it), but the _EARLY handler in restlower takes the
        # call first: the return is the tagged `str | None`, not the fixed
        # str this row would hand the fixed-call path.
        "which": sig([_S], _S, "ps_shutil_which"),
        "copy": sig([_S, _S], _S, "ps_shutil_copy"),
        "copy2": sig([_S, _S], _S, "ps_shutil_copy2"),
        "copytree": sig([_S, _S], _S, "ps_shutil_copytree"),
        "move": sig([_S, _S], _S, "ps_shutil_move"),
        "get_terminal_size": sig([], t_class("TerminalSize"), "ps_shutil_get_terminal_size"),
    },
    "textwrap": {
        "dedent": sig([_S], _S, "ps_wrap_dedent"),
        "indent": sig([_S, _S], _S, "ps_wrap_indent"),
    },
    "platform": {
        "system": sig([], _S, "ps_platform_system"),
        "machine": sig([], _S, "ps_platform_machine"),
        "python_version": sig([], _S, "ps_platform_python_version"),
        "platform": sig([], _S, "ps_platform_platform"),
    },
    "calendar": {
        "isleap": sig([_I], _B, "ps_calendar_isleap"),
        "leapdays": sig([_I, _I], _I, "ps_calendar_leapdays"),
        "weekday": sig([_I, _I, _I], _I, "ps_calendar_weekday"),
    },
    "zipfile": {
        "is_zipfile": sig([_S], _B, "ps_zipfile_is_zipfile"),
    },
    "tarfile": {
        "is_tarfile": sig([_S], _B, "ps_tarfile_is_tarfile"),
    },
}

# The archive opens. The mode is a str constant the runtime reads, so the
# row carries the path and the mode; the write modes are fenced at compile
# time by the restlower handler, not by this table.
ARCHIVE_OPEN: dict[tuple[str, str], Sig] = {
    ("tarfile", "open"): sig([_S, _S], t_class("TarFile"), "ps_tarfile_open"),
    ("zipfile", "ZipFile"): sig([_S], t_class("ZipFile"), "ps_zipfile_open"),
}

# Callable, but only in a particular statement shape.
FOR_ONLY = frozenset({("itertools", "repeat")})
WITH_ONLY = frozenset({("contextlib", "suppress"), ("contextlib", "nullcontext"), ("importlib.resources", "as_file")})

CALL_FENCES: dict[tuple[str, str], str] = {
    ("importlib", "import_module"): "import_module returns a module",
    ("sys", "exit"): "",
    ("functools", "partial"): "functools.partial is not lowered",
    ("functools", "wraps"): "decorators are not lowered",
    ("functools", "lru_cache"): "decorators are not lowered",
    # `cache`/`lru_cache` lower as compile-time memoization synthesis on
    # the def they decorate (the `_cache_expand` pass); a bare call of
    # either is outside the subset.
    ("functools", "cache"): "decorators are not lowered",
    ("functools", "cmp_to_key"): "functools.cmp_to_key is not lowered",
    # `cached_property` lowers as a decorator only (issue #440): the
    # decorator form is the class-body spelling, and a call of it has no
    # meaning in the subset.
    ("functools", "cached_property"): "decorators are not lowered",
    ("itertools", "count"): "infinite iterators are not lowered",
    ("itertools", "cycle"): "infinite iterators are not lowered",
    ("operator", "itemgetter"): "operator.itemgetter is not a value",
    ("operator", "attrgetter"): "operator.attrgetter is not a value",
    ("operator", "methodcaller"): "operator.methodcaller is not a value",
    ("contextlib", "contextmanager"): "contextmanager is only lowered as a decorator",
    ("threading", "current_thread"): "threading.current_thread is only lowered for .name",
}

OPERATORS = frozenset(
    {"add", "sub", "mul", "floordiv", "truediv", "mod", "neg", "eq", "ne", "lt", "le", "gt", "ge", "concat"}
)

CTYPES = frozenset({"c_char", "c_int", "c_long", "c_int64", "c_size_t", "c_void_p"})

REST_MODULES = frozenset(
    {
        "datetime",
        "time",
        "collections",
        "functools",
        "itertools",
        "operator",
        "contextlib",
        "os",
        "posixpath",
        "pathlib",
        "stat",
        "fnmatch",
        "warnings",
        "io",
        "sys",
        "importlib",
        "inspect",
        "threading",
        "logging",
        "asyncio",
        "subprocess",
        "socket",
        "ssl",
        "ctypes",
        "string",
        "bisect",
        "statistics",
        "heapq",
        "errno",
        "importlib.resources",
        "hmac",
        "hashlib",
        "unicodedata",
        "tempfile",
        "atexit",
        "shutil",
        "random",
        "csv",
        "textwrap",
        "copy",
        "argparse",
        "tomllib",
        "html",
        "dotenv",
        "_tui",
        "yaml",
        "urllib.request",
        "jwt",
        "orjson",
        "pyscriptc_ndarray",
        "queue",
        "platform",
        "calendar",
        "zipfile",
        "tarfile",
        "uuid",
        "binascii",
        "shlex",
        "secrets",
        "selectors",
        "signal",
        "email",
        "http.server",
        # The dataclass field marker (issue #1279): `dataclasses.field`
        # is the one lowered member of the module.
        "dataclasses",
    }
)


def _ir_const(value: Any) -> tuple[Any, dict[str, Any]] | None:
    """`(value, dict type row)`: the constants feed the IR, so the record
    of the typing-hygiene slice converts here, at the boundary."""

    if isinstance(value, bool):
        return value, type_to_dict(_B)
    if isinstance(value, int):
        return str(int(value)), type_to_dict(_I)
    if isinstance(value, str):
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            return None
        return value, type_to_dict(_S)
    if isinstance(value, float):
        return repr(value), type_to_dict(_F)
    return None


def _target_version() -> str:
    """The CPython version the emitted program claims to be ('3.14.9').

    The declared target lives in `src/pyscriptc/target.json`; the tool host
    may be 3.11 through 3.15 and does not change the program's identity.
    """
    from pyscriptc.target import TARGET_CPYTHON

    return TARGET_CPYTHON


def _target_sys_version() -> str:
    """The `sys.version` string the emitted program reports.

    CPython's own string carries the build date and the compiler that built
    the interpreter (`3.14.9 (main, Oct 21 2026, 17:47:42) [Clang 23.1.3 ]`),
    which is a property of the interpreter build, not of the program. The
    emitted program reports the target version with the same shape, so a
    3.11 tool host and a 3.14 tool host bake the same constant and the
    program matches the 3.14 oracle. The build stamp is not reproducible
    outside the interpreter that built it, so it is dropped.
    """
    version = _target_version()
    if sys.version.startswith(version):
        return sys.version
    return version


def _target_sys_executable() -> str:
    """The `sys.executable` the emitted program reports: the compiler host's.

    Deliberately not target-pinned. The canonical form already classifies an
    environment-derived absolute path as incidental (`<PATH>` scrub,
    decision 2026-10-16), and the one place a program's own `sys.executable`
    must agree with a real interpreter is the island (#688, #690), where the
    runtime sets it from the running image, never from this constant. A
    target-pinned path would dangle in the common case (a 3.11 host with no
    3.14 interpreter installed) and is not an honest answer either.
    """
    return sys.executable


def _load_constants() -> tuple[dict[tuple[str, str], tuple[Any, dict[str, Any]]], dict[str, int]]:
    import asyncio
    import ctypes
    import errno
    import importlib
    import inspect
    import logging
    import re
    import string
    import subprocess
    import threading
    import unicodedata
    import warnings

    raw: dict[tuple[str, str], Any] = {
        ("sys", "platform"): sys.platform,
        ("sys", "version"): _target_sys_version(),
        ("sys", "executable"): _target_sys_executable(),
        ("sys", "maxsize"): sys.maxsize,
        ("socket", "AF_INET"): int(socket.AF_INET),
        ("socket", "AF_INET6"): int(socket.AF_INET6),
        ("socket", "SOCK_STREAM"): int(socket.SOCK_STREAM),
        ("socket", "SOCK_DGRAM"): int(socket.SOCK_DGRAM),
        ("ssl", "OPENSSL_VERSION"): ssl.OPENSSL_VERSION,
        ("ssl", "HAS_SNI"): bool(ssl.HAS_SNI),
        ("stat", "S_IFREG"): int(stat.S_IFREG),
        ("stat", "S_IFDIR"): int(stat.S_IFDIR),
        ("stat", "S_IFLNK"): int(stat.S_IFLNK),
        ("stat", "S_IRUSR"): int(stat.S_IRUSR),
        ("string", "ascii_lowercase"): string.ascii_lowercase,
        ("string", "ascii_uppercase"): string.ascii_uppercase,
        ("string", "ascii_letters"): string.ascii_letters,
        ("string", "digits"): string.digits,
        ("string", "hexdigits"): string.hexdigits,
        ("string", "octdigits"): string.octdigits,
        ("string", "punctuation"): string.punctuation,
        ("string", "whitespace"): string.whitespace,
        ("string", "printable"): string.printable,
        ("unicodedata", "unidata_version"): unicodedata.unidata_version,
        ("re", "A"): int(re.A),
        ("re", "ASCII"): int(re.ASCII),
        ("re", "DEBUG"): int(re.DEBUG),
        ("re", "DOTALL"): int(re.DOTALL),
        ("warnings", "defaultaction"): warnings.defaultaction,
        ("threading", "TIMEOUT_MAX"): threading.TIMEOUT_MAX,
        ("logging", "BASIC_FORMAT"): logging.BASIC_FORMAT,
        ("asyncio", "ALL_COMPLETED"): asyncio.ALL_COMPLETED,
        ("subprocess", "DEVNULL"): int(subprocess.DEVNULL),
    }
    agen_closed = _host_attr(inspect, "AGEN_CLOSED")
    if agen_closed is not _MISSING:
        raw[("inspect", "AGEN_CLOSED")] = agen_closed
    for name in _ERRNO:
        value = _host_attr(errno, name)
        if value is not _MISSING:
            raw[("errno", name)] = int(value)
    for module, names in _INT_SURFACE.items():
        mod = importlib.import_module(module)
        for name in names:
            value = _host_attr(mod, name)
            if value is not _MISSING:
                raw[(module, name)] = int(value)
    for module, names in _STR_SURFACE.items():
        mod = importlib.import_module(module)
        for name in names:
            value = _host_attr(mod, name)
            if value is not _MISSING:
                raw[(module, name)] = value
    for module, names in _BOOL_SURFACE.items():
        mod = importlib.import_module(module)
        for name in names:
            value = _host_attr(mod, name)
            if value is not _MISSING:
                raw[(module, name)] = bool(value)
    found: dict[tuple[str, str], tuple[Any, dict[str, Any]]] = {}
    for key, value in raw.items():
        shaped = _ir_const(value)
        if shaped is not None:
            tset(found, key, shaped)
    sizeof: dict[str, int] = {}
    for name in CTYPES:
        tset(sizeof, name, ctypes.sizeof(getattr(ctypes, name)))
    return found, sizeof


CONSTANTS, SIZEOF = _load_constants()


def module_constant(module: str, member: str) -> tuple[Any, dict[str, Any]] | None:
    return CONSTANTS.get((module, member))


def class_constant(module: str, member: str) -> tuple[T, str] | None:
    """The type and runtime symbol of a class constant, like `date.max`."""
    return CLASS_CONSTANTS.get((module, member))


def fixed_spec(module: str, member: str) -> dict[str, Any] | None:
    """The dict row of a rest call, `sig_for`-cached on first use.

    `REST_FIXED` stores the `Sig` records of the typing-hygiene slice; the
    lowerer reads the dict shape (`_fixed_call`), so this accessor is the
    record-to-dict boundary.
    """

    row = REST_FIXED.get(module, {}).get(member)
    return sig_for(row) if row is not None else None


def type_alias(module: str, member: str) -> str | None:
    return TYPE_ALIAS.get((module, member))


def slot_size(typ: dict[str, Any]) -> int:
    kind: str = tacc(typ, "kind")
    if kind in {"int", "float", "list", "dict", "class"}:
        return 8
    if kind in {"str", "bytes"}:
        return 16
    raise ValueError(f"no slot size for {kind}")


def member_callable(module: str, member: str) -> bool:
    if fixed_spec(module, member) is not None:
        return True
    if type_alias(module, member) is not None:
        return True
    # The submodule spellings of a class the parent module lowers
    # (`email.message.Message` names the EmailMessage the `email` table
    # holds): the dotted member joins against the parent module through
    # `_finish_resolve`, so the alias row answers there.
    head, _, tail = member.rpartition(".")
    if head and type_alias(module, tail) is not None:
        return True
    if (module, member) in FOR_ONLY or (module, member) in WITH_ONLY:
        return True
    if (module, member) in CALL_FENCES:
        return True
    if module == "operator" and member in OPERATORS:
        return True
    if module == "ctypes" and member in {"sizeof", *CTYPES}:
        return True
    if module == "datetime" and member in {"date", "datetime", "time", "timedelta"}:
        return True
    if module == "time" and member in {"sleep", "gmtime", "localtime"}:
        return True
    if module == "inspect" and member == "isawaitable":
        return True
    if module == "dataclasses" and member == "fields":
        return True
    if module == "asyncio" and member in {
        "run",
        "sleep",
        "gather",
        "create_task",
        "wait_for",
        "to_thread",
        "create_subprocess_exec",
        "open_connection",
        "start_server",
        "Lock",
        "Event",
        "Semaphore",
        "Queue",
    }:
        return True
    if module == "asyncio.subprocess" and member == "Process":
        return True
    if module == "collections" and member in {"deque", "OrderedDict", "Counter", "defaultdict", "namedtuple"}:
        return True
    if module == "functools" and member == "reduce":
        return True
    if module == "posixpath" and member == "join":
        return True
    if module == "dataclasses" and member == "replace":
        return True
    if module == "os" and member in {"pipe", "dup", "dup2"}:
        return True
    if module == "pathlib" and member == "Path":
        return True
    if module == "io" and member in {"StringIO", "BytesIO"}:
        return True
    if module == "heapq" and member in {
        "heapify",
        "heappush",
        "heappop",
        "heappushpop",
        "heapreplace",
        "nlargest",
        "nsmallest",
    }:
        return True
    if module == "statistics" and member in {
        "mean",
        "fmean",
        "median",
        "median_low",
        "median_high",
        "mode",
        "variance",
        "pvariance",
        "stdev",
        "pstdev",
        "quantiles",
    }:
        return True
    if module == "bisect" and member in {
        "bisect_left",
        "bisect_right",
        "insort",
        "insort_left",
        "insort_right",
    }:
        return True
    if module == "hmac" and member in {"new", "digest", "compare_digest"}:
        return True
    if module == "unicodedata" and member == "name":
        return True
    if module == "importlib.resources" and member == "files":
        return True
    if module == "tempfile" and member in {"NamedTemporaryFile", "mkstemp"}:
        return True
    if module == "atexit" and member == "register":
        return True
    if module == "enum" and member in {"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag", "auto"}:
        return True
    if module == "dataclasses" and member in {"dataclass", "field"}:
        return True
    if module == "random" and member in {
        "seed",
        "random",
        "randint",
        "randrange",
        "uniform",
        "getrandbits",
        "choice",
        "shuffle",
        "choices",
        "sample",
        "randbytes",
        "gauss",
        "normalvariate",
        "lognormvariate",
        "expovariate",
        "triangular",
        "gammavariate",
        "betavariate",
    }:
        return True
    if module == "csv" and member in {"reader", "writer", "DictReader", "DictWriter"}:
        return True
    if module == "textwrap" and member in {"fill", "wrap", "shorten"}:
        return True
    if module == "uuid" and member in {"uuid1", "uuid4", "uuid5", "UUID"}:
        return True
    if module == "binascii" and member in {"unhexlify", "hexlify"}:
        return True
    if module == "shlex" and member in {"split", "quote", "join"}:
        return True
    if module == "secrets" and member in {"token_hex", "token_bytes", "token_urlsafe", "randbelow"}:
        return True
    if module == "tomllib" and member in {"load", "loads"}:
        return True
    if module == "dotenv" and member in {"dotenv_values", "load_dotenv"}:
        return True
    if module == "_tui" and member in {"enter_raw", "exit_raw", "width", "height", "read_key"}:
        return True
    if module == "yaml" and member == "safe_load":
        return True
    if module == "jwt" and member in {"encode", "decode"}:
        return True
    if module == "orjson" and member in {"dumps", "loads"}:
        return True
    if module == "pyscriptc_ndarray" and member in {
        "array",
        "zeros",
        "ones",
        "full",
        "arange",
        "linspace",
        "concatenate",
        "stack",
    }:
        return True
    if module == "copy" and member in {"copy", "deepcopy"}:
        return True
    if module == "threading" and member in {
        "Lock",
        "RLock",
        "get_ident",
        "Thread",
        "Event",
        "Condition",
        "Semaphore",
    }:
        return True
    if module == "itertools" and member in {
        "chain",
        "chain.from_iterable",
        "starmap",
        "filterfalse",
        "pairwise",
        "batched",
        "dropwhile",
        "compress",
        "tee",
        "permutations",
    }:
        return True
    if module == "argparse" and member == "ArgumentParser":
        return True
    if module == "queue" and member in {"Queue", "LifoQueue", "SimpleQueue", "Empty", "Full"}:
        return True
    if module == "urllib.request" and member in {"urlopen", "Request"}:
        return True
    if module == "selectors" and member in {"DefaultSelector", "SelectorKey"}:
        return True
    if module == "socket" and member == "socket":
        return True
    if module == "tarfile" and member in {"open", "TarFile"}:
        return True
    if module == "zipfile" and member == "ZipFile":
        return True
    return False
