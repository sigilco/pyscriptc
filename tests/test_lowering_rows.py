# SPDX-License-Identifier: Apache-2.0
"""The lowering-rows validation gates (issue #2232).

The rows are the declared stdlib surface; the validator cross-checks them
against the wiring, the runtime symbols, and the probes, so a coverage
edit that misses one of the wiring points fails here with the named gate
instead of silently shipping a dead row.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "scripts" / "gen_lowering.py"


def _validate(cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GEN), "validate"],
        capture_output=True,
        text=True,
        cwd=str(cwd),
    )


def test_committed_rows_validate_clean() -> None:
    result = _validate(ROOT)
    assert result.returncode == 0, result.stderr


def test_validator_catches_a_never_emitted_symbol(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "secrets.toml").read_text()
    assert "ps_secrets_token_hex" in rows
    broken = rows.replace("ps_secrets_token_hex", "ps_secrets_token_missing", 1)
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "secrets.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "never-emitted-symbol gate" in result.stderr


def test_generation_is_byte_stable(tmp_path: Path) -> None:
    """Spec gate 5: generating twice yields the same bytes."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    first = gen.generate_module(ROOT / "lowering" / "binascii.toml")
    second = gen.generate_module(ROOT / "lowering" / "binascii.toml")
    assert first == second


def test_committed_generated_module_matches_rows() -> None:
    """The committed _gen_binascii.py is exactly what the rows generate."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    committed = (ROOT / "src" / "pyscriptc" / "restlower" / "_gen_binascii.py").read_text()
    assert committed == gen.generate_module(ROOT / "lowering" / "binascii.toml")


def test_committed_math_registry_module_matches_rows() -> None:
    """The math registry metadata is generated and stays outside restlower."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    rows = ROOT / "lowering" / "math.toml"
    committed = (ROOT / "src" / "pyscriptc" / "_rows_math.py").read_text()
    assert committed == gen.generate_registry_module(rows)
    assert "ROW_SYMBOLS" not in gen.generate_module(rows)
    assert "ROW_BINDABLE" not in gen.generate_module(rows)


def test_dotted_module_rows_emit_importable_python_names() -> None:
    """`urllib.parse` keeps its logical name in IR but sanitizes the artifact name."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    rows = ROOT / "lowering" / "urllib_parse.toml"
    generated = gen.generate_module(rows)
    assert "def _urllib_parse_call" in generated
    assert "def _urllib.parse_call" not in generated
    committed = (ROOT / "src" / "pyscriptc" / "restlower" / "_gen_urllib_parse.py").read_text()
    assert committed == generated


def test_fixed_diagnostic_rows_emit_the_fixed_lane_message() -> None:
    """Migrated fixed-lane rows keep the detailed diagnostic; legacy rows do not move."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "os.toml")
    assert "os.stat argument is {_show(tacc(arg0, 'type'))}, expected str" in generated
    assert 'lo.fail(node, "PS1003", "os.readlink argument is str")' in generated


def test_dict_rows_emit_exact_type_checks() -> None:
    """The container rows keep the fixed lane's detailed dictionary diagnostics."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "urllib_parse.toml")
    assert (
        'if not types_equal(tacc(arg0, "type"), {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "str"}}):'
        in generated
    )
    assert "urllib.parse.urlencode argument is {_show(tacc(arg0, 'type'))}, expected dict[str, str]" in generated
    assert '"value": {"kind": "list", "elem": {"kind": "str"}}' in generated


def test_class_param_rows_emit_exact_class_checks() -> None:
    """Class parameters keep the fixed lane's exact types_equal check."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    time_generated = gen.generate_module(ROOT / "lowering" / "time.toml")
    assert 'if not types_equal(tacc(arg0, "type"), {"kind": "class", "name": "StructTime"}):' in time_generated
    assert "time.mktime argument is {_show(tacc(arg0, 'type'))}, expected StructTime" in time_generated

    datetime_generated = gen.generate_module(ROOT / "lowering" / "datetime.toml")
    assert 'if not types_equal(tacc(arg0, "type"), {"kind": "class", "name": "Date"}):' in datetime_generated
    assert 'if not types_equal(tacc(arg1, "type"), {"kind": "class", "name": "Time"}):' in datetime_generated


def test_validator_rejects_a_class_param_without_a_probe_spelling(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "time.toml").read_text()
    broken = rows.replace('type = "class:StructTime"', 'type = "class:MissingTime"', 1)
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "time.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "has no probe construction spelling" in result.stderr


