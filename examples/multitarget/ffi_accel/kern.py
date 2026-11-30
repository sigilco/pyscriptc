"""The typed core that calls into the external runtime through --ffi."""

import gpuapi


def main() -> None:
    a: list[float] = [1.0, 2.0, 3.0, 4.0]
    b: list[float] = [4.0, 3.0, 2.0, 1.0]
    d: float = gpuapi.dot(a, b)
    print(f"dot(a,b) = {d}")
    scores: list[float] = []
    i: int = 0
    while i < 4:
        scores.append(d - float(i))
        i += 1
    print(f"scored {len(scores)} windows, max {scores[0]}")


if __name__ == "__main__":
    main()
