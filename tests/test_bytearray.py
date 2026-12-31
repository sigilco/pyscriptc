"""bytearray: the mutable packed byte sequence (issue #2477, slice 1).

The constructor shapes (`bytearray()`, the int size, the int list, the
bytes copy, the str with the utf-8 encoding, the bytearray copy), the len,
and the indexing read compile native and byte-exact against the CPython
oracle; the teardown counts the object, so the loop shapes hold memory
flat at scale. The index read carries CPython's normalization and bounds
discipline: negative indexes and the IndexError shape included.
"""

from __future__ import annotations

import resource
import subprocess
import sys
from pathlib import Path

from tests.test_gates import compile_run, write_case

CONSTRUCT = "\n".join(
    [
        "def main() -> None:",
        "    print(len(bytearray()))",
        "    print(len(bytearray(5)))",
        "    print(len(bytearray([1, 2, 3])))",
        "    print(len(bytearray(b'hello')))",
        "    print(len(bytearray('hi', 'utf-8')))",
        "    ba = bytearray([1, 2])",
        "    print(len(bytearray(ba)))",
        "",
    ]
)

INDEX = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([104, 105, 33])",
        "    print(ba[0])",
        "    print(ba[1])",
        "    print(ba[-1])",
        "    bb = bytearray(b'ABC')",
        "    print(bb[0])",
        "    print(bb[2])",
        "",
    ]
)

EDGE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([1, 2, 3])",
        "    try:",
        "        print(ba[5])",
        "    except IndexError:",
        "        print('caught')",
        "    print(ba[-3])",
        "",
    ]
)


def _run(tmp_path: Path, name: str, source: str) -> str:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    return got.stdout


def _oracle(source: str) -> str:
    proc = subprocess.run(
        [sys.executable, "-c", source + "\nmain()\n"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def test_constructor_shapes_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_construct.py", CONSTRUCT) == _oracle(CONSTRUCT)


def test_indexing_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_index.py", INDEX) == _oracle(INDEX)


def test_index_error_shape(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_edge.py", EDGE) == _oracle(EDGE)


def test_content_round_trip(tmp_path: Path) -> None:
    # The copy forms carry content, not just length: a copy of a copy reads
    # back the original bytes.
    source = "\n".join(
        [
            "def main() -> None:",
            "    ba = bytearray([65, 66, 67])",
            "    bb = bytearray(ba)",
            "    print(bb[0])",
            "    print(bb[-1])",
            "    bc = bytearray(b'xyz')",
            "    print(bc[1])",
            "",
        ]
    )
    assert _run(tmp_path, "ba_content.py", source) == _oracle(source)


def test_chained_memoryview_copy_byte_exact(tmp_path: Path) -> None:
    # The chained immutable-read form never exposes the memoryview object;
    # the bytearray constructor copies exactly the underlying bytes. The
    # source expression still evaluates once before the copy.
    source = "\n".join(
        [
            "def source() -> bytes:",
            "    print('source')",
            "    return b'abc'",
            "",
            "def main() -> None:",
            "    print(bytearray(memoryview(b'abc')).decode())",
            "    print(bytearray(memoryview(source())).decode())",
            "    print(len(bytearray(memoryview(b''))))",
            "",
        ]
    )
    path = write_case(tmp_path, "ba_memoryview_copy.py", source)
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)


def test_chained_memoryview_mutable_copy_byte_exact(tmp_path: Path) -> None:
    # The temporary memoryview only supplies the contiguous input. Copying a
    # bytearray source is a snapshot: later mutation never reaches the copy.
    source = "\n".join(
        [
            "def source() -> bytearray:",
            "    print('source')",
            "    return bytearray(b'xyz')",
            "",
            "def main() -> None:",
            "    source_value = bytearray(b'abc')",
            "    copied = bytearray(memoryview(source_value))",
            "    made = bytearray(memoryview(source()))",
            "    empty = bytearray()",
            "    empty_copy = bytearray(memoryview(empty))",
            "    source_value[0] = 88",
            "    print(copied.decode(), made.decode())",
            "    print(source_value.decode(), len(empty_copy))",
            "",
        ]
    )
    path = write_case(tmp_path, "ba_memoryview_mutable.py", source)
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)


def test_chained_memoryview_bytes_copy_byte_exact(tmp_path: Path) -> None:
    # Nonempty immutable input copies, so constructor identity is fresh. Empty
    # input keeps CPython's empty-bytes singleton relation with its source.
    source = "\n".join(
        [
            "def source() -> bytes:",
            "    print('source')",
            "    return b'abc'",
            "",
            "def main() -> None:",
            "    x = b'abc'",
            "    y = bytes(memoryview(x))",
            "    z = bytes(memoryview(source()))",
            "    empty_source = b''",
            "    empty = bytes(memoryview(empty_source))",
            "    zero_source = bytes(0)",
            "    zero = bytes(memoryview(zero_source))",
            "    print(y == x, y is x, repr(y))",
            "    print(z == b'abc', z is x, repr(z))",
            "    print(len(empty), empty is empty_source, repr(empty))",
            "    print(len(zero), zero is zero_source, repr(zero))",
            "",
        ]
    )
    path = write_case(tmp_path, "bytes_memoryview_copy.py", source)
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)


