// The sequence container core - the zig port of ps_rt.c's seq operations:
// the membership index (#382), push/set/get and the containment scans.
// Line-for-line faithful; the hash mixing uses zig's wrapping operators
// exactly where the C relies on unsigned wraparound, and ps_index is
// duplicated from the C file (a file-static there too) because both sides
// of the extraction boundary need it.

const std = @import("std");
const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);

comptime {
    // Emitted scalar list access addresses the fixed header fields directly.
    // If the runtime layout moves, the emitter contract must move with it.
    if (@offsetOf(ps.PsSeq, "len") != 8 or @offsetOf(ps.PsSeq, "data") != 24 or @offsetOf(ps.PsSeq, "cap") != 32 or @offsetOf(ps.PsSeq, "idx_slots") != 40) {
        @compileError("PsSeq scalar fast lane requires len at 8, data at 24, cap at 32 and idx_slots at 40");
    }
}

fn indexError(what: [*:0]const u8) noreturn {
    var msg: [64]u8 = undefined;
    _ = ps.snprintf(&msg, 64, "%s index out of range", what);
    ps.ps_raise_cstr(ps.PS_INDEX, @ptrCast(&msg));
}

fn psIndex(len: i64, i_in: i64, what: [*:0]const u8) i64 {
    var i = i_in;
    if (i < 0) {
        i += len;
    }
    if (i < 0 or i >= len) {
        indexError(what);
    }
    return i;
}

pub fn ps_ba_get(s: *ps.PsSeq, i_in: i64) callconv(.c) i64 {
    // The bytearray indexing read (issue #2477): the same normalization
    // and bounds discipline the sequence read carries, the error naming
    // the bytearray like CPython's does. The byte widens into the i64
    // the int lane expects.
    const i = psIndex(s.len, i_in, "bytearray");
    const base: [*]const u8 = @ptrCast(s.data.?);
    return base[@intCast(i)];
}

pub fn ps_seq_get(s: *ps.PsSeq, i_in: i64, out: ?*anyopaque) callconv(.c) void {
    const i = psIndex(s.len, i_in, "list");
    _ = ps.memcpy(out, @as([*]u8, @ptrCast(s.data.?)) + @as(usize, @intCast(i)) * @as(usize, @intCast(s.elem)), @intCast(s.elem));
}

pub fn ps_seq_index_error() callconv(.c) noreturn {
    // The inline scalar-read lane keeps the exact failure in the sequence
    // unit, so the emitted module does not need the full exception surface.
    indexError("list");
}

// The membership index of a sequence used as a set (#382): a hash table
// over the cells, built once the sequence is long enough for the linear
// scan to dominate, dropped by any mutation that moves cells around.
const IDX_MIN: i64 = 32;

fn seqMix64(x_in: u64) u64 {
    var x = x_in;
    x +%= 0x9E3779B97F4A7C15;
    x = (x ^ (x >> 30)) *% 0xBF58476D1CE4E5B9;
    x = (x ^ (x >> 27)) *% 0x94D049BB133111EB;
    return x ^ (x >> 31);
}

fn seqCellHash(s: *ps.PsSeq, kind: i32, cell: ?*const anyopaque) i64 {
    _ = s;
    if (kind == 1) {
        var k: i64 = 0;
        _ = ps.memcpy(&k, cell, 8);
        return @bitCast(seqMix64(@bitCast(k)));
    }
    var b: ps.PsBuf = undefined;
    _ = ps.memcpy(&b, cell, @sizeOf(ps.PsBuf));
    var h: u64 = 0xCBF29CE484222325;
    var i: i64 = 0;
    while (i < b.len) : (i += 1) {
        h ^= b.data.?[@intCast(i)];
        h *%= 0x100000001B3;
    }
    return @bitCast(seqMix64(h));
}

fn seqCellEq(s: *ps.PsSeq, kind: i32, cell: ?*const anyopaque, key: ?*const anyopaque) bool {
    _ = s;
    if (kind == 1) {
        return ps.memcmp(cell, key, 8) == 0;
    }
    var a: ps.PsBuf = undefined;
    var b: ps.PsBuf = undefined;
    _ = ps.memcpy(&a, cell, @sizeOf(ps.PsBuf));
    _ = ps.memcpy(&b, key, @sizeOf(ps.PsBuf));
    return a.len == b.len and (a.len == 0 or ps.memcmp(a.data, b.data, @intCast(a.len)) == 0);
}

fn seqIdxCountFor(len: i64) i64 {
    const want = len * 2;
    var n: i64 = 64;
    while (n < want) {
        n *= 2;
    }
    return n;
}

// Build a fresh probe table of `n` slots (a power of two) from the cells.
fn seqIndexBuildN(s: *ps.PsSeq, n: i64) void {
    const cells: i64 = if (s.cap > s.len) s.cap else if (s.len > 0) s.len else 1;
    const slots_raw = ps.calloc(@intCast(n), @sizeOf(i32));
    const hashes_raw = ps.malloc(@as(usize, @intCast(cells)) * @sizeOf(i64));
    if (slots_raw == null or hashes_raw == null) {
        ps.abort();
    }
    ps.free(@ptrCast(s.idx_slots));
    ps.free(@ptrCast(s.idx_hashes));
    s.idx_slots = @ptrCast(@alignCast(slots_raw));
    s.idx_hashes = @ptrCast(@alignCast(hashes_raw));
    s.idx_mask = @intCast(n - 1);
    s.idx_count = n;
    s.idx_kind = 0;
    const stride: usize = @intCast(s.elem);
    const mask: u64 = @bitCast(@as(i64, s.idx_mask));
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        const base: [*]u8 = @ptrCast(s.data.?);
        const cell = base + @as(usize, @intCast(i)) * stride;
        const kind: i32 = if (s.elem == 8) 1 else 2;
        const h = seqCellHash(s, kind, cell);
        s.idx_hashes.?[@intCast(i)] = h;
        var at: usize = @intCast(@as(u64, @bitCast(h)) & mask);
        while (s.idx_slots.?[at] != 0) {
            at = (at + 1) & @as(usize, @intCast(s.idx_mask));
        }
        s.idx_slots.?[at] = @intCast(i + 1);
        if (s.idx_kind == 0) {
            s.idx_kind = kind;
        }
    }
    if (s.idx_kind == 0) {
        s.idx_kind = if (s.elem == 8) 1 else 2;
    }
}

fn seqIndexBuild(s: *ps.PsSeq) void {
    seqIndexBuildN(s, seqIdxCountFor(if (s.len > 0) s.len else 1));
}

// Build the index when the caller asks for the kind the cells carry and
// the sequence is long enough to pay for it.
fn seqIndexLoad(s: *ps.PsSeq, kind: i32) bool {
    if (s.idx_slots != null) {
        return s.idx_kind == kind;
    }
    if (s.len < IDX_MIN or (s.elem != 8 and s.elem != 16)) {
        return false;
    }
    seqIndexBuild(s);
    return s.idx_kind == kind;
}

