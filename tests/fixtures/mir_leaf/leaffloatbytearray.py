def parse() -> float:
    raw = bytearray([49, 50, 46, 51])
    return float(raw)


print(parse())