def test_chained_memoryview_bytes_mutable_copy_byte_exact(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def source() -> bytearray:",
            "    print('source')",
            "    return bytearray(b'xyz')",
            "",
            "def main() -> None:",
            "    source_value = bytearray(b'abc')",
            "    frozen = bytes(memoryview(source_value))",
            "    made = bytes(memoryview(source()))",
            "    empty = bytearray()",
            "    empty_frozen = bytes(memoryview(empty))",
            "    empty_two = bytearray()",
            "    empty_frozen_two = bytes(memoryview(empty_two))",
            "    source_value[0] = 88",
            "    print(repr(frozen), repr(made))",
            "    print(source_value.decode(), len(empty_frozen))",
            "    print(empty_frozen is empty_frozen_two, bytes(empty) is bytes(empty_two))",
            "",
        ]
    )
    path = write_case(tmp_path, "bytes_memoryview_mutable.py", source)
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)


def test_chained_memoryview_copy_non_bytes_source_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> None:",
            "    source = [49, 50]",
            "    print(bytes(memoryview(source)))",
            "",
        ]
    )
    path = write_case(tmp_path, "memoryview_nonbytes.py", source)
    got = compile_run(tmp_path, path, "main", extra=["--skip-check"])
    assert got.returncode != 0
    assert "memoryview bytes copies are lowered for bytes or bytearray sources" in got.stderr


MUTATE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([1, 2])",
        "    ba.append(3)",
        "    ba.append(255)",
        "    print(len(ba))",
        "    print(ba[2])",
        "    print(ba[-1])",
        "    ba[0] = 65",
        "    print(ba[0])",
        "",
    ]
)

ALIAS = "\n".join(
    [
        "def main() -> None:",
        "    x = bytearray([1, 2])",
        "    y = x",
        "    x.append(3)",
        "    print(len(y))",
        "    print(y[2])",
        "    x[0] = 9",
        "    print(y[0])",
        "    for _ in range(200):",
        "        x.append(0)",
        "    print(len(y))",
        "",
    ]
)

RANGE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([1])",
        "    try:",
        "        ba.append(256)",
        "    except ValueError:",
        "        print('append-caught')",
        "    try:",
        "        ba[0] = -1",
        "    except ValueError:",
        "        print('set-caught')",
        "    print(ba[0])",
        "",
    ]
)


def test_mutation_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_mutate.py", MUTATE) == _oracle(MUTATE)


def test_aliasing_visible_through_every_reference(tmp_path: Path) -> None:
    # The representation bet: append reallocs, and the mutation must be
    # visible through every alias - the stable header makes it so.
    assert _run(tmp_path, "ba_alias.py", ALIAS) == _oracle(ALIAS)


def test_range_errors_match_cpython(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_range.py", RANGE) == _oracle(RANGE)


EXTEND = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([1])",
        "    bb = bytearray([2, 3])",
        "    ba.extend(bb)",
        "    print(len(ba))",
        "    print(ba[2])",
        "    ba.extend(b'ab')",
        "    print(len(ba))",
        "    print(ba[4])",
        "",
    ]
)