// The cell holding key, or -1 when it is absent.
fn seqIndexHit(s: *ps.PsSeq, key: ?*const anyopaque) i64 {
    if (s.idx_slots == null or s.len == 0) {
        return -1;
    }
    const h = seqCellHash(s, s.idx_kind, key);
    const mask: u64 = @bitCast(@as(i64, s.idx_mask));
    var at: usize = @intCast(@as(u64, @bitCast(h)) & mask);
    const stride: usize = @intCast(s.elem);
    const base: [*]u8 = @ptrCast(s.data.?);
    while (s.idx_slots.?[at] != 0) {
        const cell = s.idx_slots.?[at];
        if (cell > 0 and cell <= s.len) {
            const ui: usize = @intCast(cell - 1);
            const p = base + ui * stride;
            if (s.idx_hashes.?[ui] == h and seqCellEq(s, s.idx_kind, p, key)) {
                return cell - 1;
            }
        }
        at = (at + 1) & @as(usize, @intCast(s.idx_mask));
    }
    return -1;
}

fn seqIndexDrop(s: *ps.PsSeq) void {
    ps.free(@ptrCast(s.idx_slots));
    ps.free(@ptrCast(s.idx_hashes));
    s.idx_slots = null;
    s.idx_hashes = null;
    s.idx_mask = 0;
    s.idx_count = 0;
    s.idx_kind = 0;
}

// Drop the membership index: a mutation that moves cells around
// invalidates it.
pub fn ps_seq_index_invalidate(s: *ps.PsSeq) callconv(.c) void {
    seqIndexDrop(s);
}

// Grow the hash cache along with the data array, so a push into a live
// index never writes past the cache.
pub fn ps_seq_index_reserve(s: *ps.PsSeq, cap: i64) callconv(.c) void {
    if (s.idx_slots == null or s.idx_hashes == null) {
        return;
    }
    const hashes = ps.realloc(@ptrCast(s.idx_hashes), @as(usize, @intCast(cap)) * @sizeOf(i64));
    if (hashes == null) {
        ps.abort();
    }
    s.idx_hashes = @ptrCast(@alignCast(hashes));
}

// A push keeps a live index in sync when the table still has room.
fn seqIndexAdd(s: *ps.PsSeq) void {
    if (s.idx_slots == null or s.idx_hashes == null) {
        return;
    }
    if ((s.len + 1) * 2 > s.idx_count) {
        seqIndexBuildN(s, if (s.idx_count > 0) s.idx_count * 2 else 64);
        return;
    }
    const stride: usize = @intCast(s.elem);
    const base: [*]u8 = @ptrCast(s.data.?);
    const cell = base + @as(usize, @intCast(s.len - 1)) * stride;
    const h = seqCellHash(s, s.idx_kind, cell);
    s.idx_hashes.?[@intCast(s.len - 1)] = h;
    const mask: u64 = @bitCast(@as(i64, s.idx_mask));
    var at: usize = @intCast(@as(u64, @bitCast(h)) & mask);
    while (s.idx_slots.?[at] != 0) {
        at = (at + 1) & @as(usize, @intCast(s.idx_mask));
    }
    s.idx_slots.?[at] = @intCast(s.len);
}

pub fn ps_ba_append(s: *ps.PsSeq, v: i64) callconv(.c) void {
    // `ba.append(x)` (issue #2477): CPython range-checks the byte before the
    // push, which the generic sequence push does not know the cell is a byte
    // for. The validated byte pushes through the same machinery, so the
    // realloc aliasing discipline is the sequence's own.
    if (v < 0 or v > 255) {
        ps.ps_raise_cstr(ps.PS_VALUE, "byte must be in range(0, 256)");
    }
    const byte: u8 = @intCast(v);
    ps_seq_push(s, @ptrCast(&byte));
}

pub fn ps_ba_set(s: *ps.PsSeq, i_in: i64, v: i64) callconv(.c) void {
    // `ba[i] = x`: the same normalization, bounds and range discipline as
    // the read and the append, one byte written in place.
    const i = psIndex(s.len, i_in, "bytearray");
    if (v < 0 or v > 255) {
        ps.ps_raise_cstr(ps.PS_VALUE, "byte must be in range(0, 256)");
    }
    const base: [*]u8 = @ptrCast(s.data.?);
    base[@intCast(i)] = @intCast(v);
}

pub fn ps_ba_extend_buf(dst: *ps.PsSeq, len: i64, data: ?[*]const u8) callconv(.c) void {
    // `ba.extend(b"...")` (issue #2477): bulk-append the buffer's bytes, one
    // cell at a time through the sequence push, so the capacity growth and
    // the aliasing discipline stay the sequence's own. A negative length is
    // the marshalling's own bug, not a user shape.
    if (len < 0) {
        ps.abort();
    }
    var i: i64 = 0;
    while (i < len) : (i += 1) {
        ps_seq_push(dst, @ptrCast(data.? + @as(usize, @intCast(i))));
    }
}

pub fn ps_ba_pop(s: *ps.PsSeq, i_in: i64) callconv(.c) i64 {
    // `ba.pop(i)` (issue #2477): the byte at the normalized index leaves the
    // sequence and answers widened. The tail shift is byte-wise because the
    // cells are bytes; the membership index invalidates like every mutation.
    const i = psIndex(s.len, i_in, "bytearray");
    const base: [*]u8 = @ptrCast(s.data.?);
    const v = base[@intCast(i)];
    var j: usize = @intCast(i);
    const len: usize = @intCast(s.len);
    while (j + 1 < len) : (j += 1) {
        base[j] = base[j + 1];
    }
    s.len -= 1;
    ps_seq_index_invalidate(s);
    return v;
}

pub fn ps_ba_clear(s: *ps.PsSeq) callconv(.c) void {
    // `ba.clear()`: the byte cells are scalar storage, so emptying is the
    // length write - no member memory is owed.
    s.len = 0;
    ps_seq_index_invalidate(s);
}

pub fn ps_ba_repeat(s: *ps.PsSeq, n: i64) callconv(.c) ?*ps.PsSeq {
    // `ba * n` is a fresh bytearray. The packed byte cells copy in
    // exponential chunks like the generic sequence repeat; the result keeps
    // the bytearray layout id rather than the generic list shell's.
    if (n <= 0 or s.len == 0) {
        const empty = ps_seq_new_k(1, 0, 0).?;
        empty.rc = ps.rcNew(ps.PS_LAYOUT_BYTEARRAY);
        return empty;
    }
    if (s.len > @divTrunc(std.math.maxInt(i64), n)) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    const total: i64 = s.len * n;
    const out = ps_seq_new_k(1, total, 0).?;
    out.rc = ps.rcNew(ps.PS_LAYOUT_BYTEARRAY);
    _ = ps.memcpy(out.data, s.data, @intCast(s.len));
    var copied: i64 = s.len;
    while (copied < total) {
        const chunk: i64 = if (copied < total - copied) copied else total - copied;
        const dstbase: [*]u8 = @ptrCast(out.data.?);
        _ = ps.memcpy(
            dstbase + @as(usize, @intCast(copied)),
            out.data,
            @as(usize, @intCast(chunk)),
        );
        copied += chunk;
    }
    return out;
}

