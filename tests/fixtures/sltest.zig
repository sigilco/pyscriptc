// SPDX-License-Identifier: Apache-2.0
// Positive-control harness for the free-list safe-linking: two deliberate
// corruption shapes, selected by argv[1]. Not part of the runtime build -
// compiled standalone to validate the hardening lane. Exit 0 means the
// protection did NOT fire (a hardening regression); abort means it did.
const alloc = @import("ps_alloc.zig");

fn writeq(p: ?*anyopaque, v: u64) void {
    const q: *u64 = @ptrCast(@alignCast(p));
    q.* = v;
}

pub export fn main(argc: c_int, argv: [*][*c]u8) c_int {
    const mode = if (argc > 1) argv[1][0] else @as(u8, 'd');
    if (mode == 'd') {
        // Double free of the same pool block.
        const p = alloc.ps_alloc(32);
        alloc.ps_free(p);
        alloc.ps_free(p);
        return 0;
    }
    // Free-list link overwrite: the mangled link lives in the first word
    // of the freed block; a forged value unmangles misaligned.
    const p = alloc.ps_alloc(32);
    alloc.ps_free(p);
    writeq(p, 0x3);
    _ = alloc.ps_alloc(32);
    return 0;
}