FREEZE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([104, 105])",
        "    b = bytes(ba)",
        "    print(len(b))",
        "    print(b[0])",
        "    ba[0] = 88",
        "    print(b[0])",
        "    print(ba[0])",
        "    empty = bytearray()",
        "    frozen_empty = bytes(empty)",
        "    empty_two = bytearray()",
        "    print(len(frozen_empty), frozen_empty is bytes(empty_two))",
        "",
    ]
)

POPCLEAR = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([1, 2, 3])",
        "    print(ba.pop())",
        "    print(len(ba))",
        "    print(ba.pop(0))",
        "    print(ba[0])",
        "    ba.clear()",
        "    print(len(ba))",
        "",
    ]
)


def test_extend_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_extend.py", EXTEND) == _oracle(EXTEND)


def test_freeze_is_an_independent_copy(tmp_path: Path) -> None:
    # bytes(ba) freezes the content: mutating the source after the freeze
    # must never reach the immutable bytes.
    assert _run(tmp_path, "ba_freeze.py", FREEZE) == _oracle(FREEZE)


def test_pop_and_clear_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_popclear.py", POPCLEAR) == _oracle(POPCLEAR)


SLICE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray([1, 2, 3, 4, 5])",
        "    sl = ba[1:4]",
        "    print(len(sl))",
        "    print(sl[0])",
        "    print(sl[2])",
        "    print(len(ba[:2]))",
        "    print(ba[3:][0])",
        "    rev = ba[::-1]",
        "    print(rev[0])",
        "    print(rev[4])",
        "    st = ba[0:5:2]",
        "    print(len(st))",
        "    print(st[1])",
        "    print(len(ba[2:2]))",
        "    print(ba[-2:][0])",
        "    ba[1] = 99",
        "    print(sl[0])",
        "",
    ]
)


def test_slice_reads_copy_byte_exact(tmp_path: Path) -> None:
    # `ba[a:b]` is a fresh bytearray copy in CPython - mutating the source
    # after the slice must never reach it (the last two prints).
    assert _run(tmp_path, "ba_slice.py", SLICE) == _oracle(SLICE)


EQ = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'abc')",
        "    print(ba == b'abc')",
        "    print(b'abc' == ba)",
        "    print(ba == bytearray(b'abc'))",
        "    print(ba != b'xy')",
        "    print(b'xy' != ba)",
        "    print(ba != bytearray(b'xy'))",
        "    print(ba == b'ab')",
        "    print(ba == b'abcd')",
        "    print(bytearray() == b'')",
        "    print(b'' == bytearray())",
        "    print(bytearray() == bytearray())",
        "    ba2 = bytearray(b'abc')",
        "    print(ba == ba2)",
        "    ba2[0] = 88",
        "    print(ba == ba2)",
        "",
    ]
)


def test_mixed_equality_compares_content(tmp_path: Path) -> None:
    # CPython treats bytearray and bytes as one binary sequence family for
    # equality - content, not identity, in either operand order.
    assert _run(tmp_path, "ba_eq.py", EQ) == _oracle(EQ)


SCAN = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'hello world hello')",
        "    print(ba.find(b'hello'))",
        "    print(ba.find(b'hello', 1))",
        "    print(ba.find(b'hello', 1, 5))",
        "    print(ba.rfind(b'hello'))",
        "    print(ba.count(b'hello'))",
        "    print(ba.count(b'l'))",
        "    print(ba.index(b'world'))",
        "    print(ba.rindex(b'hello'))",
        "    print(ba.find(b'xyz'))",
        "    print(ba.find(bytearray(b'world')))",
        "    print(ba.count(bytearray(b'hello')))",
        "    print(ba.find(b''))",
        "    print(bytearray().find(b'x'))",
        "    print(ba.find(b'llo', 0, 5))",
        "    print(ba.count(b'l', 5))",
        "    print(ba.count(b'l', 5, 8))",
        "    try:",
        "        ba.index(b'xyz')",
        "    except ValueError:",
        "        print('index-caught')",
        "    try:",
        "        ba.rindex(b'xyz')",
        "    except ValueError:",
        "        print('rindex-caught')",
        "",
    ]
)


