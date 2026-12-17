# Real script report

Generated 2026-12-17 by the measurement tool.

Command: `uv run python -m benchmarks.real_scripts.measure --markdown benchmarks/real_scripts/REPORT.md`.

Rung R0: 6 of 39 vendored third-party scripts lower with zero fences (15%). The corpus holds 224 fences in total.

The corpus is third-party source, vendored with a pinned commit and the upstream licence in `licenses/`. The manifest records the URL, the commit and the sha256 of every file. The scripts are not edited: they are measured as they are, so a fence names a real gap in the compiler and not a mistake in the fixture.

## Blockers, ranked

How many scripts each blocker touches, and how many it releases on its own. The score is the scripts released per day of work at the size the estimate gives. The rank is the work list.

| blocker | root cause | scripts touched | released alone | size | scripts/day |
| --- | --- | --- | --- | --- | --- |
| param-inference | inference | 13 | 3 | S | 3.0 |
| call-arity | call-table | 10 | 2 | S | 2.0 |
| type-mismatch | checker | 9 | 2 | M | 1.0 |
| local-inference | inference | 4 | 1 | S | 1.0 |
| construct-other | statements | 11 | 3 | L | 0.6 |
| keyword-args | call-table | 1 | 1 | M | 0.5 |
| annotation-other | inference | 1 | 0 | M | 0.0 |
| field-lookup | classes | 4 | 0 | S | 0.0 |
| generic-alias | inference | 1 | 0 | M | 0.0 |
| module-assign | statements | 1 | 0 | S | 0.0 |
| name-resolution | inference | 2 | 0 | L | 0.0 |
| operator | operators | 1 | 0 | M | 0.0 |
| reflection | other | 1 | 0 | L | 0.0 |
| return-inference | inference | 3 | 0 | S | 0.0 |
| stdlib:dataclasses | stdlib-surface | 1 | 0 | M | 0.0 |
| stdlib:itertools | stdlib-surface | 1 | 0 | M | 0.0 |
| stdlib:pathlib | stdlib-surface | 1 | 0 | M | 0.0 |
| unlowered-call | call-table | 2 | 0 | L | 0.0 |
| unlowered-type-name | inference | 1 | 0 | M | 0.0 |

## Root causes, ranked

The families cascade: a name that is never declared fences as name-resolution on every later read, so the fence count ranks the symptom. A script is released by the root cause when every family it carries belongs to that cause. These are the epics, and the prize each one holds.

| root cause | scripts released |
| --- | --- |
| inference | 7 |
| call-table | 3 |
| statements | 3 |
| checker | 2 |

## Stdlib modules, ranked

The stdlib module each fence names, and how many scripts it holds back. A module with a high demand count and a low blocked count is already first class; a module with a high demand count and a high blocked count is the next grind.

| module | scripts blocked |
| --- | --- |
| dataclasses | 1 |
| itertools | 1 |
| pathlib | 1 |

## Scripts

| script | compile | fences | top blocking features |
| --- | --- | --- | --- |
| batch_file_rename | fenced | 1 | construct-other (1) |
| black_schema | fenced | 1 | construct-other (1) |
| black_width_table | pass | 0 | - |
| brute_force | fenced | 6 | param-inference (2), stdlib:itertools (1), type-mismatch (1) |
| cat | fenced | 7 | local-inference (2), param-inference (2) |
| check_file | pass | 0 | - |
| checksum_script | fenced | 11 | param-inference (3), call-arity (1) |
| combinerefs | fenced | 6 | local-inference (2), return-inference (1) |
| daily_checks | fenced | 6 | type-mismatch (2), construct-other (1), operator (1) |
| dataclass_config | fenced | 2 | reflection (1), stdlib:dataclasses (1) |
| day_of_week | fenced | 2 | param-inference (1) |
| divmod_threshold | fenced | 3 | construct-other (1) |
| duplicate_file_finder | fenced | 9 | type-mismatch (3), generic-alias (2), construct-other (1) |
| file_dispatcher | fenced | 1 | keyword-args (1) |
| file_ext_changer | fenced | 11 | type-mismatch (3), stdlib:pathlib (2), construct-other (1) |
| file_separator | pass | 0 | - |
| folder_size | fenced | 3 | local-inference (1) |
| folder_to_zip | fenced | 4 | call-arity (1), param-inference (1) |
| itertools_loader | fenced | 5 | construct-other (3), annotation-other (1), name-resolution (1) |
| job_scheduling | fenced | 23 | field-lookup (9), local-inference (4) |
| json_to_csv | fenced | 3 | construct-other (2), unlowered-call (1) |
| long_conv_tables | fenced | 3 | param-inference (2) |
| move_files_over_x_days | fenced | 11 | call-arity (1) |
| network_troubleshooter | fenced | 6 | type-mismatch (2), call-arity (1), field-lookup (1) |
| organise | fenced | 5 | param-inference (2), construct-other (1) |
| organise_by_extension | fenced | 3 | type-mismatch (2) |
| ping_servers | fenced | 5 | type-mismatch (2) |
| powerup_checks | fenced | 18 | type-mismatch (2), call-arity (1), construct-other (1) |
| puttylogs | pass | 0 | - |
| random_file_move | fenced | 13 | call-arity (1), param-inference (1) |
| repo_info | fenced | 3 | module-assign (1), return-inference (1) |
| reveal_md | fenced | 4 | call-arity (2), field-lookup (2) |
| smart_file_organizer | pass | 0 | - |
| snake_case_renamer | pass | 0 | - |
| sortperf | fenced | 29 | unlowered-type-name (10), call-arity (3), construct-other (1) |
| ssh_host_script | fenced | 4 | param-inference (2) |
| time_delta | fenced | 2 | call-arity (1) |
| webserver_log | fenced | 8 | param-inference (1), return-inference (1) |
| work_connect | fenced | 6 | type-mismatch (4), call-arity (1) |
