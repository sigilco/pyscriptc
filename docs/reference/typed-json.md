# Typed JSON: the `pyscriptc` compat layer

pyscriptc is strictly a Python subset with an optional superset layer on top. The typed-JSON spellings are that layer's first instance, and they pin the shape every package shipped on top of pyscriptc follows: **one `pyscriptc` package carries pure-Python implementations of the superset spellings, so the same file runs under CPython or PyPy for debugging — validation is real, not a no-op — and the compiler recognizes the identical spellings and lowers them natively.** Same file, same semantics, both worlds; when the package is absent the failure is a loud ImportError, never a silent divergence.

```python
from dataclasses import dataclass
from typing import Annotated
from pyscriptc import AfterValidator, Field, typed_dumps, typed_loads


def positive(v: int) -> int:
    if v <= 0:
        raise ValueError("not positive")
    return v


@dataclass
class Account:
    user_age: Annotated[int, Field(alias="userAge"), AfterValidator(positive)]
    name: str = "anon"


account = typed_loads(Account, '{"userAge": 3}')  # validates in both worlds
wire = typed_dumps(account)  # '{"userAge": 3, "name": "anon"}'
```

## `typed_loads(Model, text)`

The explicit typed-parse spelling. The model type is an ordinary first argument the compiler resolves statically — not an annotation binding, which CPython semantics cannot see. The contract, identical in both worlds:

- Unknown wire keys are skipped at any depth; missing required fields raise the json `ValueError` family; defaults fill when absent; explicit `null` parses into an optional as `None`.
- `Annotated[x, Field(alias="wireName")]` renames the wire key both directions off the one table; the alias is the only wire key (pydantic's default), and the field name is not accepted.
- `Annotated[x, AfterValidator(fn)]` weaves `fn` over the parsed field value, in field order — the validator transforms or raises. Validators travel with the parse itself, so the value is the same whether it lands in a variable, feeds a call or stands as a bare expression.
- Nested models, lists of models, unions and `Any` follow the typed-parse generator's ordinary rules.

The compiler fences honestly on what the lowering cannot see: a computed type token (`typed_loads([User][0], text)`), a non-class model, a non-str/bytes document. Under CPython the import is ordinary and the hydrate is pure Python; compiled, the import statement drops at desugar and the call lowers through the json codec's machinery — the wire semantics are one contract by construction. Only the compat spellings intercept: anything else the import carries passes through to the ordinary module machinery untouched, so the compiler compiling its own tree is unaffected and a user program reads the same island-lane verdict any unknown import does.

## `typed_dumps(model)`

The explicit writer. `json.dumps` of a dataclass instance is a `TypeError` under CPython, so the writer spells explicitly. The same table drives both directions: aliases rename keys, nested models and lists recurse, field order is declaration order, and the text is CPython's `json.dumps` separators-and-all — the compiled writer and the pure-Python one answer byte-identical text.

## The migration direction

The annotation-magic spelling `x: Model = json.loads(text)` predated this layer and is reverted: the same syntax meant different things interpreted and compiled, which is exactly the friction the layer exists to remove. The shape now refuses at compile time with `PS2002` naming the migration — loud instead of silently divergent — and `json.loads` is the plain codec it is under CPython, annotation or not. `scripts/migrate_typed_loads.py` rewrites the load shape mechanically; new code should spell the explicit forms from the start.
