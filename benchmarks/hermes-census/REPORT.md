# hermes-agent compile census

generated 2026-12-18 00:09 UTC in 207.6s - 53 modules measured, 0 failed to lower

## headline

- definitions: 60791, native: 20056 (32.99%), fenced: 40735
- fences: 100623 total, 57523 root
- baseline (2026-12 ctfe arc): native share 10.88%, 442 fences - mass-demotion fell 19k -> 442 across the ctfe widening arc

Note the measurement unit differs: the baseline measured one whole-tree compile,
this census measures each top-level module on its own, so sibling imports surface
as module-value/name-resolution fences the whole-tree compile resolves natively.
The per-module waterline is the conservative reading of the same surface.

## top fence families (greedy set-cover order)

| family | root fences | modules touched | modules completed |
| --- | --- | --- | --- |
| param-inference | 9022 | 37 | 3 |
| operator | 2362 | 30 | 1 |
| construct-other | 14623 | 44 | 0 |
| return-inference | 2394 | 25 | 1 |
| type-mismatch | 4059 | 38 | 0 |
| stdlib:dataclasses | 172 | 15 | 1 |
| local-inference | 5218 | 37 | 0 |
| module-value | 420 | 28 | 1 |
| stdlib:sys | 210 | 23 | 1 |
| unlowered-call | 3412 | 29 | 1 |
| name-resolution | 2490 | 28 | 1 |
| stdlib:asyncio | 35 | 7 | 1 |
| unlowered-type-name | 4221 | 31 | 0 |
| annotation-other | 1169 | 25 | 1 |
| call-arity | 852 | 29 | 2 |

## top fence codes

| code | count |
| --- | --- |
| PS2002 | 50993 |
| PS1001 | 22613 |
| PS2001 | 7977 |
| PS1107 | 4442 |
| PS1003 | 4357 |
| PS1106 | 4249 |
| PS2004 | 2422 |
| PS2003 | 2061 |
| PS1103 | 675 |
| PS1202 | 170 |
| PS4016 | 165 |
| PS1102 | 138 |

## largest modules by fences

| module | defs | native | fences | top root families |
| --- | --- | --- | --- | --- |
| hermes_cli | 19762 | 5459 | 37663 | construct-other, param-inference, local-inference, type-mismatch |
| agent | 9408 | 2841 | 18840 | construct-other, local-inference, param-inference, type-mismatch |
| gateway | 8349 | 2903 | 9558 | param-inference, construct-other, return-inference, unlowered-type-name |
| tools | 4667 | 1562 | 8675 | construct-other, local-inference, param-inference, type-mismatch |
| tui_gateway | 3485 | 742 | 5354 | param-inference, construct-other, name-resolution, unlowered-call |
| persistence | 4034 | 1685 | 4640 | unlowered-type-name, param-inference, construct-other, unlowered-call |
| plugins | 4065 | 2339 | 3998 | construct-other, local-inference, param-inference, unlowered-type-name |
| cron | 1072 | 239 | 2344 | construct-other, local-inference, param-inference, type-mismatch |
| pm | 1118 | 384 | 1930 | construct-other, param-inference, type-mismatch, local-inference |
| speech | 853 | 328 | 1629 | construct-other, local-inference, name-resolution, type-mismatch |
| terminal_backends | 1076 | 494 | 1325 | construct-other, local-inference, unlowered-type-name, param-inference |
| approval | 484 | 131 | 863 | construct-other, unlowered-call, param-inference, type-mismatch |
| session_rules | 310 | 60 | 724 | construct-other, param-inference, local-inference, enum |
| browser | 372 | 119 | 652 | construct-other, name-resolution, param-inference, type-mismatch |
| acp_adapter | 394 | 183 | 400 | unlowered-type-name, construct-other, return-inference, param-inference |
