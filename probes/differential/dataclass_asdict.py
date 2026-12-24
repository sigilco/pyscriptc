"""The differential probe for dataclasses.asdict (AGENTS.md rule)."""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Inner:
    label: str
    score: float


@dataclass(frozen=True)
class Outer:
    x: int
    name: str
    inner: Inner
    tags: list[str]
    weights: dict[str, int]
    nums: list[int]
    ok: bool
    ratio: float


d = asdict(Outer(1, "origin", Inner("a", 0.5), ["x", "y"], {"k": 7}, [1, 2, 3], True, 1.25))
print(d)
print(sorted(d.keys()))
print(d["x"], d["name"], d["ratio"])
print(d["inner"])
