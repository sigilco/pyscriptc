# SPDX-License-Identifier: Apache-2.0
"""User-class instances as class-body runtime attributes: one object created
at class creation, shared identity across reads through the class, instances
and inheritance, distinct per attribute. The Django-model declarative-field
shape, byte-identical to CPython.
"""


class Field:
    def __init__(self) -> None:
        self.value = 0
        self.label = ""


class Model:
    pass


class User(Model):
    id = Field()
    name = Field()


class Admin(User):
    extra = Field()


User.id.value = 1
User.name.label = "n"
a = Admin()
print("id", User.id.value, a.id.value)
print("label", User.name.label, a.name.label)
print("extra", a.extra.value)
print("distinct", User.id is not User.name)
