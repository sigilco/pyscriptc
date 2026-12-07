"""int.to_bytes: byte orders, sign, widths, and the strict OverflowError and ValueError raises."""


def run() -> None:
    print((255).to_bytes(2, "big").hex())
    print((255).to_bytes(1, "little").hex())
    print((258).to_bytes(2, "big").hex())
    print((0).to_bytes(0, "big").hex())
    print((-1).to_bytes(2, "big", signed=True).hex())
    print((-2).to_bytes(1, "little", signed=True).hex())
    print((1).to_bytes().hex())
    print((1).to_bytes(2).hex())
    print((9223372036854775807).to_bytes(8, "big").hex())
    print((256).to_bytes(2, byteorder="little").hex())
    try:
        (256).to_bytes(1, "big")
    except OverflowError as e:
        print(e)
    try:
        (-1).to_bytes(2, "big")
    except OverflowError as e2:
        print(e2)
    try:
        (5).to_bytes(-1, "big")
    except ValueError as e3:
        print(e3)
    try:
        (128).to_bytes(1, "big", signed=True)
    except OverflowError as e5:
        print(e5)