pub fn ps_ba_irepeat(s: *ps.PsSeq, n: i64) callconv(.c) void {
    // `ba *= n` repeats the receiver in place: aliases observe the same
    // header while only its packed byte payload grows or empties.
    if (n <= 0) {
        s.len = 0;
        ps_seq_index_invalidate(s);
        return;
    }
    if (n == 1 or s.len == 0) {
        return;
    }
    if (s.len > @divTrunc(std.math.maxInt(i64), n)) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    const total: i64 = s.len * n;
    if (total > s.cap) {
        const data = ps.realloc(s.data, @intCast(total));
        if (data == null) {
            ps.abort();
        }
        s.data = data;
        s.cap = total;
    }
    const base: [*]u8 = @ptrCast(s.data.?);
    var copied: i64 = s.len;
    while (copied < total) {
        const chunk: i64 = if (copied < total - copied) copied else total - copied;
        _ = ps.memcpy(
            base + @as(usize, @intCast(copied)),
            base,
            @as(usize, @intCast(chunk)),
        );
        copied += chunk;
    }
    s.len = total;
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_push(s: *ps.PsSeq, src: ?*const anyopaque) callconv(.c) void {
    if (s.len == s.cap) {
        const cap: i64 = if (s.cap == 0) 4 else s.cap * 2;
        if (cap < s.len + 1) {
            ps.ps_raise_code(ps.PS_OVERFLOW);
        }
        if (@as(u64, @intCast(cap)) > ~@as(u64, 0) / @as(u64, @intCast(s.elem))) {
            ps.ps_raise_code(ps.PS_OVERFLOW);
        }
        const data = ps.realloc(s.data, @as(usize, @intCast(cap)) * @as(usize, @intCast(s.elem)));
        if (data == null) {
            ps.abort();
        }
        s.data = data;
        s.cap = cap;
        ps_seq_index_reserve(s, cap);
    }
    const stride: usize = @intCast(s.elem);
    const base: [*]u8 = @ptrCast(s.data.?);
    _ = ps.memcpy(base + @as(usize, @intCast(s.len)) * stride, src, stride);
    s.len += 1;
    seqIndexAdd(s);
}

pub fn ps_seq_set(s: *ps.PsSeq, i_in: i64, src: ?*anyopaque) callconv(.c) void {
    const i = psIndex(s.len, i_in, "list");
    const stride: usize = @intCast(s.elem);
    const base: [*]u8 = @ptrCast(s.data.?);
    const cell = base + @as(usize, @intCast(i)) * stride;
    _ = ps.memcpy(cell, src, stride);
    ps_seq_index_invalidate(s);
}

// Emitted-code replacement of a str/bytes element. The caller has already
// acquired the container-owned reference of the incoming value, so the
// old cell's reference can end after the copy even when old and new are
// the same object.
pub fn ps_seq_set_str(s: *ps.PsSeq, i_in: i64, src: ?*anyopaque) callconv(.c) void {
    const i = psIndex(s.len, i_in, "list");
    const stride: usize = @intCast(s.elem);
    const base: [*]u8 = @ptrCast(s.data.?);
    const cell: *ps.PsBuf = @ptrCast(@alignCast(base + @as(usize, @intCast(i)) * stride));
    const old = cell.data;
    _ = ps.memcpy(cell, src, stride);
    ps_seq_index_invalidate(s);
    ps.ps_rt_str_release(old);
}

fn bufEq(a: ps.PsBuf, b: ps.PsBuf) bool {
    if (a.len != b.len) {
        return false;
    }
    if (a.len == 0) {
        return true;
    }
    return ps.memcmp(a.data, b.data, @intCast(a.len)) == 0;
}

pub fn ps_seq_has_i64(s: *ps.PsSeq, needle: i64) callconv(.c) i32 {
    if (!seqIndexLoad(s, 1)) {
        const stride: usize = @intCast(s.elem);
        var i: i64 = 0;
        while (i < s.len) : (i += 1) {
            // The scan only dereferences data while entries exist, exactly
            // as the C: an empty sequence carries a null data pointer.
            const base: [*]u8 = @ptrCast(s.data.?);
            var cur: i64 = 0;
            _ = ps.memcpy(&cur, base + @as(usize, @intCast(i)) * stride, 8);
            if (cur == needle) {
                return 1;
            }
        }
        return 0;
    }
    return @intFromBool(seqIndexHit(s, &needle) >= 0);
}

pub fn ps_seq_has_f64(s: *ps.PsSeq, needle: f64) callconv(.c) i32 {
    const stride: usize = @intCast(s.elem);
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        const base: [*]u8 = @ptrCast(s.data.?);
        var cur: f64 = 0;
        _ = ps.memcpy(&cur, base + @as(usize, @intCast(i)) * stride, 8);
        if (cur == needle) {
            return 1;
        }
    }
    return 0;
}

pub fn ps_seq_has_buf(s: *ps.PsSeq, n: i64, p: ?[*]u8) callconv(.c) i32 {
    const needle = ps.PsBuf{ .len = n, .data = p };
    if (!seqIndexLoad(s, 2)) {
        const stride: usize = @intCast(s.elem);
        var i: i64 = 0;
        while (i < s.len) : (i += 1) {
            const base: [*]u8 = @ptrCast(s.data.?);
            var cur: ps.PsBuf = undefined;
            _ = ps.memcpy(&cur, base + @as(usize, @intCast(i)) * stride, 16);
            if (bufEq(cur, needle)) {
                return 1;
            }
        }
        return 0;
    }
    return @intFromBool(seqIndexHit(s, &needle) >= 0);
}

// The runtime never uses zig's start path and never installs the segfault
// handler, so the per-thread alternative signal stack is dead weight:
// 256KB of thread-local storage per thread per zig object file - with one
// copy of std per build-obj unit this dominated the binary's static TLS
// block at over a megabyte, all of it resident at startup. Nulling the
// size drops the threadlocal entirely.
pub const std_options: @import("std").Options = .{
    .signal_stack_size = null,
};

// The archive contract (#2368) keeps every runtime symbol out of the
// consumer's dynamic table: Mach-O private extern is the object-level form
// of the C units' -fvisibility=hidden, and zig grants it only through
// @export's visibility option, not `pub export`. Static linking is
extern fn ps_buf_find_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64;
extern fn ps_buf_rfind_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64;
extern fn ps_buf_index_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64;
extern fn ps_buf_rindex_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64;
extern fn ps_buf_count_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64;

// The scan family on a bytearray haystack (issue #2477): the sequence's
// contiguous byte cells ARE the buffer the bytes scans already walk, so
// each method forwards into the KMP core with the bounds discipline the
// bytes forms carry. The needle form splits on the marshalling - a bytes
// needle arrives as the pair, a bytearray needle as the sequence pointer.
fn baScanArgs(s: *ps.PsSeq) struct { n: i64, p: ?[*]const u8 } {
    if (s.len == 0) {
        return .{ .n = 0, .p = null };
    }
    return .{ .n = s.len, .p = @ptrCast(s.data.?) };
}

pub fn ps_ba_find_range(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    return ps_buf_find_range(hay.n, hay.p, sn, sp, start, end);
}

pub fn ps_ba_find_range_ba(s: *ps.PsSeq, needle: *ps.PsSeq, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    const ndl = baScanArgs(needle);
    return ps_buf_find_range(hay.n, hay.p, ndl.n, ndl.p, start, end);
}

pub fn ps_ba_rfind_range(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    return ps_buf_rfind_range(hay.n, hay.p, sn, sp, start, end);
}

pub fn ps_ba_rfind_range_ba(s: *ps.PsSeq, needle: *ps.PsSeq, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    const ndl = baScanArgs(needle);
    return ps_buf_rfind_range(hay.n, hay.p, ndl.n, ndl.p, start, end);
}

pub fn ps_ba_index_range(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    return ps_buf_index_range(hay.n, hay.p, sn, sp, start, end);
}

pub fn ps_ba_index_range_ba(s: *ps.PsSeq, needle: *ps.PsSeq, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    const ndl = baScanArgs(needle);
    return ps_buf_index_range(hay.n, hay.p, ndl.n, ndl.p, start, end);
}

pub fn ps_ba_rindex_range(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    return ps_buf_rindex_range(hay.n, hay.p, sn, sp, start, end);
}

