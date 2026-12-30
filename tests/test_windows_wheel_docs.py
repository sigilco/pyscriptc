# SPDX-License-Identifier: Apache-2.0
"""The Windows wheel support statement stays consistent across install docs."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATEMENT_PARTS = (
    "pure-Python `py3-none-any` wheel",
    "`win_amd64` or `win_arm64`",
    "compiles a fixture through the ziglang wheel",
    "not yet verified on Windows arm64",
)
DOCS = (
    "README.md",
    "docs/getting-started.md",
    "packaging/README.md",
)


def test_windows_wheel_support_statement_is_consistent() -> None:
    for name in DOCS:
        text = (ROOT / name).read_text(encoding="utf-8")
        for part in STATEMENT_PARTS:
            assert part in text, f"{name} missing {part}"
