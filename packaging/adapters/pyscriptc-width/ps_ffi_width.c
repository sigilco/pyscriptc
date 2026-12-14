/* wcwidth shim over the wasm2c-transpiled unicode-width crate.
   The guest instantiates once and stays resident: width queries are
   pure, so no per-call state crosses the boundary. Marshalling is the
   mechanical shape the wasm pilot validates — alloc in guest memory,
   copy in, call, read the scalar back. */
#include <stdint.h>
#include <string.h>
#include "vendor/widthdep.h"

typedef w2c_0x24widthdep0x2Ewasm inst_t;
static inst_t inst;
static int live = 0;

static void ensure_live(void) {
    if (!live) {
        wasm2c_0x24widthdep0x2Ewasm_instantiate(&inst);
        live = 1;
    }
}

/* width_str(text) -> int: the UAX #11 width of a UTF-8 string, control
   characters counting zero. -1 on invalid UTF-8, matching the crate's
   refusal shape. */
int64_t ps_width_str(int64_t len, const char *data) {
    ensure_live();
    u32 ulen = (u32)len;
    u32 ptr = w2c_0x24widthdep0x2Ewasm_alloc(&inst, ulen + 1);
    wasm_rt_memory_t *mem = w2c_0x24widthdep0x2Ewasm_memory(&inst);
    memcpy(mem->data + ptr, data, ulen);
    mem->data[ptr + ulen] = 0;
    u64 w = w2c_0x24widthdep0x2Ewasm_width_str(&inst, ptr, ulen);
    return (int64_t)w;
}

/* width_char(cp) -> int: the width of one scalar value by codepoint.
   Control characters and unassigneds read 0, -1 for a non-scalar. */
int64_t ps_width_char(int64_t cp) {
    ensure_live();
    u64 w = w2c_0x24widthdep0x2Ewasm_width_char(&inst, (u32)cp);
    return (int64_t)w;
}