pub fn ps_ba_rindex_range_ba(s: *ps.PsSeq, needle: *ps.PsSeq, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    const ndl = baScanArgs(needle);
    return ps_buf_rindex_range(hay.n, hay.p, ndl.n, ndl.p, start, end);
}

pub fn ps_ba_count_range(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    return ps_buf_count_range(hay.n, hay.p, sn, sp, start, end);
}

pub fn ps_ba_count_range_ba(s: *ps.PsSeq, needle: *ps.PsSeq, start: i64, end: i64) callconv(.c) i64 {
    const hay = baScanArgs(s);
    const ndl = baScanArgs(needle);
    return ps_buf_count_range(hay.n, hay.p, ndl.n, ndl.p, start, end);
}

extern fn ps_buf_hex(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void;

pub fn ps_ba_hex(s: *ps.PsSeq, out: *ps.PsBuf) callconv(.c) void {
    // `ba.hex()` (issue #2477): the hex digest is a str, the same shape the
    // bytes form answers.
    const hay = baScanArgs(s);
    ps_buf_hex(hay.n, hay.p, out);
}

pub fn ps_ba_copy(s: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    // `ba.copy()` (issue #2477): a fresh bytearray with the content - the
    // copy never observes the source's later writes.
    const out = ps_seq_new_k(1, s.len, 0).?;
    if (s.len > 0) {
        _ = ps.memcpy(out.data, s.data, @intCast(s.len));
    }
    return out;
}

fn baCaseMap(s: *ps.PsSeq, up: bool) ?*ps.PsSeq {
    // The ASCII case map the bytes semantics carry: only a-z/A-Z move.
    const out = ps_seq_new_k(1, s.len, 0).?;
    if (s.len > 0) {
        const srcb: [*]const u8 = @ptrCast(s.data.?);
        const dstb: [*]u8 = @ptrCast(out.data.?);
        var i: i64 = 0;
        while (i < s.len) : (i += 1) {
            const c = srcb[@intCast(i)];
            var o = c;
            if (up) {
                if (c >= 'a' and c <= 'z') {
                    o = c - 32;
                }
            } else {
                if (c >= 'A' and c <= 'Z') {
                    o = c + 32;
                }
            }
            dstb[@intCast(i)] = o;
        }
    }
    return out;
}

pub fn ps_ba_upper(s: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    return baCaseMap(s, true);
}

pub fn ps_ba_lower(s: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    return baCaseMap(s, false);
}

fn baWsByte(c: u8) bool {
    // The bytes whitespace set: space plus the five controls.
    return c == ' ' or (c >= 0x09 and c <= 0x0d);
}

fn baStripImpl(s: *ps.PsSeq, cn: i64, cp: ?[*]const u8, which: i64) ?*ps.PsSeq {
    // strip/lstrip/rstrip in one body: which 0 both, 1 left, 2 right. The
    // chars argument present is the set form; absent the whitespace form.
    var lo: i64 = 0;
    var hi: i64 = s.len;
    const base: [*]const u8 = if (s.len > 0) @ptrCast(s.data.?) else undefined;
    const inSet = struct {
        fn f(c: u8, n: i64, p: ?[*]const u8) bool {
            if (p == null) {
                return baWsByte(c);
            }
            var j: i64 = 0;
            while (j < n) : (j += 1) {
                if (p.?[@intCast(j)] == c) {
                    return true;
                }
            }
            return false;
        }
    }.f;
    if (which != 2) {
        while (lo < hi and inSet(base[@intCast(lo)], cn, cp)) : (lo += 1) {}
    }
    if (which != 1) {
        while (hi > lo and inSet(base[@intCast(hi - 1)], cn, cp)) : (hi -= 1) {}
    }
    const n = hi - lo;
    const out = ps_seq_new_k(1, n, 0).?;
    if (n > 0) {
        _ = ps.memcpy(out.data, base + @as(usize, @intCast(lo)), @intCast(n));
    }
    return out;
}

pub fn ps_ba_strip(s: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    return baStripImpl(s, 0, null, 0);
}

pub fn ps_ba_lstrip(s: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    return baStripImpl(s, 0, null, 1);
}

pub fn ps_ba_rstrip(s: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    return baStripImpl(s, 0, null, 2);
}

pub fn ps_ba_strip_chars(s: *ps.PsSeq, cn: i64, cp: ?[*]const u8) callconv(.c) ?*ps.PsSeq {
    return baStripImpl(s, cn, cp, 0);
}

pub fn ps_ba_lstrip_chars(s: *ps.PsSeq, cn: i64, cp: ?[*]const u8) callconv(.c) ?*ps.PsSeq {
    return baStripImpl(s, cn, cp, 1);
}

pub fn ps_ba_rstrip_chars(s: *ps.PsSeq, cn: i64, cp: ?[*]const u8) callconv(.c) ?*ps.PsSeq {
    return baStripImpl(s, cn, cp, 2);
}

pub fn ps_ba_contains_bytes(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8) callconv(.c) i32 {
    // `b"..." in ba` (issue #2477): the substring membership is the scan's
    // hit-or-miss, the empty needle always contained.
    const hay = baScanArgs(s);
    return if (ps_buf_find_range(hay.n, hay.p, sn, sp, 0, 9223372036854775807) != -1) 1 else 0;
}

pub fn ps_ba_contains_ba(s: *ps.PsSeq, needle: *ps.PsSeq) callconv(.c) i32 {
    const hay = baScanArgs(s);
    const ndl = baScanArgs(needle);
    return if (ps_buf_find_range(hay.n, hay.p, ndl.n, ndl.p, 0, 9223372036854775807) != -1) 1 else 0;
}

pub fn ps_ba_contains_int(s: *ps.PsSeq, v: i64) callconv(.c) i32 {
    // `x in ba` with the int needle: the byte membership. Out of range is
    // CPython's ValueError, not a False.
    if (v < 0 or v > 255) {
        ps.ps_raise_cstr(ps.PS_VALUE, "byte must be in range(0, 256)");
    }
    if (s.len == 0) {
        return 0;
    }
    const byte: u8 = @intCast(v);
    const base: [*]const u8 = @ptrCast(s.data.?);
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        if (base[@intCast(i)] == byte) {
            return 1;
        }
    }
    return 0;
}

extern fn ps_seq_splice(s: *ps.PsSeq, start: i64, stop: i64, has_start: i64, has_stop: i64, items: *ps.PsSeq) callconv(.c) void;
extern fn ps_seq_release_scalars(s: ?*ps.PsSeq) callconv(.c) void;

pub fn ps_ba_splice_bytes(s: *ps.PsSeq, start: i64, stop: i64, has_start: i64, has_stop: i64, bn: i64, bp: ?[*]const u8) callconv(.c) void {
    // `ba[a:b] = b"..."` (issue #2477): the bytes source wraps in a scratch
    // sequence so the generic splice's capacity and tail-shift discipline
    // carries the write; the scratch releases right after, its content
    // already copied in. A bytes source can never alias the destination -
    // it is immutable and separate - so the generic op's self-overlap care
    // is simply never needed here.
    const tmp = ps_seq_new_k(1, bn, 0).?;
    if (bn > 0) {
        _ = ps.memcpy(tmp.data, bp, @intCast(bn));
    }
    ps_seq_splice(s, start, stop, has_start, has_stop, tmp);
    ps_seq_release_scalars(tmp);
}

