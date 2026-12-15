# SPDX-License-Identifier: Apache-2.0
"""vtlib.control - the C0/C1 control bytes the parser dispatches on.

The values are the control codings of ECMA-48 (5th edition, 1991) and
the xterm control sequences documentation: byte assignments in the C0
and C1 regions are fixed by the standard, not by any implementation.
Only the bytes vtlib's parser actually consults are named here.
"""

#: C0 bell.
BEL = "\x07"

#: C0 shift out / shift in: locking shifts invoking the G1/G0 charset.
SO = "\x0e"
SI = "\x0f"

#: C0 space is not a control byte, but the parser compares against it
#: when swallowing secondary device-attribute parameters.
SP = "\x20"

#: C0 escape: introduces an escape sequence.
ESC = "\x1b"

#: C1 control sequence introducer / operating system command, the
#: single-byte forms of ``ESC [`` and ``ESC ]`` (ECMA-48 section 5.3).
CSI_C1 = "\x9b"
OSC_C1 = "\x9d"
