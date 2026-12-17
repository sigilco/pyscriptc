# SPDX-License-Identifier: Apache-2.0
"""`input(prompt)` writes the prompt and flushes before the read (#1863).

CPython's exact ordering: the prompt lands on stdout with no newline, the
stream flushes, then the line reads from stdin. The probe reads two lines
of the harness's piped payload behind two different prompts and echoes
them through print, so the byte stream proves both the prompt placement
and the read. A bare `input()` call covers the no-argument shape.
"""

first: str = input("name? ")
print("hello", first)
second: str = input("age? ")
print("age:", second)