def test_validator_rejects_an_unknown_diagnostic_spelling(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "secrets.toml").read_text()
    broken = rows.replace('class = "pure"', 'class = "pure"\ndiagnostic = "unknown"', 1)
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "secrets.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "diagnostic 'unknown' is not fixed" in result.stderr


def test_float_rows_emit_the_fixed_lane_widening() -> None:
    """Float parameters take int like the fixed lane: the generated row inserts
    the int-to-float cast before the kind check (issue #2449's ABI rule)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "datetime.toml")
    assert 'if tacc(tacc(arg0, "type"), "kind") == "int":' in generated
    assert "arg0 = _cast_float(arg0, span)" in generated
    assert generated.index("arg0 = _cast_float(arg0, span)") < generated.index(
        'if tacc(tacc(arg0, "type"), "kind") != "float":'
    )


def test_module_lane_rows_validate_but_do_not_emit_the_symbol() -> None:
    """Codec-wave rows keep the module-family ABI implicit, preserving typed IR."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "base64.toml")
    assert "ps_b64_std_encode" not in generated
    assert ', "", span)' in generated
    assert "expected str or bytes" in generated


def test_validator_rejects_an_unknown_lane(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "base64.toml").read_text()
    broken = rows.replace('class = "pure"\nlane = "module"', 'class = "pure"\nlane = "unknown"', 1)
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "base64.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "lane 'unknown' is not abi or module" in result.stderr


def test_math_registry_marks_the_scalar_tail_as_unbound_use_site_rows() -> None:
    """The scalar tail migrates without widening imports or moving declarations."""
    from pyscriptc._rows_math import ROW_BINDABLE, ROW_PREBAKED, ROW_SYMBOLS

    for member in ("ulp", "nextafter", "modf", "frexp", "ldexp", "expm1", "log1p", "fma"):
        assert member in ROW_SYMBOLS
        assert member not in ROW_BINDABLE
        assert member not in ROW_PREBAKED


def test_fixed_math_rows_emit_int_identity_and_intrinsic_shapes() -> None:
    """floor/ceil/trunc keep exact int passthrough; the isnan family stays inline."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "math.toml")
    assert generated.count("        return arg0\n") == 3
    assert 'return lo._abi_call("math", "floor", [arg0], {"kind": "int"}, "", span)' in generated
    assert 'return lo._abi_call("math", "isnan", [arg0], {"kind": "bool"}, "", span)' in generated

    from pyscriptc._rows_math import ROW_BINDABLE, ROW_PREBAKED, ROW_SYMBOLS

    for member in ("floor", "ceil", "trunc"):
        assert member in ROW_BINDABLE
        assert member in ROW_PREBAKED
        assert ROW_SYMBOLS[member]
    for member in ("isnan", "isinf", "isfinite"):
        assert member in ROW_BINDABLE
        assert member not in ROW_PREBAKED
        assert ROW_SYMBOLS[member] == ""


def test_scalar_pair_rows_emit_the_two_half_tuple_shape() -> None:
    """modf/frexp keep the two runtime calls feeding the materialized tuple."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "math.toml")
    for member in ("modf", "frexp"):
        assert f'"{member}.first"' in generated
        assert f'"{member}.second"' in generated
        assert f'"ps_math_{member}_first"' in generated
        assert f'"ps_math_{member}_second"' in generated
    assert generated.count("return lo._materialize_tuple([first, second], span, node)") == 2
    assert '"kind": "int"},\n        "ps_math_frexp_second"' in generated
    committed = (ROOT / "src" / "pyscriptc" / "restlower" / "_gen_math.py").read_text()
    assert committed == generated