fn baPrefix(s: *ps.PsSeq, pn: i64, pp: ?[*]const u8) i32 {
    // The shared prefix test: length, the empty prefix always matching, the
    // byte compare otherwise. The empty haystack's null data never reaches
    // the memcmp - a nonempty prefix fails the length first, an empty one
    // answers before it.
    if (pn > s.len) {
        return 0;
    }
    if (pn == 0) {
        return 1;
    }
    const base: [*]const u8 = @ptrCast(s.data.?);
    return if (ps.memcmp(base, pp.?, @intCast(pn)) == 0) 1 else 0;
}

fn baSuffix(s: *ps.PsSeq, pn: i64, pp: ?[*]const u8) i32 {
    if (pn > s.len) {
        return 0;
    }
    if (pn == 0) {
        return 1;
    }
    const base: [*]const u8 = @ptrCast(s.data.?);
    return if (ps.memcmp(base + @as(usize, @intCast(s.len - pn)), pp.?, @intCast(pn)) == 0) 1 else 0;
}

pub fn ps_ba_startswith(s: *ps.PsSeq, pn: i64, pp: ?[*]const u8) callconv(.c) i32 {
    return baPrefix(s, pn, pp);
}

pub fn ps_ba_endswith(s: *ps.PsSeq, pn: i64, pp: ?[*]const u8) callconv(.c) i32 {
    return baSuffix(s, pn, pp);
}

pub fn ps_ba_startswith_ba(s: *ps.PsSeq, prefix: *ps.PsSeq) callconv(.c) i32 {
    const ndl = baScanArgs(prefix);
    return baPrefix(s, ndl.n, ndl.p);
}

pub fn ps_ba_endswith_ba(s: *ps.PsSeq, suffix: *ps.PsSeq) callconv(.c) i32 {
    const ndl = baScanArgs(suffix);
    return baSuffix(s, ndl.n, ndl.p);
}

extern fn ps_seq_insert(s: *ps.PsSeq, i: i64, src: ?*const anyopaque) callconv(.c) void;
extern fn memmove(dst: ?*anyopaque, src: ?*const anyopaque, n: usize) callconv(.c) ?*anyopaque;

pub fn ps_ba_insert(s: *ps.PsSeq, i: i64, v: i64) callconv(.c) void {
    // `ba.insert(i, x)` (issue #2477): the byte range-checks first, the
    // index clamping is the generic insert's own - CPython's exact shape.
    if (v < 0 or v > 255) {
        ps.ps_raise_cstr(ps.PS_VALUE, "byte must be in range(0, 256)");
    }
    var byte: u8 = @intCast(v);
    ps_seq_insert(s, i, @ptrCast(&byte));
}

pub fn ps_ba_remove(s: *ps.PsSeq, v: i64) callconv(.c) void {
    // `ba.remove(x)` (issue #2477): the first occurrence leaves, the tail
    // shifting down over it byte-wise. Absent is CPython's ValueError.
    if (v < 0 or v > 255) {
        ps.ps_raise_cstr(ps.PS_VALUE, "byte must be in range(0, 256)");
    }
    const byte: u8 = @intCast(v);
    const base: [*]u8 = @ptrCast(s.data orelse {
        ps.ps_raise_cstr(ps.PS_VALUE, "value not found in bytearray");
    });
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        if (base[@intCast(i)] == byte) {
            _ = memmove(base + @as(usize, @intCast(i)), base + @as(usize, @intCast(i)) + 1, @intCast(s.len - i - 1));
            s.len -= 1;
            ps_seq_index_invalidate(s);
            return;
        }
    }
    ps.ps_raise_cstr(ps.PS_VALUE, "value not found in bytearray");
}

extern fn ps_seq_new_k(elem: i64, n: i64, cell_kind: i32) callconv(.c) ?*ps.PsSeq;
extern fn ps_seq_concat(a: *ps.PsSeq, b: *ps.PsSeq) callconv(.c) ?*ps.PsSeq;

pub fn ps_ba_concat_bytes(s: *ps.PsSeq, bn: i64, bp: ?[*]const u8) callconv(.c) ?*ps.PsSeq {
    // `ba + b"..."` (issue #2477): a fresh bytearray - the concatenation
    // never mutates either operand, CPython's `+` contract. The bytes half
    // appends through the same per-byte push discipline extend carries.
    const out = ps_seq_new_k(1, s.len + bn, 0).?;
    if (s.len > 0) {
        _ = ps.memcpy(out.data, s.data, @intCast(s.len));
    }
    if (bn > 0) {
        const base: [*]u8 = @ptrCast(out.data.?);
        _ = ps.memcpy(base + @as(usize, @intCast(s.len)), bp, @intCast(bn));
    }
    return out;
}

extern fn ps_utf8_decode(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void;
extern fn ps_latin1_decode(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void;
extern fn ps_ascii_decode(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void;

pub fn ps_ba_decode(s: *ps.PsSeq, out: *ps.PsBuf) callconv(.c) void {
    // `ba.decode('utf-8')` (issue #2477): the byte cells decode exactly the
    // way the bytes form's do - the validation discipline included.
    const hay = baScanArgs(s);
    ps_utf8_decode(hay.n, hay.p, out);
}

pub fn ps_ba_decode_latin1(s: *ps.PsSeq, out: *ps.PsBuf) callconv(.c) void {
    const hay = baScanArgs(s);
    ps_latin1_decode(hay.n, hay.p, out);
}

pub fn ps_ba_decode_ascii(s: *ps.PsSeq, out: *ps.PsBuf) callconv(.c) void {
    const hay = baScanArgs(s);
    ps_ascii_decode(hay.n, hay.p, out);
}

pub fn ps_ba_eq_bytes(a: *ps.PsSeq, bn: i64, bp: ?[*]const u8) callconv(.c) i32 {
    // `ba == b"..."` (issue #2477): CPython treats the bytearray and the
    // bytes as one binary sequence family for equality - the comparison is
    // length plus byte content, never identity, in either operand order.
    if (a.len != bn) {
        return 0;
    }
    if (bn == 0) {
        return 1;
    }
    const base: [*]const u8 = @ptrCast(a.data.?);
    return if (ps.memcmp(base, bp.?, @intCast(bn)) == 0) 1 else 0;
}

pub fn ps_bytes_eq_ba(bn: i64, bp: ?[*]const u8, a: *ps.PsSeq) callconv(.c) i32 {
    // The reversed operand order, so the lowering never has to reorder the
    // user's own evaluation order - equality is symmetric, the forward is
    // exact.
    return ps_ba_eq_bytes(a, bn, bp);
}

pub fn ps_ba_eq(a: *ps.PsSeq, b: *ps.PsSeq) callconv(.c) i32 {
    // `ba == bb` on two bytearrays: the same content comparison. The empty
    // case never touches the (possibly null) data pointer.
    if (a.len != b.len) {
        return 0;
    }
    if (a.len == 0) {
        return 1;
    }
    const ab: [*]const u8 = @ptrCast(a.data.?);
    const bb: [*]const u8 = @ptrCast(b.data.?);
    return if (ps.memcmp(ab, bb, @intCast(a.len)) == 0) 1 else 0;
}

// unaffected - the symbols stay cross-object visible inside the link.
extern fn ps_scan_positions(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, positions: [*]i64, cap: i64, overlap: bool) i64;

// bytearray.split/rsplit (issue #2477): the pieces are fresh bytearrays -
// mutating one never reaches the source or a sibling - inside an object
// cell-kind sequence, the same scan shapes the str/bytes driver proves.
fn baPushPiece(seq: *ps.PsSeq, base: ?[*]const u8, start: i64, end: i64) void {
    const n = end - start;
    const piece = ps_seq_new_k(1, n, 0).?;
    if (n > 0) {
        _ = ps.memcpy(piece.data, base.? + @as(usize, @intCast(start)), @intCast(n));
    }
    // The object seq owns the piece's birth reference exactly like the
    // dict-items rows: pushed by pointer copy, released by the seq teardown.
    const cell: ?*anyopaque = @ptrCast(piece);
    ps_seq_push(seq, @ptrCast(&cell));
}

fn baSplitFwd(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, maxsplit: i64) ?*ps.PsSeq {
    const hay = baScanArgs(s);
    const seq = ps_seq_new_k(@sizeOf(?*anyopaque), 0, 2).?;
    const bound: i64 = @divTrunc(hay.n, sn) + 1;
    const cap: i64 = if (maxsplit < 0 or maxsplit > bound) bound else maxsplit;
    const positions: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap + 1)) * @sizeOf(i64)).?));
    const count = ps_scan_positions(hay.n, hay.p, sn, sp, positions, cap, false);
    var prev: i64 = 0;
    var k: i64 = 0;
    while (k < count) : (k += 1) {
        const pos = positions[@intCast(k)];
        baPushPiece(seq, hay.p, prev, pos);
        prev = pos + sn;
    }
    baPushPiece(seq, hay.p, prev, hay.n);
    ps.free(positions);
    return seq;
}

