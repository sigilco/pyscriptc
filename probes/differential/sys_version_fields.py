# SPDX-License-Identifier: Apache-2.0
"""sys.version_info's named fields.

major, minor and micro fold against the declared target's CPython, the
way the compare fold does: the program's world is target.json, not the
tool host. releaselevel answers 'final' and serial 0. Both sides run
this same program and the lane byte-compares stdout.
"""

import sys

print(sys.version_info.major, sys.version_info.minor)
print(sys.version_info.releaselevel, sys.version_info.serial)
print(sys.version_info.major * 100 + sys.version_info.minor, sys.version_info.micro >= 0)
