"""Annotated bytes module globals are mutable module slots.

`data: bytes = b"ab"` at module scope registers a global slot the way the
other scalars do: bytes are immutable, so the copy-shaped storage keeps
CPython semantics exactly - rebinding through a `global` declaration is
visible to every reader, and reads index, slice and compare byte-exactly.
"""

data: bytes = b"ab"
blob: bytes = b""


def app() -> None:
    global data
    data = data + b"c"


def read() -> str:
    return repr(data) + "/" + repr(blob)


print(data, blob)
app()
print(data)
print(read())
print(len(data), data == b"abc", data != blob)
print(data[0], data[-1], data[1:])
