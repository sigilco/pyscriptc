"""jinjaot: the ahead-of-time jinja2 compiler for the compile-native world.

The pipeline: templates parse with real jinja2 at BUILD time (a pure
tooling dependency, never shipped), the AST lowers to ordinary
compile-native Python - string accumulation over typed context
dataclasses - and the generated module compiles under pyscriptc while
also running on CPython for debugging. Template inheritance flattens
statically at codegen. VERDICT.md carries the coverage measurement and
the divergence contract.
"""

from jinjaot.codegen import compile_flattened, compile_template, compile_tree

__all__ = ["compile_flattened", "compile_template", "compile_tree"]
