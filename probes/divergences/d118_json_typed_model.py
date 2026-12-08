import json
from dataclasses import dataclass


@dataclass
class User:
    name: str
    age: int


u: User = json.loads('{"name": "ada", "age": 36, "extra": true}')
# CPython: json.loads returns a plain dict, the annotation does nothing at
# runtime, so the attribute read raises AttributeError and the program
# exits 1 with a traceback. The compiled program constructs the User
# directly (issue #1666): it prints the fields and exits 0.
print(u.name, u.age)
