# SPDX-License-Identifier: Apache-2.0
"""int.bit_count, bit_length and is_integer, float.is_integer lower scalar.

The scalar numeric methods answer on the register value with no buffer
machinery: bit_count is the popcount of the absolute value, bit_length
its width, is_integer the integrality test. The differential probe
`probes/differential/int_scalar_methods.py` pins the edge values
byte-exact, including INT64_MIN.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container
def test_bit_count_and_length_answer_on_the_absolute_value(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "bits.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print((255).bit_count(), (255).bit_length())",
                "    print((0).bit_count(), (0).bit_length())",
                "    print((-5).bit_count(), (-5).bit_length())",
                "    print((-9223372036854775807 - 1).bit_count())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_is_integer_answers_for_int_and_float(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "isint.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print((42).is_integer(), (3.0).is_integer(), (3.5).is_integer())",
                "    print((1e300).is_integer(), (0.1).is_integer())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_to_bytes_orders_signs_and_raises(tmp_path: Path) -> None:
    """to_bytes carries the order and sign as runtime values; the strict
    raises match CPython's words."""
    path = write_case(
        tmp_path,
        "tobytes.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print((255).to_bytes(2, 'big').hex())",
                "    print((-2).to_bytes(1, 'little', signed=True).hex())",
                "    print((1).to_bytes().hex())",
                "    try:",
                "        (256).to_bytes(1, 'big')",
                "    except OverflowError as e:",
                "        print(e)",
                "    try:",
                "        (-1).to_bytes(2, 'big')",
                "    except OverflowError as e2:",
                "        print(e2)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_bytes_hex_is_two_lowercase_digits_per_byte(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "hexed.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print(b'\\x01\\x02\\xff'.hex())",
                "    print(b''.hex())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_as_integer_ratio_is_n_over_one(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "ratio.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print((7).as_integer_ratio(), (-3).as_integer_ratio(), (0).as_integer_ratio())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_float_ratio_is_the_exact_binary_decomposition(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "fratio.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print((0.1).as_integer_ratio())",
                "    print((123.456).as_integer_ratio(), (-0.75).as_integer_ratio())",
                "    print((0.0).as_integer_ratio(), (2.5).as_integer_ratio(), (1500.0).as_integer_ratio())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_float_ratio_raises_outside_the_int64_range(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "fratio_over.py",
        "\n".join(
            [
                "def run() -> int:",
                "    try:",
                "        print((1e-10).as_integer_ratio())",
                "    except OverflowError:",
                "        print('overflow')",
                "    try:",
                "        print((1e300).as_integer_ratio())",
                "    except OverflowError:",
                "        print('overflow')",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "overflow\noverflow\n0\n"


@pytest.mark.linux_container
def test_float_hex_is_the_exact_binary_decomposition(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "fhex.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print((3.5).hex(), (0.1).hex(), (0.0).hex(), (-0.0).hex())",
                "    print((5e-324).hex(), float('inf').hex(), float('nan').hex())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_int_from_bytes_matches_cpython(tmp_path: Path) -> None:
    # The inverse of to_bytes: byteorder and signed ride as runtime values,
    # the empty input is zero, signed reads the two's-complement bias.
    path = write_case(
        tmp_path,
        "frombytes.py",
        "\n".join(
            [
                "def run() -> int:",
                '    print(int.from_bytes(bytes([1, 0]), "big"), int.from_bytes(bytes([1, 0]), "little"))',
                '    print(int.from_bytes(bytes([255]), "big", signed=True), int.from_bytes(bytes([255]), "big"))',
                '    print(int.from_bytes(bytes(0), "big"))',
                '    print(int.from_bytes(bytes([0, 1]), byteorder="big"))',
                '    print(int.from_bytes(bytes([255, 255, 255]), "little", signed=True))',
                '    print(int.from_bytes(bytes([128]), "little", signed=True))',
                '    print(int.from_bytes(bytes([127]), "big", signed=True))',
                "    return 0",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.stdout == oracle(path, "run")
