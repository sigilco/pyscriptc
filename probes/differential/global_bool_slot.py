"""Annotated bool module globals are mutable module slots.

`flag: bool = False` at module scope registers a global slot the way the
str, int and float scalars do: a function mutates it through a `global`
declaration, every reader sees the one value, and bool operations print
and compare with CPython's spellings.
"""

flag: bool = False
other: bool = True


def flip() -> None:
    global flag
    flag = not flag


def set_true() -> None:
    global flag
    flag = True


def read_both() -> str:
    return str(flag) + "," + str(other)


print(flag, other)
flip()
print(flag)
flip()
print(flag)
set_true()
print(flag)
print(read_both())
print(flag == other, flag is other, flag != other)
if flag:
    print("branch-taken")
count: int = 0
if flag and other:
    count = 5
print(count)
