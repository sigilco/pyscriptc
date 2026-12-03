"""The shared typed core for the multi-tier demo.

One annotated program, three deployment tiers:

  CPU server   pyscriptc compile examples/multitarget/ingest_logic.py --emit bin -o ingest_server
  MCU / wasm   pyscriptc compile examples/multitarget/ingest_logic.py --emit bin \
                 --target wasm32-wasi-musl -o ingest_wasm.wasm
  GPU host     --emit binding (see examples/multitarget/gpu_host.py)

The program keeps to the typed core (annotations on every slot, dict /
list / str / int / float, no imports), so the same file compiles to a
native binary and a WASI module with byte-identical output.
"""


def classify(sensor: str, value: float) -> str:
    if value > 80.0:
        return f"{sensor}:critical"
    if value > 60.0:
        return f"{sensor}:warn"
    return f"{sensor}:ok"


def summarize(readings: list[dict[str, object]]) -> dict[str, object]:
    total: float = 0.0
    critical: int = 0
    for r in readings:
        v: object = r["value"]
        if isinstance(v, float):
            total += v
            if classify(str(r["sensor"]), v).endswith(":critical"):
                critical += 1
    return {"n": len(readings), "mean": total / len(readings), "critical": critical}


def main() -> None:
    print(classify("temp", 84.0))
    print(classify("humidity", 65.0))
    readings: list[dict[str, object]] = [
        {"sensor": "temp", "value": 21.5},
        {"sensor": "temp", "value": 84.0},
        {"sensor": "humidity", "value": 65.0},
    ]
    report: dict[str, object] = summarize(readings)
    print(report["n"], report["mean"], report["critical"])


if __name__ == "__main__":
    main()