def test_scan_family_byte_exact(tmp_path: Path) -> None:
    # find/rfind/index/rindex/count over the contiguous byte cells, both
    # needle marshalling forms, the bounds clamps, the empty shapes, and
    # the ValueError discipline of the raising pair.
    assert _run(tmp_path, "ba_scan.py", SCAN) == _oracle(SCAN)


DECODE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'hello')",
        "    s = ba.decode('utf-8')",
        "    print(s)",
        "    print(len(s))",
        "    print(bytearray(b'abc').decode())",
        "    print(bytearray(b'abc').decode('ascii'))",
        "    print(len(bytearray([104, 105]).decode('latin-1')))",
        "    print(len(bytearray().decode('utf-8')))",
        "",
    ]
)


def test_decode_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_decode.py", DECODE) == _oracle(DECODE)


IADD = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'ab')",
        "    alias = ba",
        "    ba += b'cd'",
        "    print(len(alias))",
        "    print(alias[3])",
        "    ba += bytearray(b'ef')",
        "    print(alias[5])",
        "    print(len(ba))",
        "    fresh = ba + b'gh'",
        "    print(len(fresh))",
        "    print(fresh[6])",
        "    print(len(ba))",
        "    mixed = ba + bytearray(b'ij')",
        "    print(len(mixed))",
        "    print(mixed[7])",
        "    fresh[0] = 88",
        "    print(ba[0])",
        "    print(fresh[0])",
        "",
    ]
)


def test_iadd_extends_in_place_concat_copies(tmp_path: Path) -> None:
    # `ba += x` mutates the receiver - the alias observes the new bytes.
    # `ba + x` copies - mutating the result never reaches the operands.
    assert _run(tmp_path, "ba_iadd.py", IADD) == _oracle(IADD)


MUTATE2 = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'abc')",
        "    alias = ba",
        "    ba.insert(0, 88)",
        "    print(alias[0])",
        "    print(len(alias))",
        "    ba.insert(-1, 89)",
        "    print(alias[2])",
        "    ba.insert(100, 90)",
        "    print(alias[len(alias) - 1])",
        "    ba.remove(88)",
        "    print(len(alias))",
        "    print(alias[0])",
        "    ba.reverse()",
        "    print(alias[0])",
        "    print(alias[len(alias) - 1])",
        "    try:",
        "        ba.remove(200)",
        "    except ValueError:",
        "        print('remove-caught')",
        "    try:",
        "        ba.insert(0, 300)",
        "    except ValueError:",
        "        print('insert-caught')",
        "",
    ]
)


def test_insert_remove_reverse_in_place(tmp_path: Path) -> None:
    # The clamping insert, the first-occurrence remove, and the reverse all
    # mutate in place - the alias observes every one.
    assert _run(tmp_path, "ba_mutate2.py", MUTATE2) == _oracle(MUTATE2)


PREFIX = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'HTTP/1.1 200 OK')",
        "    print(ba.startswith(b'HTTP'))",
        "    print(ba.startswith(b'GET'))",
        "    print(ba.endswith(b'OK'))",
        "    print(ba.endswith(b'x'))",
        "    print(ba.startswith(b''))",
        "    print(ba.endswith(b''))",
        "    print(bytearray().startswith(b'x'))",
        "    print(bytearray().startswith(b''))",
        "    print(ba.startswith(bytearray(b'HTTP')))",
        "    print(ba.endswith(bytearray(b'OK')))",
        "    print(ba.startswith(b'HTTP/1.1 200 OK'))",
        "    print(ba.startswith(b'HTTP/1.1 200 OK '))",
        "",
    ]
)


def test_startswith_endswith_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_prefix.py", PREFIX) == _oracle(PREFIX)