fn baSplitRev(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, maxsplit: i64) ?*ps.PsSeq {
    // rsplit scans non-overlapping from the right; the one overlapping
    // forward pass plus the right-greedy filter reproduces the backward
    // scan exactly, the discipline the str/bytes driver carries.
    const hay = baScanArgs(s);
    const seq = ps_seq_new_k(@sizeOf(?*anyopaque), 0, 2).?;
    const cap: i64 = hay.n + 2;
    const cuts: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
    const kept: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
    const raw = ps_scan_positions(hay.n, hay.p, sn, sp, cuts, cap, true);
    var count: i64 = 0;
    var next_start: i64 = std.math.maxInt(i64);
    {
        var jj: i64 = raw - 1;
        while (jj >= 0) : (jj -= 1) {
            const pos = cuts[@intCast(jj)];
            if (pos + sn <= next_start) {
                kept[@intCast(count)] = pos;
                count += 1;
                next_start = pos;
            }
        }
    }
    ps.free(cuts);
    const k: i64 = if (maxsplit < 0 or maxsplit > count) count else maxsplit;
    if (k > 0) {
        baPushPiece(seq, hay.p, 0, kept[@intCast(k - 1)]);
        var j: i64 = k - 1;
        while (j >= 0) : (j -= 1) {
            const start = kept[@intCast(j)] + sn;
            const end: i64 = if (j > 0) kept[@intCast(j - 1)] else hay.n;
            baPushPiece(seq, hay.p, start, end);
        }
    } else {
        baPushPiece(seq, hay.p, 0, hay.n);
    }
    ps.free(kept);
    return seq;
}

fn baSplitM(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, maxsplit: i64, right: i64) ?*ps.PsSeq {
    if (sn == 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "empty separator");
    }
    if (right == 0) {
        return baSplitFwd(s, sn, sp, maxsplit);
    }
    return baSplitRev(s, sn, sp, maxsplit);
}

pub fn ps_ba_split(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, maxsplit: i64) callconv(.c) ?*ps.PsSeq {
    return baSplitM(s, sn, sp, maxsplit, 0);
}

pub fn ps_ba_split_ba(s: *ps.PsSeq, needle: *ps.PsSeq, maxsplit: i64) callconv(.c) ?*ps.PsSeq {
    const ndl = baScanArgs(needle);
    return baSplitM(s, ndl.n, ndl.p, maxsplit, 0);
}

pub fn ps_ba_rsplit(s: *ps.PsSeq, sn: i64, sp: ?[*]const u8, maxsplit: i64) callconv(.c) ?*ps.PsSeq {
    return baSplitM(s, sn, sp, maxsplit, 1);
}

pub fn ps_ba_rsplit_ba(s: *ps.PsSeq, needle: *ps.PsSeq, maxsplit: i64) callconv(.c) ?*ps.PsSeq {
    const ndl = baScanArgs(needle);
    return baSplitM(s, ndl.n, ndl.p, maxsplit, 1);
}

// bytearray.replace (issue #2477): a fresh bytearray, never in place -
// the same scan-position core the str/bytes replace rides, the empty-needle
// interleave included.
fn baReplaceImpl(n: i64, p: ?[*]const u8, on: i64, op: ?[*]const u8, nn: i64, np: ?[*]const u8, maxcount: i64) ?*ps.PsSeq {
    if (maxcount == 0) {
        const out0 = ps_seq_new_k(1, n, 0).?;
        if (n > 0) {
            _ = ps.memcpy(out0.data, p, @intCast(n));
        }
        return out0;
    }
    if (on == 0) {
        const slots: i64 = n + 1;
        const reps: i64 = if (maxcount < 0 or maxcount > slots) slots else maxcount;
        const total: i64 = reps * nn + n;
        const out1 = ps_seq_new_k(1, total, 0).?;
        if (total == 0) {
            return out1;
        }
        const q: [*]u8 = @ptrCast(out1.data.?);
        var w: usize = 0;
        var done: i64 = 0;
        var i: i64 = 0;
        while (i < n) : (i += 1) {
            if (done < reps) {
                if (nn > 0) {
                    _ = ps.memcpy(q + w, np, @intCast(nn));
                    w += @intCast(nn);
                }
                done += 1;
            }
            q[w] = p.?[@intCast(i)];
            w += 1;
        }
        if (done < reps) {
            if (nn > 0) {
                _ = ps.memcpy(q + w, np, @intCast(nn));
                w += @intCast(nn);
            }
        }
        return out1;
    }
    const bound: i64 = @divTrunc(n, on) + 1;
    const cap: i64 = if (maxcount < 0 or maxcount > bound) bound else maxcount;
    const positions: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap + 1)) * @sizeOf(i64)).?));
    const count = ps_scan_positions(n, p, on, op, positions, cap, false);
    const total: i64 = n + count * (nn - on);
    if (total < 0) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    const out = ps_seq_new_k(1, total, 0).?;
    if (total > 0) {
        const q: [*]u8 = @ptrCast(out.data.?);
        var w: usize = 0;
        var prev: i64 = 0;
        var k: i64 = 0;
        while (k < count) : (k += 1) {
            const pos = positions[@intCast(k)];
            if (pos > prev) {
                _ = ps.memcpy(q + w, p.? + @as(usize, @intCast(prev)), @intCast(pos - prev));
                w += @intCast(pos - prev);
            }
            if (nn > 0) {
                _ = ps.memcpy(q + w, np, @intCast(nn));
                w += @intCast(nn);
            }
            prev = pos + on;
        }
        if (prev < n) {
            _ = ps.memcpy(q + w, p.? + @as(usize, @intCast(prev)), @intCast(n - prev));
            w += @intCast(n - prev);
        }
    }
    ps.free(positions);
    return out;
}

fn baReplaceArgs(s: *ps.PsSeq, on: i64, op: ?[*]const u8, nn: i64, np: ?[*]const u8, maxcount: i64) ?*ps.PsSeq {
    const hay = baScanArgs(s);
    return baReplaceImpl(hay.n, hay.p, on, op, nn, np, maxcount);
}