def test_hash_constructor_rows_emit_the_streaming_then_fold_shape() -> None:
    """The hash constructors keep the context allocation before the data fold."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "hashlib.toml")
    import ast
    import tomllib

    handwritten = ast.parse((ROOT / "src" / "pyscriptc" / "restlower" / "_hashlib.py").read_text())
    assign = next(
        node.value
        for node in handwritten.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_ALGS"
    )
    rows = tomllib.loads((ROOT / "lowering" / "hashlib.toml").read_text())
    algorithms = {member["name"]: member["algorithm"] for member in rows["member"]}
    assert algorithms == ast.literal_eval(assign)
    for member, algorithm in algorithms.items():
        assert f'"{member}",\n            [_const_int({algorithm}, span)]' in generated
    assert generated.count('"ps_hash_new"') == 22
    assert generated.count('"ps_hash_update"') == 11
    assert generated.count("lo.prelude.append(_assign(h_t, new, span))") == 11
    assert generated.count("lo.prelude.append(_assign(d_t, data, span))") == 11
    first = generated.index("def _lower_md5")
    assert generated.index("new = lo._abi_call", first) < generated.index("_assign(h_t, new, span)", first)
    assert generated.index("_assign(h_t, new, span)", first) < generated.index("_assign(d_t, data, span)", first)
    assert generated.index("_assign(d_t, data, span)", first) < generated.index("_ir.expr_stmt", first)
    committed = (ROOT / "src" / "pyscriptc" / "restlower" / "_gen_hashlib.py").read_text()
    assert committed == generated


def test_validator_rejects_a_hash_constructor_without_an_update_symbol(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "hashlib.toml").read_text()
    broken = rows.replace('update_symbol = "ps_hash_update"\n', "", 1)
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "hashlib.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "a hash-constructor row carries update_symbol" in result.stderr


def test_validator_rejects_an_intrinsic_without_an_emitter_case(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "math.toml").read_text()
    broken = rows.replace('name = "isnan"', 'name = "isnanx"', 1)
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "math.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "an intrinsic row needs its inline emitter case" in result.stderr


def test_fill_rows_emit_the_wave_lane_shape() -> None:
    """The fill rows delegate keyword placement and caller-order pinning to _fill_args."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "re.toml")
    assert 'args = lo._fill_args(node, params, "re.compile")' in generated
    assert 'return lo._abi_call("re", "compile", args, {"kind": "class", "name": "Pattern"}, "", span)' in generated
    assert 'args = lo._fill_args(node, params, "re.sub")' in generated
    assert 'args = lo._fill_args(node, params, "re.split")' in generated
    assert 'return lo._abi_call("re", "sub", args, {"kind": "str"}, "", span)' in generated
    assert '"default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}' in generated
    assert "[args]" not in generated

    urllib_generated = gen.generate_module(ROOT / "lowering" / "urllib_parse.toml")
    assert 'args = lo._fill_args(node, params, "urllib.parse.quote")' in urllib_generated
    assert '"default": {"kind": "const", "value": "/", "type": {"kind": "str"}, "span": span}' in urllib_generated


def test_optional_match_rows_emit_the_hit_then_fill_shape() -> None:
    """search/match/fullmatch keep the two runtime runs and tagged optional cell."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "re.toml")
    for member in ("search", "match", "fullmatch"):
        assert f'args = lo._fill_args(node, params, "re.{member}")' in generated
        assert f'"{member}.hit"' in generated
        assert f'"{member}.make"' in generated
        assert f'"ps_re_{member}_hit"' in generated
        assert f'"ps_re_{member}_make"' in generated
    assert generated.count('opt_t = lo._opt_type(_t_class("Match"), node)') == 3
    assert generated.count("lo.prelude.append(_ir.if_stmt") == 3
    committed = (ROOT / "src" / "pyscriptc" / "restlower" / "_gen_re.py").read_text()
    assert committed == generated


def test_optional_hit_rows_emit_the_scalar_hit_then_fill_shape() -> None:
    """which keeps the positional hit probe and the get fill of the tagged str cell."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_lowering", GEN)
    assert spec is not None and spec.loader is not None
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    generated = gen.generate_module(ROOT / "lowering" / "shutil.toml")
    assert '"which.hit"' in generated
    assert '"which.get"' in generated
    assert '"ps_shutil_which_hit"' in generated
    assert '"ps_shutil_which_get"' in generated
    assert 'opt_t = lo._opt_type(_t_leaf("str"), node)' in generated
    assert 'lo.fail(node, "PS1003", "shutil.which takes str arguments")' in generated
    committed = (ROOT / "src" / "pyscriptc" / "restlower" / "_gen_shutil.py").read_text()
    assert committed == generated


def test_validator_rejects_a_noncontiguous_fill_tail(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "re.toml").read_text()
    sub_start = rows.index('name = "sub"')
    broken = rows[:sub_start] + rows[sub_start:].replace(
        '{ name = "flags", type = "int", default = 0 }', '{ name = "flags", type = "int" }', 1
    )
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "re.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "a fill row's defaults form one contiguous tail" in result.stderr
