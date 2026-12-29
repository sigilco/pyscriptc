# SPDX-License-Identifier: Apache-2.0

from benchmarks.scaling.opt_spike import markdown_table, rewrite_argv


def test_default_regime_leaves_toolchain_argv_alone() -> None:
    argv = ["zig", "cc", "-O2", "-c", "unit.c", "-o", "unit.o"]
    assert rewrite_argv(argv, "o2-default") == argv


def test_o3_rewrites_compile_not_link() -> None:
    compile_argv = ["zig", "cc", "-O2", "-c", "unit.c", "-o", "unit.o"]
    link_argv = ["zig", "cc", "unit.o", "-o", "program"]
    assert rewrite_argv(compile_argv, "o3") == ["zig", "cc", "-O3", "-c", "unit.c", "-o", "unit.o"]
    assert rewrite_argv(link_argv, "o3") == link_argv


def test_march_native_is_appended_after_the_default_cpu_pin() -> None:
    argv = ["zig", "cc", "-O2", "-march=x86-64-v2", "-c", "unit.c", "-o", "unit.o"]
    rewritten = rewrite_argv(argv, "o3-march-native")
    assert rewritten[-4:] == ["-c", "unit.c", "-o", "unit.o"]
    assert rewritten[:3] == ["zig", "cc", "-O3"]
    assert rewritten[-5] == "-mcpu=native"
    assert rewritten.index("-mcpu=native") > rewritten.index("-march=x86-64-v2")


def test_lto_rewrites_compile_and_link() -> None:
    compile_argv = ["zig", "cc", "-O2", "-c", "unit.c", "-o", "unit.o"]
    link_argv = ["zig", "cc", "program.o", "runtime.o", "-o", "program"]
    rewritten_compile = rewrite_argv(compile_argv, "o3-march-native-lto")
    rewritten_link = rewrite_argv(link_argv, "o3-march-native-lto")
    assert rewritten_compile[-6:-4] == ["-mcpu=native", "-flto"]
    assert rewritten_link[-1] == "-flto"


def test_unrelated_subprocess_argv_is_untouched() -> None:
    argv = ["python", "-m", "pytest", "-q"]
    assert rewrite_argv(argv, "o3-march-native-lto") == argv


def test_markdown_table_includes_cache_and_size_columns() -> None:
    row = {
        "regime": "o2-default",
        "case": "sum_squares",
        "runtime_ms": 1.25,
        "compile_cold_ms": 100,
        "compile_warm_ms": 50,
        "cold_cc_jobs": 76,
        "cache_bytes": 20_000_000,
        "warm_cc_jobs": 1,
        "binary_bytes": 12345,
        "bit_exact": True,
    }
    table = markdown_table([row])
    assert "cc jobs cold/warm" in table
    assert "| sum_squares | o2-default | 1.250 | 1.000x | 100 | 50 | 76/1 | 20.0 | 12345 | yes |" in table


def test_fixed_march_row_is_part_of_the_matrix() -> None:
    argv = ["zig", "cc", "-O2", "-c", "unit.c", "-o", "unit.o"]
    rewritten = rewrite_argv(argv, "o3-march-x86-64-v3")
    assert "-mcpu=x86_64_v3" in rewritten
    assert "-march=native" not in rewritten


def test_clang_spelling_stays_in_march_form() -> None:
    argv = ["clang", "-O2", "-c", "unit.c", "-o", "unit.o"]
    rewritten = rewrite_argv(argv, "o3-march-x86-64-v3")
    assert "-march=x86-64-v3" in rewritten
