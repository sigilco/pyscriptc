# SPDX-License-Identifier: Apache-2.0
"""The bundle runtime target descriptor (issue #1461): lock rows, tag order, markers."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from packaging.markers import default_environment

from pyscriptc import embed
from pyscriptc.bundletarget import BundleTarget, BundleTargetError, target_from_lock

MACOS = BundleTarget("macos-arm64", "cpython", "3.14.9", "cp314", "macos", "arm64", macos_floor="11.0")
LINUX = BundleTarget("linux-x86_64", "cpython", "3.14.9", "cp314", "linux", "x86_64", libc="glibc", libc_floor="2.17")


def tag_strings(target: BundleTarget) -> list[str]:
    return [str(tag) for tag in target.wheel_tags()]


@pytest.mark.parametrize("expected", [MACOS, LINUX], ids=["macos", "linux"])
def test_packaged_lock_rows_describe_their_targets(expected: BundleTarget) -> None:
    assert target_from_lock(embed.read_lock(), expected.platform) == expected


def test_every_locked_runtime_row_is_a_described_target() -> None:
    lock = embed.read_lock()
    for platform_key in lock["runtime"][lock["cpython"]]:
        assert target_from_lock(lock, platform_key).platform == platform_key


def test_standard_runtime_tag_order() -> None:
    tags = tag_strings(MACOS)
    assert tags[0] == "cp314-cp314-macosx_11_0_arm64"
    order = [
        "cp314-cp314-macosx_11_0_arm64",
        "cp314-abi3-macosx_11_0_arm64",
        "cp311-abi3-macosx_11_0_arm64",
        "cp39-abi3-macosx_11_0_arm64",
        "py314-none-macosx_11_0_arm64",
        "cp314-none-any",
        "py3-none-any",
    ]
    assert sorted(order, key=tags.index) == order
    assert "cp314-cp314-macosx_11_0_universal2" in tags
    assert not [tag for tag in tags if "cp314t" in tag or "abi3t" in tag or tag.startswith("cp315")]
    assert "cp314-cp314-macosx_12_0_arm64" not in tags


def test_free_threaded_runtime_takes_no_abi3_wheel() -> None:
    target = dataclasses.replace(MACOS, abi="cp314t")
    tags = tag_strings(target)
    assert target.free_threaded and not MACOS.free_threaded
    assert tags[0] == "cp314-cp314t-macosx_11_0_arm64"
    assert "cp314-cp314-macosx_11_0_arm64" not in tags
    assert not [tag for tag in tags if tag.split("-")[1] == "abi3"]


def test_glibc_platforms_stop_at_the_floor() -> None:
    platforms = LINUX.platform_tags()
    assert platforms[:3] == ("manylinux_2_17_x86_64", "manylinux2014_x86_64", "manylinux_2_16_x86_64")
    assert platforms[-2:] == ("manylinux_2_5_x86_64", "manylinux1_x86_64")
    assert platforms.index("manylinux2010_x86_64") == platforms.index("manylinux_2_12_x86_64") + 1
    assert "manylinux_2_18_x86_64" not in platforms
    assert "linux_x86_64" not in platforms
    assert not [p for p in platforms if p.startswith("musllinux")]


def test_arm64_glibc_and_musl_platforms() -> None:
    arm = dataclasses.replace(LINUX, platform="linux-arm64", arch="arm64", libc_floor="2.18")
    assert arm.platform_tags() == ("manylinux_2_18_aarch64", "manylinux_2_17_aarch64", "manylinux2014_aarch64")
    musl = dataclasses.replace(LINUX, libc="musl", libc_floor="1.2")
    assert musl.platform_tags() == ("musllinux_1_2_x86_64", "musllinux_1_1_x86_64", "musllinux_1_0_x86_64")


def test_marker_environment_leaves_nothing_to_the_host() -> None:
    """`packaging` fills a missing variable from the running interpreter."""
    for target in (MACOS, LINUX):
        assert set(target.marker_environment()) == set(default_environment())


def test_marker_environment_values() -> None:
    linux_arm = dataclasses.replace(LINUX, platform="linux-arm64", arch="arm64")
    environment = linux_arm.marker_environment()
    assert environment["sys_platform"] == "linux"
    assert environment["platform_system"] == "Linux"
    assert environment["platform_machine"] == "aarch64"
    assert environment["python_version"] == "3.14"
    assert environment["python_full_version"] == "3.14.9"
    assert MACOS.marker_environment()["platform_machine"] == "arm64"
    assert MACOS.marker_environment()["sys_platform"] == "darwin"


@pytest.mark.parametrize(
    ("base", "changes", "names"),
    [
        (MACOS, {"implementation": "pypy"}, "implementation"),
        (MACOS, {"python_version": "3.14"}, "python_version"),
        (MACOS, {"abi": "cp313"}, "abi"),
        (MACOS, {"system": "windows"}, "system"),
        (MACOS, {"arch": "ppc64le"}, "arch"),
        (MACOS, {"macos_floor": None}, "macos_floor"),
        (MACOS, {"libc": "glibc"}, "libc"),
        (LINUX, {"macos_floor": "11.0"}, "macos_floor"),
        (LINUX, {"libc": None}, "libc"),
        (LINUX, {"libc_floor": None}, "libc_floor"),
        (LINUX, {"libc_floor": "3.0"}, "libc_floor"),
        (LINUX, {"libc_floor": "2.4"}, "libc_floor"),
        (LINUX, {"libc": "musl"}, "libc_floor"),
    ],
)
def test_unsupported_descriptor_is_refused(base: BundleTarget, changes: dict[str, Any], names: str) -> None:
    with pytest.raises(BundleTargetError) as info:
        dataclasses.replace(base, **changes)
    assert info.value.code == "PS3105"
    assert f"`{names}`" in info.value.message


def _lock(row: dict[str, str]) -> dict[str, Any]:
    return {"cpython": "3.14.9", "runtime": {"3.14.9": {"macos-arm64": row}}}


def test_unknown_platform_names_the_described_ones() -> None:
    with pytest.raises(BundleTargetError, match="linux-riscv64.*described platforms: linux-x86_64, macos-arm64"):
        target_from_lock(embed.read_lock(), "linux-riscv64")


def test_row_without_a_target_key_names_it() -> None:
    row = {"pbs_asset": "x", "sha256": "y", "implementation": "cpython", "system": "macos", "arch": "arm64"}
    with pytest.raises(BundleTargetError, match="is missing `abi`"):
        target_from_lock(_lock(row), "macos-arm64")


def test_lock_without_a_runtime_table_is_refused() -> None:
    with pytest.raises(BundleTargetError, match="no `cpython` version or no `runtime` table"):
        target_from_lock({"schema": 1}, "macos-arm64")