SPLICE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'hello world')",
        "    alias = ba",
        "    ba[0:5] = b'HELLO'",
        "    print(len(alias))",
        "    print(alias[0])",
        "    ba[6:] = b'WORLD!'",
        "    print(len(alias))",
        "    print(alias[10])",
        "    ba[0:0] = b'>>'",
        "    print(len(alias))",
        "    print(alias[0])",
        "    print(alias[2])",
        "    ba[0:2] = b''",
        "    print(len(alias))",
        "    print(alias[0])",
        "    src = bytearray(b'xy')",
        "    ba[0:2] = src",
        "    print(alias[0])",
        "    print(alias[1])",
        "    ba[-3:] = b'END'",
        "    print(alias[len(alias) - 1])",
        "    big = bytearray(b'abcdefgh')",
        "    big[2:6] = b'123456789'",
        "    print(len(big))",
        "    print(big[0])",
        "    print(big[10])",
        "",
    ]
)


def test_slice_write_splices_in_place(tmp_path: Path) -> None:
    # `ba[a:b] = x` replaces the window in place - insertion, deletion,
    # replacement and growth, both source types, the alias observing each.
    assert _run(tmp_path, "ba_splice.py", SPLICE) == _oracle(SPLICE)


CONTAINS = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'abc')",
        "    print(97 in ba)",
        "    print(120 in ba)",
        "    print(b'ab' in ba)",
        "    print(b'x' in ba)",
        "    print(b'' in ba)",
        "    print(bytearray(b'bc') in ba)",
        "    print(120 not in ba)",
        "    print(b'x' not in ba)",
        "    print(b'' in bytearray())",
        "    print(97 in bytearray())",
        "    try:",
        "        print(300 in ba)",
        "    except ValueError:",
        "        print('ve-caught')",
        "",
    ]
)


def test_contains_byte_exact(tmp_path: Path) -> None:
    # `x in ba` is the substring test for the bytes-like needles and the
    # byte membership for the int needle - the range ValueError included.
    assert _run(tmp_path, "ba_contains.py", CONTAINS) == _oracle(CONTAINS)


TRANSFORM = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'  Hello  ')",
        "    u = ba.upper()",
        "    print(u[0])",
        "    print(len(u))",
        "    l = ba.lower()",
        "    print(l[2])",
        "    c = ba.copy()",
        "    ba[0] = 88",
        "    print(c[0])",
        "    print(ba.strip()[0])",
        "    print(len(ba.strip()))",
        "    print(len(bytearray(b'  x  ').lstrip()))",
        "    print(len(bytearray(b'  x  ').rstrip()))",
        "    print(bytearray(b'xyzzyx').strip(b'xy')[0])",
        "    print(len(bytearray(b'xyzzyx').strip(b'xy')))",
        "    print(len(bytearray(b'abxyab').lstrip(b'ab')))",
        "    print(len(bytearray(b'abxyab').rstrip(b'ab')))",
        "    h = bytearray([255, 0, 16]).hex()",
        "    print(h)",
        "    print(len(h))",
        "",
    ]
)


def test_transform_family_byte_exact(tmp_path: Path) -> None:
    # upper/lower/strip answer fresh bytearrays - the copy never observes
    # the source's writes; hex answers the str digest.
    assert _run(tmp_path, "ba_transform.py", TRANSFORM) == _oracle(TRANSFORM)


SPLIT = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'a,b,,c')",
        "    parts = ba.split(b',')",
        "    print(len(parts))",
        "    for piece in parts:",
        "        print(len(piece))",
        "    print(len(bytearray(b'').split(b',')))",
        "    print(len(bytearray(b'aaa').split(b'aa')))",
        "    print(len(bytearray(b'a,b,c,d').split(b',', 2)))",
        "    print(len(bytearray(b'a,b,c,d').split(b',', 0)))",
        "    print(len(bytearray(b'abc').split(b'x')))",
        "    nb = bytearray(b'x-y-z')",
        "    for piece in nb.split(bytearray(b'-')):",
        "        print(len(piece))",
        "",
    ]
)

RSPLIT = "\n".join(
    [
        "def main() -> None:",
        "    print(len(bytearray(b'aaa').rsplit(b'aa')))",
        "    ba = bytearray(b'a,b,,c')",
        "    parts = ba.rsplit(b',')",
        "    print(len(parts))",
        "    for piece in parts:",
        "        print(len(piece))",
        "    print(len(bytearray(b'a,b,c,d').rsplit(b',', 2)))",
        "    print(len(bytearray(b'a,b,c,d').rsplit(b',', 0)))",
        "    for piece in bytearray(b'x-y-z').rsplit(bytearray(b'-'), 1):",
        "        print(len(piece))",
        "",
    ]
)