pub fn ps_ba_replace(s: *ps.PsSeq, on: i64, op: ?[*]const u8, nn: i64, np: ?[*]const u8, maxcount: i64) callconv(.c) ?*ps.PsSeq {
    return baReplaceArgs(s, on, op, nn, np, maxcount);
}

pub fn ps_ba_replace_oldba(s: *ps.PsSeq, old: *ps.PsSeq, nn: i64, np: ?[*]const u8, maxcount: i64) callconv(.c) ?*ps.PsSeq {
    const o = baScanArgs(old);
    return baReplaceArgs(s, o.n, o.p, nn, np, maxcount);
}

pub fn ps_ba_replace_newba(s: *ps.PsSeq, on: i64, op: ?[*]const u8, repl: *ps.PsSeq, maxcount: i64) callconv(.c) ?*ps.PsSeq {
    const r = baScanArgs(repl);
    return baReplaceArgs(s, on, op, r.n, r.p, maxcount);
}

pub fn ps_ba_replace_ba_ba(s: *ps.PsSeq, old: *ps.PsSeq, repl: *ps.PsSeq, maxcount: i64) callconv(.c) ?*ps.PsSeq {
    const o = baScanArgs(old);
    const r = baScanArgs(repl);
    return baReplaceArgs(s, o.n, o.p, r.n, r.p, maxcount);
}

// The int-needle scan forms (issue #2477): a byte value IS a one-byte
// needle - the range check is CPython's ValueError, the scan itself the
// same KMP core the pair forms ride.
fn baByteNeedle(v: i64) u8 {
    if (v < 0 or v > 255) {
        ps.ps_raise_cstr(ps.PS_VALUE, "byte must be in range(0, 256)");
    }
    return @intCast(v);
}


pub fn ps_ba_find_int(s: *ps.PsSeq, v: i64, start: i64, end: i64) callconv(.c) i64 {
    const byte = baByteNeedle(v);
    const hay = baScanArgs(s);
    return ps_buf_find_range(hay.n, hay.p, 1, @ptrCast(&byte), start, end);
}

pub fn ps_ba_rfind_int(s: *ps.PsSeq, v: i64, start: i64, end: i64) callconv(.c) i64 {
    const byte = baByteNeedle(v);
    const hay = baScanArgs(s);
    return ps_buf_rfind_range(hay.n, hay.p, 1, @ptrCast(&byte), start, end);
}

pub fn ps_ba_index_int(s: *ps.PsSeq, v: i64, start: i64, end: i64) callconv(.c) i64 {
    const byte = baByteNeedle(v);
    const hay = baScanArgs(s);
    return ps_buf_index_range(hay.n, hay.p, 1, @ptrCast(&byte), start, end);
}

pub fn ps_ba_rindex_int(s: *ps.PsSeq, v: i64, start: i64, end: i64) callconv(.c) i64 {
    const byte = baByteNeedle(v);
    const hay = baScanArgs(s);
    return ps_buf_rindex_range(hay.n, hay.p, 1, @ptrCast(&byte), start, end);
}

pub fn ps_ba_count_int(s: *ps.PsSeq, v: i64, start: i64, end: i64) callconv(.c) i64 {
    const byte = baByteNeedle(v);
    const hay = baScanArgs(s);
    return ps_buf_count_range(hay.n, hay.p, 1, @ptrCast(&byte), start, end);
}

// bytearray.split()/rsplit() with no separator (issue #2477): the ASCII
// whitespace word scan, the same disciplines the str/bytes driver carries -
// the maxsplit-zero forms strip one side only.
extern fn ps_scan_words(n: i64, p: ?[*]const u8, lo: [*]i64, hi: [*]i64, ascii: bool) callconv(.c) i64;

fn baSplitWs(s: *ps.PsSeq, maxsplit: i64, right: i64) ?*ps.PsSeq {
    const hay = baScanArgs(s);
    const n = hay.n;
    const seq = ps_seq_new_k(@sizeOf(?*anyopaque), 0, 2).?;
    const cap: i64 = @divTrunc(n, 2) + 2;
    const lo: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
    const hi: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
    const count = ps_scan_words(n, hay.p, lo, hi, true);
    if (maxsplit < 0 or count <= maxsplit or maxsplit == 0) {
        if (maxsplit == 0 and right == 0 and n > 0) {
            // split(None, 0): only leading whitespace is stripped
            var st: i64 = 0;
            while (st < n and baWsByte(hay.p.?[@intCast(st)])) {
                st += 1;
            }
            // The all-whitespace input splits to the empty list, not one
            // empty piece - CPython's edge, oracle-measured.
            if (st < n) {
                baPushPiece(seq, hay.p, st, n);
            }
        } else if (maxsplit == 0 and right != 0) {
            // rsplit(None, 0): only trailing whitespace is stripped
            var e: i64 = n;
            while (e > 0 and baWsByte(hay.p.?[@intCast(e - 1)])) {
                e -= 1;
            }
            if (e > 0) {
                baPushPiece(seq, hay.p, 0, e);
            }
        } else {
            var w: i64 = 0;
            while (w < count) : (w += 1) {
                baPushPiece(seq, hay.p, lo[@intCast(w)], hi[@intCast(w)]);
            }
        }
    } else if (right == 0) {
        // split: first maxsplit words, then the rest verbatim minus the
        // surrounding whitespace.
        var w: i64 = 0;
        while (w < maxsplit) : (w += 1) {
            baPushPiece(seq, hay.p, lo[@intCast(w)], hi[@intCast(w)]);
        }
        var st: i64 = hi[@intCast(maxsplit - 1)];
        var e: i64 = n;
        while (st < e and baWsByte(hay.p.?[@intCast(st)])) {
            st += 1;
        }
        while (e > st and baWsByte(hay.p.?[@intCast(e - 1)])) {
            e -= 1;
        }
        baPushPiece(seq, hay.p, st, e);
    } else {
        // rsplit: head verbatim minus surrounding whitespace + last maxsplit words
        var e: i64 = lo[@intCast(count - maxsplit)];
        var st: i64 = 0;
        while (e > st and baWsByte(hay.p.?[@intCast(e - 1)])) {
            e -= 1;
        }
        while (st < e and baWsByte(hay.p.?[@intCast(st)])) {
            st += 1;
        }
        baPushPiece(seq, hay.p, st, e);
        var w: i64 = count - maxsplit;
        while (w < count) : (w += 1) {
            baPushPiece(seq, hay.p, lo[@intCast(w)], hi[@intCast(w)]);
        }
    }
    ps.free(lo);
    ps.free(hi);
    return seq;
}

pub fn ps_ba_split_ws(s: *ps.PsSeq, maxsplit: i64) callconv(.c) ?*ps.PsSeq {
    return baSplitWs(s, maxsplit, 0);
}

pub fn ps_ba_rsplit_ws(s: *ps.PsSeq, maxsplit: i64) callconv(.c) ?*ps.PsSeq {
    return baSplitWs(s, maxsplit, 1);
}

