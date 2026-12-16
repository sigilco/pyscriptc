"""shims: the frozen-spec stdlib fillers, compile-native in both worlds.

One package for the stdlib-shaped cores the compile-native programs need
before the compiler lowers the real stdlib modules: ini parsing
(configparser-shaped), difflib's SequenceMatcher, unidecode
transliteration and glob/fnmatch matching. The specs are frozen - zero
staleness - which is what makes these durable where the living-upstream
ports were not. Each module also runs under plain CPython, so an
application can develop against the interpreter and lower unchanged.

These modules are the honest candidates for compiler-native stdlib
lowering when the substrate budget allows; until then they ship as the
support package.
"""
