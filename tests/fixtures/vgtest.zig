// Positive-control harness for the valgrind pool annotations: a deliberate
// use-after-free inside the small-object pool. Not part of the runtime
// build - compiled standalone to validate the annotation lane.
const alloc = @import("ps_alloc.zig");

fn writeq(p: ?*anyopaque, v: u64) void {
    const q: *u64 = @ptrCast(@alignCast(p));
    q.* = v;
}

pub export fn main() c_int {
    const p = alloc.ps_alloc(32);
    writeq(p, 42);
    alloc.ps_free(p);
    // The deliberate fault: a write into the freed pool block. Keep it
    // away from the first word so this harness exercises the valgrind
    // annotations rather than tripping the safe-linking guard; the
    // safe-linking positive controls live in sltest.zig.
    const q: *u64 = @ptrFromInt(@intFromPtr(p) + 8);
    q.* = 43;
    // A clean alloc/use/free pair after it: no error expected here.
    const r = alloc.ps_alloc(32);
    writeq(r, 44);
    alloc.ps_free(r);
    return 0;
}