comptime {
    @export(&ps_seq_get, .{ .name = "ps_seq_get", .visibility = .hidden });
    @export(&ps_seq_index_error, .{ .name = "ps_seq_index_error", .visibility = .hidden });
    @export(&ps_ba_get, .{ .name = "ps_ba_get", .visibility = .hidden });
    @export(&ps_ba_append, .{ .name = "ps_ba_append", .visibility = .hidden });
    @export(&ps_ba_set, .{ .name = "ps_ba_set", .visibility = .hidden });
    @export(&ps_ba_extend_buf, .{ .name = "ps_ba_extend_buf", .visibility = .hidden });
    @export(&ps_ba_pop, .{ .name = "ps_ba_pop", .visibility = .hidden });
    @export(&ps_ba_clear, .{ .name = "ps_ba_clear", .visibility = .hidden });
    @export(&ps_ba_repeat, .{ .name = "ps_ba_repeat", .visibility = .hidden });
    @export(&ps_ba_irepeat, .{ .name = "ps_ba_irepeat", .visibility = .hidden });
    @export(&ps_ba_eq_bytes, .{ .name = "ps_ba_eq_bytes", .visibility = .hidden });
    @export(&ps_ba_decode, .{ .name = "ps_ba_decode", .visibility = .hidden });
    @export(&ps_ba_concat_bytes, .{ .name = "ps_ba_concat_bytes", .visibility = .hidden });
    @export(&ps_ba_insert, .{ .name = "ps_ba_insert", .visibility = .hidden });
    @export(&ps_ba_startswith, .{ .name = "ps_ba_startswith", .visibility = .hidden });
    @export(&ps_ba_splice_bytes, .{ .name = "ps_ba_splice_bytes", .visibility = .hidden });
    @export(&ps_ba_contains_bytes, .{ .name = "ps_ba_contains_bytes", .visibility = .hidden });
    @export(&ps_ba_hex, .{ .name = "ps_ba_hex", .visibility = .hidden });
    @export(&ps_ba_copy, .{ .name = "ps_ba_copy", .visibility = .hidden });
    @export(&ps_ba_upper, .{ .name = "ps_ba_upper", .visibility = .hidden });
    @export(&ps_ba_lower, .{ .name = "ps_ba_lower", .visibility = .hidden });
    @export(&ps_ba_strip, .{ .name = "ps_ba_strip", .visibility = .hidden });
    @export(&ps_ba_lstrip, .{ .name = "ps_ba_lstrip", .visibility = .hidden });
    @export(&ps_ba_rstrip, .{ .name = "ps_ba_rstrip", .visibility = .hidden });
    @export(&ps_ba_strip_chars, .{ .name = "ps_ba_strip_chars", .visibility = .hidden });
    @export(&ps_ba_lstrip_chars, .{ .name = "ps_ba_lstrip_chars", .visibility = .hidden });
    @export(&ps_ba_rstrip_chars, .{ .name = "ps_ba_rstrip_chars", .visibility = .hidden });
    @export(&ps_ba_contains_ba, .{ .name = "ps_ba_contains_ba", .visibility = .hidden });
    @export(&ps_ba_contains_int, .{ .name = "ps_ba_contains_int", .visibility = .hidden });
    @export(&ps_ba_endswith, .{ .name = "ps_ba_endswith", .visibility = .hidden });
    @export(&ps_ba_startswith_ba, .{ .name = "ps_ba_startswith_ba", .visibility = .hidden });
    @export(&ps_ba_endswith_ba, .{ .name = "ps_ba_endswith_ba", .visibility = .hidden });
    @export(&ps_ba_remove, .{ .name = "ps_ba_remove", .visibility = .hidden });
    @export(&ps_ba_decode_latin1, .{ .name = "ps_ba_decode_latin1", .visibility = .hidden });
    @export(&ps_ba_decode_ascii, .{ .name = "ps_ba_decode_ascii", .visibility = .hidden });
    @export(&ps_ba_find_range, .{ .name = "ps_ba_find_range", .visibility = .hidden });
    @export(&ps_ba_find_range_ba, .{ .name = "ps_ba_find_range_ba", .visibility = .hidden });
    @export(&ps_ba_rfind_range, .{ .name = "ps_ba_rfind_range", .visibility = .hidden });
    @export(&ps_ba_rfind_range_ba, .{ .name = "ps_ba_rfind_range_ba", .visibility = .hidden });
    @export(&ps_ba_index_range, .{ .name = "ps_ba_index_range", .visibility = .hidden });
    @export(&ps_ba_index_range_ba, .{ .name = "ps_ba_index_range_ba", .visibility = .hidden });
    @export(&ps_ba_rindex_range, .{ .name = "ps_ba_rindex_range", .visibility = .hidden });
    @export(&ps_ba_rindex_range_ba, .{ .name = "ps_ba_rindex_range_ba", .visibility = .hidden });
    @export(&ps_ba_count_range, .{ .name = "ps_ba_count_range", .visibility = .hidden });
    @export(&ps_ba_count_range_ba, .{ .name = "ps_ba_count_range_ba", .visibility = .hidden });
    @export(&ps_ba_split, .{ .name = "ps_ba_split", .visibility = .hidden });
    @export(&ps_ba_split_ba, .{ .name = "ps_ba_split_ba", .visibility = .hidden });
    @export(&ps_ba_rsplit, .{ .name = "ps_ba_rsplit", .visibility = .hidden });
    @export(&ps_ba_rsplit_ba, .{ .name = "ps_ba_rsplit_ba", .visibility = .hidden });
    @export(&ps_ba_replace, .{ .name = "ps_ba_replace", .visibility = .hidden });
    @export(&ps_ba_replace_oldba, .{ .name = "ps_ba_replace_oldba", .visibility = .hidden });
    @export(&ps_ba_replace_newba, .{ .name = "ps_ba_replace_newba", .visibility = .hidden });
    @export(&ps_ba_replace_ba_ba, .{ .name = "ps_ba_replace_ba_ba", .visibility = .hidden });
    @export(&ps_ba_find_int, .{ .name = "ps_ba_find_int", .visibility = .hidden });
    @export(&ps_ba_rfind_int, .{ .name = "ps_ba_rfind_int", .visibility = .hidden });
    @export(&ps_ba_index_int, .{ .name = "ps_ba_index_int", .visibility = .hidden });
    @export(&ps_ba_rindex_int, .{ .name = "ps_ba_rindex_int", .visibility = .hidden });
    @export(&ps_ba_count_int, .{ .name = "ps_ba_count_int", .visibility = .hidden });
    @export(&ps_ba_split_ws, .{ .name = "ps_ba_split_ws", .visibility = .hidden });
    @export(&ps_ba_rsplit_ws, .{ .name = "ps_ba_rsplit_ws", .visibility = .hidden });
    @export(&ps_bytes_eq_ba, .{ .name = "ps_bytes_eq_ba", .visibility = .hidden });
    @export(&ps_ba_eq, .{ .name = "ps_ba_eq", .visibility = .hidden });
    @export(&ps_seq_index_invalidate, .{ .name = "ps_seq_index_invalidate", .visibility = .hidden });
    @export(&ps_seq_index_reserve, .{ .name = "ps_seq_index_reserve", .visibility = .hidden });
    @export(&ps_seq_push, .{ .name = "ps_seq_push", .visibility = .hidden });
    @export(&ps_seq_set, .{ .name = "ps_seq_set", .visibility = .hidden });
    @export(&ps_seq_set_str, .{ .name = "ps_seq_set_str", .visibility = .hidden });
    @export(&ps_seq_has_i64, .{ .name = "ps_seq_has_i64", .visibility = .hidden });
    @export(&ps_seq_has_f64, .{ .name = "ps_seq_has_f64", .visibility = .hidden });
    @export(&ps_seq_has_buf, .{ .name = "ps_seq_has_buf", .visibility = .hidden });
}