SPLIT_CONTENT = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'ab,cd,ef')",
        "    parts = ba.split(b',')",
        "    print(parts[0][0])",
        "    print(parts[1][1])",
        "    print(parts[2][0])",
        "    parts[0][0] = 90",
        "    print(ba[0])",
        "    print(parts[0][0])",
        "    ba[1] = 90",
        "    print(parts[0][1])",
        "",
    ]
)

SPLIT_EDGE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'abc')",
        "    try:",
        "        ba.split(bytearray(b''))",
        "        print('no raise')",
        "    except ValueError:",
        "        print('caught')",
        "    print(len(bytearray(b'a,b').split(b',', -1)))",
        "    print(len(bytearray(b'ab').rsplit(b'ab')))",
        "    print(len(bytearray(b'ab').split(b'ab')))",
        "",
    ]
)


def test_split_byte_exact(tmp_path: Path) -> None:
    # split answers fresh bytearray pieces in a list; iterating the result
    # compiles native too (the for gate admits the bytearray element).
    assert _run(tmp_path, "ba_split.py", SPLIT) == _oracle(SPLIT)


def test_rsplit_byte_exact(tmp_path: Path) -> None:
    # rsplit scans non-overlapping from the right - the right-greedy match
    # set differs from the forward scan on overlapping needles.
    assert _run(tmp_path, "ba_rsplit.py", RSPLIT) == _oracle(RSPLIT)


def test_split_pieces_are_independent_copies(tmp_path: Path) -> None:
    # Mutating a piece never reaches the source or a sibling, and the
    # source's later writes never reach the pieces - CPython's copy semantics.
    assert _run(tmp_path, "ba_split_content.py", SPLIT_CONTENT) == _oracle(SPLIT_CONTENT)


def test_split_edges_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "ba_split_edge.py", SPLIT_EDGE) == _oracle(SPLIT_EDGE)


def test_split_memory_flat_at_scale(tmp_path: Path) -> None:
    # 20k rounds of split plus piece reads: the pieces and the result list
    # count in the teardown, so the hot loop holds memory flat.
    source = "\n".join(
        [
            "def main() -> None:",
            "    total = 0",
            "    for _ in range(20000):",
            "        ba = bytearray(b'a,b,c,d,e')",
            "        parts = ba.split(b',')",
            "        for piece in parts:",
            "            total += len(piece)",
            "    print(total)",
            "",
        ]
    )
    path = write_case(tmp_path, "ba_split_scale.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)


REPLACE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'a-b-a-b')",
        "    out = ba.replace(b'a', b'xy')",
        "    print(len(out))",
        "    print(out[0], out[1], out[2])",
        "    print(ba[0])",
        "    print(len(bytearray(b'aaa').replace(b'aa', b'b')))",
        "    print(len(bytearray(b'abc').replace(b'x', b'yy')))",
        "    print(len(bytearray(b'ab').replace(b'', b'zz')))",
        "    print(len(bytearray(b'aaaa').replace(b'a', b'bb', 2)))",
        "    print(len(bytearray(b'aaaa').replace(b'a', b'b', 0)))",
        "    mixed = bytearray(b'1,2,3')",
        "    print(len(mixed.replace(bytearray(b','), b';')))",
        "    print(len(mixed.replace(b',', bytearray(b'<>'))))",
        "    print(len(mixed.replace(bytearray(b','), bytearray(b';'))))",
        "    out[0] = 65",
        "    print(ba[0])",
        "",
    ]
)


def test_replace_byte_exact(tmp_path: Path) -> None:
    # replace answers a fresh bytearray - never in place - across the empty
    # needle interleave, the count cap and the four needle marshalling mixes.
    assert _run(tmp_path, "ba_replace.py", REPLACE) == _oracle(REPLACE)


