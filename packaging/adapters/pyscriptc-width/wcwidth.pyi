"""The pyscriptc-width surface: terminal cell widths per UAX #11.

`import wcwidth` lowers through the FFI manifest when compiling with
`--ffi packaging/adapters/pyscriptc-width/ffi.toml`; the pure-Python twin
under `src/wcwidth/` runs the same spelling on CPython.
"""

def width_str(text: str) -> int: ...
def width_char(cp: int) -> int: ...
