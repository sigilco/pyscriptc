# Cycle-collector spike (#2331)

Evidence for the stage-4 scoping comment on the issue. Build and run:

    cc -O1 -g -I ../../../src/pyscriptc/runtime harness.c -o harness && ./harness
    cc -O1 -g -I ../../../src/pyscriptc/runtime selfloop.c -o selfloop && ./selfloop

(the include path is relative to a repo checkout root; run from a copy of
this directory anywhere with `-I <repo>/src/pyscriptc/runtime`.)

`harness.c` implements Bacon-Rajan synchronous trial deletion over the real
`ps_rt.h` object layouts with the allocation paths mocked. `selfloop.c` adds
the one-node self-cycle and a 500-cycle single-pass stress.