def test_replace_memory_flat_at_scale(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> None:",
            "    total = 0",
            "    for _ in range(20000):",
            "        ba = bytearray(b'a,b,c')",
            "        out = ba.replace(b',', b'..')",
            "        total += len(out)",
            "    print(total)",
            "",
        ]
    )
    path = write_case(tmp_path, "ba_replace_scale.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)


INT_NEEDLE = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'hello world')",
        "    print(ba.find(119))",
        "    print(ba.rfind(111))",
        "    print(ba.count(108))",
        "    print(ba.index(104))",
        "    print(bytearray(b'abc').find(120))",
        "    print(bytearray(b'aaxaa').count(97, 1, 4))",
        "    print(bytearray(b'abab').rindex(98))",
        "    try:",
        "        bytearray(b'ab').find(300)",
        "        print('no raise')",
        "    except ValueError:",
        "        print('caught')",
        "    try:",
        "        bytearray(b'ab').index(122)",
        "        print('no raise')",
        "    except ValueError:",
        "        print('caught')",
        "",
    ]
)


def test_int_needle_scans_byte_exact(tmp_path: Path) -> None:
    # find/rfind/index/rindex/count with the byte-value int needle: the
    # one-byte scan with CPython's range ValueError, the index family
    # raising on the miss.
    assert _run(tmp_path, "ba_intscan.py", INT_NEEDLE) == _oracle(INT_NEEDLE)


WS_SPLIT = "\n".join(
    [
        "def main() -> None:",
        "    ba = bytearray(b'  a b  c ')",
        "    parts = ba.split()",
        "    print(len(parts))",
        "    for piece in parts:",
        "        print(len(piece))",
        "    print(len(bytearray(b'   ').split()))",
        "    print(len(bytearray(b'').split()))",
        "    print(len(bytearray(b'   ').split(None, 0)))",
        "    print(len(bytearray(b'  a  ').split(None, 0)))",
        "    print(len(bytearray(b'   ').rsplit(None, 0)))",
        "    print(len(bytearray(b'  a  ').rsplit(None, 0)))",
        "    print(len(bytearray(b'  a b  c ').split(None, 1)))",
        "    print(len(bytearray(b'  a b  c ').rsplit(None, 1)))",
        "    print(len(bytearray(b'x').split()))",
        "    ws = bytearray(b'a\\tb\\nc')",
        "    print(len(ws.split()))",
        "",
    ]
)


def test_whitespace_split_byte_exact(tmp_path: Path) -> None:
    # The no-separator form scans ASCII whitespace words; the maxsplit-zero
    # edges strip one side only, and the all-whitespace input answers the
    # empty list, not one empty piece.
    assert _run(tmp_path, "ba_wssplit.py", WS_SPLIT) == _oracle(WS_SPLIT)


def test_memory_flat_at_scale(tmp_path: Path) -> None:
    # 20k rounds of constructor plus read: a leak in the teardown would
    # grow the peak linearly with the rounds; the counted object frees, so
    # the shape completes byte-exact instead of exhausting memory. The RSS
    # measurement itself rides the PR validation.
    source = "\n".join(
        [
            "def main() -> None:",
            "    total = 0",
            "    for _ in range(20000):",
            "        ba = bytearray([1, 2, 3, 4])",
            "        total += ba[0]",
            "    print(total)",
            "",
        ]
    )
    path = write_case(tmp_path, "ba_scale.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)


def _peak_capped(binary: Path, cap_mb: int) -> int:
    def preexec() -> None:
        cap = cap_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    proc = subprocess.run([str(binary)], capture_output=True, preexec_fn=preexec)
    return proc.returncode


def test_copy_constructor_read_memory_flat_at_scale(tmp_path: Path) -> None:
    # Issue #2503's exact trap: the result IS read, so dead-store elision
    # cannot hide the counting imbalance. 100k rounds of a 256-byte copy
    # leak about 33 MB when the receiver/read positions escape the owner;
    # the counted emission holds near 2 MB, so the 20 MB cap is decisive.
    source = "\n".join(
        [
            "def main() -> None:",
            "    seed = bytearray(256)",
            "    total = 0",
            "    for _ in range(100000):",
            "        ba2 = bytearray(seed)",
            "        total += ba2[0]",
            "    print(total)",
            "",
        ]
    )
    path = write_case(tmp_path, "ba_copy_scale.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)
    assert _peak_capped(tmp_path / "main", 20) == 0
