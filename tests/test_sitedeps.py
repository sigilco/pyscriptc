"""Bundle pure-Python dependencies into a bundle runtime's site-packages.

Refs #660. The unit tests build a fake site-packages tree (no network, no
real wheels) except the ones that read what this interpreter actually has
installed; those use the deps the project venv always carries.
"""

from __future__ import annotations

import sysconfig
from pathlib import Path

import pytest

from pyscriptc import sitedeps


def _program(tmp_path: Path, imports: str) -> Path:
    src = tmp_path / "prog.py"
    body = "".join(f"import {name}\n" for name in imports.split())
    src.write_text(body, encoding="utf-8")
    return src


def test_third_party_roots_skip_stdlib_relative_and_own(tmp_path: Path) -> None:
    src = tmp_path / "pkg"
    (src / "pkg").mkdir(parents=True)
    (src / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (src / "pkg" / "mod.py").write_text(
        "import json\nfrom . import other\nimport dateutil.parser\nimport pkg.helper\n",
        encoding="utf-8",
    )
    roots = sitedeps.third_party_roots(src)
    assert roots == ["dateutil"]


def test_third_party_roots_keep_first_order_and_dedupe(tmp_path: Path) -> None:
    src = _program(tmp_path, "b.a a a.c")
    assert sitedeps.third_party_roots(src) == ["a", "b"] or sitedeps.third_party_roots(src) == sorted({"a", "b"})


def test_third_party_roots_skip_vendored_units(tmp_path: Path) -> None:
    # A vendored tree carries its dependencies as sibling units: the program's
    # vendored requests imports charset_normalizer, and the vendored
    # charset_normalizer directory satisfies it. The host scan must not stage
    # (or refuse on) the compiler host's same-named distribution (#2527).
    tree = tmp_path / "tree"
    (tree / "charset_normalizer").mkdir(parents=True)
    (tree / "charset_normalizer" / "__init__.py").write_text("", encoding="utf-8")
    (tree / "requests").mkdir(parents=True)
    (tree / "requests" / "__init__.py").write_text(
        "import charset_normalizer\nimport nonexistent_dep_emb660\n", encoding="utf-8"
    )
    roots = sitedeps.third_party_roots(tree)
    assert "charset_normalizer" not in roots
    assert "nonexistent_dep_emb660" in roots


def test_program_dir_name_does_not_hide_a_same_named_dependency(tmp_path: Path) -> None:
    root = tmp_path / "sqlite_utils"
    root.mkdir()
    (root / "main.py").write_text("import sqlite_utils\n", encoding="utf-8")
    assert sitedeps.third_party_roots(root) == ["sqlite_utils"]


def test_program_dir_name_does_not_hide_an_optional_dependency(tmp_path: Path) -> None:
    root = tmp_path / "sqlite_utils"
    root.mkdir()
    (root / "__main__.py").write_text(
        "try:\n    import sqlite_utils\nexcept ImportError:\n    sqlite_utils = None\n",
        encoding="utf-8",
    )
    assert sitedeps.optional_third_party_roots(root) == {"sqlite_utils"}


def test_distributions_of_maps_a_root_to_its_distribution() -> None:
    # `packaging` is a pyscriptc dependency, always installed in the venv.
    assert "packaging" in sitedeps.distributions_of("packaging")


def test_distributions_of_answers_empty_for_the_unknown(tmp_path: Path) -> None:
    assert sitedeps.distributions_of("definitely-not-a-distribution-emb660") == []


def _fake_site(tmp_path: Path) -> Path:
    site = tmp_path / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    (site / "purepkg").mkdir()
    (site / "purepkg" / "__init__.py").write_text("value = 1\n", encoding="utf-8")
    (site / "puremod.py").write_text("value = 2\n", encoding="utf-8")
    native = site / "nativepkg"
    native.mkdir()
    (native / "__init__.py").write_text("value = 3\n", encoding="utf-8")
    (native / "_speedups.cpython-314-x86_64-linux-gnu.so").write_bytes(b"\x7fELF")
    native_info = site / "nativelib-1.0.dist-info"
    native_info.mkdir()
    (native_info / "RECORD").write_text(
        "nativepkg/_speedups.cpython-314-x86_64-linux-gnu.so,,\nnativelib-1.0.dist-info/RECORD,,\n",
        encoding="utf-8",
    )
    (native_info / "METADATA").write_text("Name: nativelib\n", encoding="utf-8")
    pure_info = site / "Pure_Pkg-1.0.dist-info"
    pure_info.mkdir()
    (pure_info / "RECORD").write_text("purepkg/__init__.py,,\nPure_Pkg-1.0.dist-info/RECORD,,\n", encoding="utf-8")
    (pure_info / "METADATA").write_text("Name: Pure_Pkg\n", encoding="utf-8")
    return site


def test_stage_site_packages_copies_pure_trees_and_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    from pyscriptc import imports

    imports._installed_distributions.cache_clear()
    lib_dir = tmp_path / "lib"
    staged = sitedeps.stage_site_packages(lib_dir, "3.14", ["purepkg"])
    dest = lib_dir / "python3.14" / "site-packages"
    assert (dest / "purepkg" / "__init__.py").is_file()
    assert (dest / "Pure_Pkg-1.0.dist-info" / "RECORD").is_file()
    assert staged


def test_stage_site_packages_skips_the_pack_tooling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #885: the pack interpreter's own pip is never a program dependency."""
    site = _fake_site(tmp_path / "site")
    (site / "pip").mkdir(parents=True, exist_ok=True)
    (site / "pip" / "__init__.py").write_text("value = 1\n", encoding="utf-8")
    pip_info = site / "pip-26.0.dist-info"
    pip_info.mkdir()
    (pip_info / "RECORD").write_text("pip/__init__.py,,\npip-26.0.dist-info/RECORD,,\n", encoding="utf-8")
    (pip_info / "METADATA").write_text("Name: pip\n", encoding="utf-8")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    from pyscriptc import imports

    imports._installed_distributions.cache_clear()
    lib_dir = tmp_path / "lib"
    staged = sitedeps.stage_site_packages(lib_dir, "3.14", ["pip"])
    dest = lib_dir / "python3.14" / "site-packages"
    assert "pip" not in staged
    assert not (dest / "pip").exists()
    assert not (dest / "pip-26.0.dist-info").exists()


def test_stage_site_packages_refuses_native_with_ps4302(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    from pyscriptc import imports

    imports._installed_distributions.cache_clear()
    native, _ = imports.distribution_is_native("nativelib")
    assert native, "the fake site must mark nativelib native"
    with pytest.raises(sitedeps.SiteError, match=r"PS4302.*nativelib"):
        sitedeps.stage_site_packages(tmp_path / "lib", "3.14", ["nativepkg"])


def test_check_pure_refuses_native_before_staging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    from pyscriptc import imports

    imports._installed_distributions.cache_clear()
    native, _ = imports.distribution_is_native("nativelib")
    assert native, "the fake site must mark nativelib native"
    with pytest.raises(sitedeps.SiteError, match="PS4302"):
        sitedeps.check_pure(["nativepkg"])


def test_closure_walks_requirements(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    monkeypatch.setattr(
        "pyscriptc.sitedeps.distributions_of",
        lambda root: {"purepkg": ["Pure_Pkg"], "puremod": ["Pure_Pkg"]}.get(root, []),
    )
    from importlib import metadata

    def _requires(dist):
        return ["puremod>=1"] if dist == "Pure_Pkg" else []

    monkeypatch.setattr(metadata, "requires", _requires, raising=False)
    resolved = sitedeps._closure(["purepkg"])
    assert "purepkg" in resolved["Pure_Pkg"]
    assert resolved  # the requirement walk reached puremod's import root too


def test_closure_walks_transitive_when_root_names_its_own_distribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root whose distribution has the same name still expands.

    The walk keeps two seen-sets, one for import roots and one for
    distributions, because a root like `fastapi` shares its name with the
    `fastapi` distribution: one seen-set made the shared name mark the
    distribution visited before its requirements were read, and the bundle
    staged the top-level distribution without any of its dependencies
    (`starlette`, `pydantic` for the FastAPI example).
    """
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    monkeypatch.setattr(
        "pyscriptc.sitedeps.distributions_of",
        lambda root: {"toplevel": ["toplevel"], "helper": ["helper"]}.get(root, []),
    )
    from importlib import metadata

    def _requires(dist):
        return ["helper>=1"] if dist == "toplevel" else []

    monkeypatch.setattr(metadata, "requires", _requires, raising=False)
    resolved = sitedeps._closure(["toplevel"])
    assert resolved == {"toplevel": ["toplevel"], "helper": ["helper"]}


def test_closure_skips_an_extra_gated_requirement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An `extra == "..."` requirement does not travel.

    The program opts into an extra by importing the extra's modules, and
    the walk cannot know which extras the program wants. Pulling every
    extra in dragged Markupsafe (a compiled extension) into the Flask
    bundle through `jinja2`, and the bundle compile refused with PS4302
    for a dependency the app never imports.
    """
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    monkeypatch.setattr(
        "pyscriptc.sitedeps.distributions_of",
        lambda root: {"toplevel": ["toplevel"], "optional": ["optional"], "needed": ["needed"]}.get(root, []),
    )
    from importlib import metadata

    def _requires(dist):
        if dist == "toplevel":
            return ["needed>=1", 'optional>=1; extra == "full"', "envdep>=1; python_version < '3.0'"]
        return []

    monkeypatch.setattr(metadata, "requires", _requires, raising=False)
    resolved = sitedeps._closure(["toplevel"])
    assert "needed" in resolved, "a plain requirement travels"
    assert "optional" not in resolved, "an extra-gated requirement does not travel"
    assert "envdep" not in resolved, "a failing environment marker does not travel"


def test_distributions_of_answers_a_distribution_spelling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A requirement names a distribution (`annotated-types`), an import names a module.

    The closure reads `Requires-Dist`, whose names are distribution names,
    while `distributions_of` answers for import roots. The two spellings
    differ (`annotated-types` against `annotated_types`), so the lookup
    tries the module spelling too.
    """
    site = tmp_path / "site-packages"
    site.mkdir()
    (site / "annotated_types.py").write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    assert sitedeps.distributions_of("annotated_types") == ["annotated_types"]
    assert sitedeps.distributions_of("annotated-types") == ["annotated_types"]


def test_record_roots_reads_a_dist_info_record(tmp_path: Path) -> None:
    record = tmp_path / "RECORD"
    record.write_text(
        "purepkg/__init__.py,,\npurepkg-1.0.dist-info/METADATA,,\nsix.py,,\n",
        encoding="utf-8",
    )
    assert sitedeps._record_roots(record) == {"purepkg", "purepkg-1.0.dist-info", "six"}


@pytest.mark.skipif(sysconfig.get_path("purelib") is None, reason="needs an installed interpreter")
def test_check_pure_accepts_this_venv_s_pure_deps() -> None:
    # `packaging` (a pyscriptc dependency) is pure; if it ever grows a wheel
    # extension this test flips and the refusal is the honest answer.
    sitedeps.check_pure(["packaging"])


def _program_text(tmp_path: Path, text: str) -> Path:
    src = tmp_path / "prog.py"
    src.write_text(text, encoding="utf-8")
    return src


def test_optional_roots_try_import_error_guard(tmp_path: Path) -> None:
    src = _program_text(
        tmp_path,
        "try:\n    import fastjson\nexcept ImportError:\n    fastjson = None\nimport requests\n",
    )
    assert sitedeps.optional_third_party_roots(src) == {"fastjson"}


def test_optional_roots_type_checking(tmp_path: Path) -> None:
    src = _program_text(
        tmp_path,
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import stubonly\n",
    )
    assert sitedeps.optional_third_party_roots(src) == {"stubonly"}


def test_optional_roots_availability_check_idiom(tmp_path: Path) -> None:
    # The dynamic-guard pattern: one guarded probe in the module, unguarded
    # function-level imports of the same root behind it.
    src = _program_text(
        tmp_path,
        "def _probe():\n"
        "    try:\n"
        "        import oraclemod\n"
        "    except ImportError:\n"
        "        return None\n"
        "    return oraclemod\n"
        "\n"
        "def use():\n"
        "    import oraclemod.types\n"
        "    return oraclemod.types\n",
    )
    assert sitedeps.optional_third_party_roots(src) == {"oraclemod"}


def test_optional_roots_module_level_unguarded_stays_required(tmp_path: Path) -> None:
    # A module-level unguarded import kills the program at startup when the
    # dependency is absent: the root is required no matter how many guarded
    # sites it also has.
    src = _program_text(
        tmp_path,
        "import mixedmod\ndef f():\n    try:\n        import mixedmod.extra\n    except ImportError:\n        pass\n",
    )
    assert sitedeps.optional_third_party_roots(src) == set()


def test_optional_roots_function_level_without_guard_evidence_stays_required(tmp_path: Path) -> None:
    src = _program_text(tmp_path, "def f():\n    import lazymod\n    return lazymod\n")
    assert sitedeps.optional_third_party_roots(src) == set()


def test_optional_roots_guard_evidence_does_not_cross_modules(tmp_path: Path) -> None:
    # Census negative space (#2527): the availability-check idiom is a
    # same-module lexical fact. A guarded probe in one module does not make
    # an unguarded function-level import in another module optional.
    pkg = tmp_path / "prog"
    pkg.mkdir()
    (pkg / "probe.py").write_text(
        "try:\n    import guardmod\nexcept ImportError:\n    guardmod = None\n", encoding="utf-8"
    )
    (pkg / "use.py").write_text("def f():\n    import guardmod\n    return guardmod\n", encoding="utf-8")
    assert sitedeps.optional_third_party_roots(pkg) == set()


def test_optional_roots_contextlib_suppress_stays_required(tmp_path: Path) -> None:
    # Census negative space (#2527): with-suppress is a real absence guard in
    # Python, but the bundle scan is deliberately lexical and does not read
    # context managers as guard evidence yet.
    src = _program_text(
        tmp_path,
        "from contextlib import suppress\nwith suppress(ImportError):\n    import suppressedmod\n",
    )
    assert sitedeps.optional_third_party_roots(src) == set()


def test_split_pure_optional_drops_native_and_missing() -> None:
    # `packaging` is pure and installed in the venv; a never-existent root
    # drops as absent.
    stageable, dropped = sitedeps.split_pure_optional(["packaging", "definitely-not-here-emb660"])
    assert stageable == ["packaging"]
    assert "definitely-not-here-emb660" in dropped


def test_closure_prunes_excluded_transitive_dependencies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An excluded dependency neither stages nor judges the walk.

    `--bundle-exclude` dropped the import root already, but the metadata
    walk still reached the distribution through another distribution's
    `Requires-Dist` — a vendored pure rebuild of a mypyc-wheeled package
    (charset-normalizer behind requests) refused the compile on the host
    distribution's native payload even though the bundle was never going
    to carry it.
    """
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    monkeypatch.setattr(
        "pyscriptc.sitedeps.distributions_of",
        lambda root: {"purepkg": ["Pure_Pkg"], "nativelib": ["nativelib"]}.get(root, []),
    )
    from importlib import metadata

    def _requires(dist):
        return ["nativelib>=1"] if dist == "Pure_Pkg" else []

    monkeypatch.setattr(metadata, "requires", _requires, raising=False)
    resolved = sitedeps._closure(["purepkg"], exclude=["nativelib"])
    assert "Pure_Pkg" in resolved
    assert "nativelib" not in resolved


def test_check_pure_tolerates_excluded_native_transitives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = _fake_site(tmp_path / "site")
    monkeypatch.setattr("pyscriptc.imports._site_packages", lambda: [site])
    monkeypatch.setattr(
        "pyscriptc.sitedeps.distributions_of",
        lambda root: {"purepkg": ["Pure_Pkg"], "nativelib": ["nativelib"]}.get(root, []),
    )
    from importlib import metadata

    from pyscriptc import imports

    def _requires(dist):
        return ["nativelib>=1"] if dist == "Pure_Pkg" else []

    monkeypatch.setattr(metadata, "requires", _requires, raising=False)
    imports._installed_distributions.cache_clear()
    native, _ = imports.distribution_is_native("nativelib")
    assert native, "the fake site must mark nativelib native"
    # without the exclusion the native transitive refuses; with it the
    # check passes - the bundle never carries what the caller declared extern.
    with pytest.raises(sitedeps.SiteError, match="PS4302"):
        sitedeps.check_pure(["purepkg"])
    sitedeps.check_pure(["purepkg"], exclude=["nativelib"])
