"""hasattr over module objects folds statically (issue #1862).

A static binary's module surface cannot change at runtime, so the probe
answer is a compile-time constant: True for the members the lowered
surface carries, False for everything else. The pins cover the answer
through each resolution table - a fixed-signature function, a module
constant, a wave function, a special function - and the negative answer
for names no table knows.
"""

import json
import math
import os
import re
import sys

print("os.getcwd:", hasattr(os, "getcwd"))
print("os.nope:", hasattr(os, "xyzzy_missing"))
print("math.pi:", hasattr(math, "pi"))
print("math.sqrt:", hasattr(math, "sqrt"))
print("math.nope:", hasattr(math, "xyzzy_missing"))
print("sys.argv:", hasattr(sys, "argv"))
print("json.loads:", hasattr(json, "loads"))
print("re.search:", hasattr(re, "search"))
print("json.nope:", hasattr(json, "xyzzy_missing"))
