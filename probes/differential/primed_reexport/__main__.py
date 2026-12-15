# SPDX-License-Identifier: Apache-2.0
"""An explicit import of a primed class rebinds idempotently (#1942).

The priming of #1926 installs the class shapes an export's signatures
and field rows reach into the consumer module: `Parser.__init__` names
`Terminal`, so installing `Parser` primes `Terminal`'s shape in the
consumer before the import list reaches it. The prime marks the name
declared, and before the fix the explicit import fenced PS2002
`Terminal is already bound`, breaking every package whose root
re-exports what its siblings annotate with (the vtlib receipt).

The probe is a program directory in the shape the priming probe takes:
`terminal.py` carries the nested shape, `parsermod.py` annotates with
it, and the entry imports the annotating class first so the prime
installs the shape before the explicit import spells it. The compiled
binary prints what CPython prints.
"""

from parsermod import Parser
from terminal import Terminal

t = Terminal()
p = Parser(t)
print(t.cursor.x, p.t.cursor.x)
