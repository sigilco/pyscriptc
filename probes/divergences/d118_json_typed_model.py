import json
from dataclasses import dataclass


@dataclass
class User:
    name: str
    age: int


u: User = json.loads('{"name": "ada", "age": 36, "extra": true}')
# CPython: json.loads returns a plain dict, the annotation does nothing at
# runtime, so the attribute read raises AttributeError and the program
# exits 1 with a traceback. The strict-subset revert closes the divergence
# by refusal: the compile fences PS2002 naming the migration to
# typed_loads(User, text), so no binary ever produces the struct where
# CPython produces the dict.
print(u.name, u.age)
