# shims: the frozen-spec stdlib fillers

One package holding the stdlib-shaped cores a compile-native program
needs before pyscriptc lowers the real stdlib modules. Every module runs
under plain CPython unchanged, so an application develops against the
interpreter and lowers under pyscriptc with zero friction - the shape
every compile-native package ships in.

| module | fills | provenance |
| --- | --- | --- |
| `shims.ini` | configparser's raw shape | ininative |
| `shims.difflib` | difflib's matching blocks and opcodes | diffnative |
| `shims.unidecode` | unidecode transliteration | uninative |
| `shims.glob` | glob/fnmatch matching and recursive walk | globnative |
| `shims.futures` | concurrent.futures' thread pool, over the threading substrate | #173 |

The specs these fill are frozen - zero upstream churn - which is what
makes them durable where the living-upstream ports were not. They are
the honest candidates for compiler-native stdlib lowering when the
substrate budget allows; until then they ship as this support package.

## The two-worlds receipt

`tests/` compiles the package once and runs each module's battery
byte-identical interpreted vs compiled, with the real stdlib (or the
real unidecode, when installed) as the oracle:

```
python -m pytest tests/
```

The compiled binary takes a module selector:

```
./tests/shims-bin <ini|difflib|unidecode|glob> ...
```
