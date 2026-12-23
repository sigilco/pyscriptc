// collections.deque and collections.Counter - the zig port of ps_coll.c.
// The value is this struct, not a field object.
//
// Indexing follows Python: negative indexes count from the end, and an
// empty pop raises IndexError.
//
// Same port discipline as ps_copy.zig: line-for-line faithful; the safety
// the port buys is explicit optionality and defer where the C relies on
// unmanaged control flow.

const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);

const PsDeque = extern struct {
    len: i64,
    cap: i64,
    start: i64,
    elem: i64,
    data: ?[*]u8,
};

fn at(d: *PsDeque, i: i64) [*]u8 {
    var pos: i64 = d.start + i;
    if (d.cap > 0 and pos >= d.cap) {
        pos -= d.cap;
    }
    return d.data.? + @as(usize, @intCast(pos)) * @as(usize, @intCast(d.elem));
}

fn grow(d: *PsDeque) void {
    const cap: i64 = if (d.cap == 0) 4 else d.cap * 2;
    if (cap < d.len + 1) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    const data: [*]u8 = @ptrCast(ps.calloc(@intCast(cap), @intCast(d.elem)) orelse ps.abort());
    const stride: usize = @intCast(d.elem);
    var i: i64 = 0;
    while (i < d.len) : (i += 1) {
        _ = ps.memcpy(data + @as(usize, @intCast(i)) * stride, at(d, i), stride);
    }
    ps.free(d.data);
    d.data = data;
    d.start = 0;
    d.cap = cap;
}

fn newDeque(elem: i64) *PsDeque {
    if (elem <= 0) {
        ps.ps_raise_code(ps.PS_VALUE);
    }
    const d: *PsDeque = @ptrCast(@alignCast(ps.calloc(1, @sizeOf(PsDeque)) orelse ps.abort()));
    d.elem = elem;
    return d;
}

pub fn ps_deque_empty(elem: i64) callconv(.c) *PsDeque {
    return newDeque(elem);
}

pub fn ps_deque_from(elem: i64, src: *ps.PsSeq) callconv(.c) *PsDeque {
    const d = newDeque(elem);
    if (src.elem != elem) {
        ps.ps_raise_cstr(ps.PS_VALUE, "deque element size does not match");
    }
    const stride: usize = @intCast(elem);
    const buf_size: i64 = @sizeOf(ps.PsBuf);
    const sp: [*]u8 = @ptrCast(src.data.?);
    var i: i64 = 0;
    while (i < src.len) : (i += 1) {
        if (d.len == d.cap) {
            grow(d);
        }
        const cell = at(d, d.len);
        _ = ps.memcpy(cell, sp + @as(usize, @intCast(i)) * stride, stride);
        if (elem == buf_size) {
            const buf_cell: *ps.PsBuf = @ptrCast(@alignCast(cell));
            ps.ps_rt_str_retain(buf_cell.data);
        }
        d.len += 1;
    }
    return d;
}

pub fn ps_deque_len(d: *PsDeque) callconv(.c) i64 {
    return d.len;
}

pub fn ps_deque_append(d: *PsDeque, src: ?*const anyopaque) callconv(.c) void {
    if (d.len == d.cap) {
        grow(d);
    }
    _ = ps.memcpy(at(d, d.len), src, @intCast(d.elem));
    d.len += 1;
}

pub fn ps_deque_appendleft(d: *PsDeque, src: ?*const anyopaque) callconv(.c) void {
    if (d.len == d.cap) {
        grow(d);
    }
    d.start = if (d.start == 0) d.cap - 1 else d.start - 1;
    _ = ps.memcpy(at(d, 0), src, @intCast(d.elem));
    d.len += 1;
}

fn index(len: i64, i_in: i64) i64 {
    var i = i_in;
    if (i < 0) {
        i += len;
    }
    if (i < 0 or i >= len) {
        ps.ps_raise_cstr(ps.PS_INDEX, "deque index out of range");
    }
    return i;
}

pub fn ps_deque_get(d: *PsDeque, i: i64, out: ?*anyopaque) callconv(.c) void {
    const at_i = index(d.len, i);
    _ = ps.memcpy(out, at(d, at_i), @intCast(d.elem));
}

pub fn ps_deque_pop(d: *PsDeque, out: ?*anyopaque) callconv(.c) void {
    if (d.len == 0) {
        ps.ps_raise_code(ps.PS_INDEX);
    }
    d.len -= 1;
    _ = ps.memcpy(out, at(d, d.len), @intCast(d.elem));
}

pub fn ps_deque_popleft(d: *PsDeque, out: ?*anyopaque) callconv(.c) void {
    if (d.len == 0) {
        ps.ps_raise_code(ps.PS_INDEX);
    }
    _ = ps.memcpy(out, at(d, 0), @intCast(d.elem));
    d.len -= 1;
    if (d.cap > 0) {
        d.start += 1;
        if (d.start == d.cap) {
            d.start = 0;
        }
    }
}

// collections.Counter. A Counter is a PsMap of int counts; a read of a
// missing key reports 0 in the lowerer, so the runtime only counts.

pub fn ps_counter_add(m: *ps.PsMap, key: ?*anyopaque) callconv(.c) void {
    var n: i64 = 0;
    if (ps.ps_map_has(m, key) != 0) {
        ps.ps_map_get(m, key, &n);
    }
    n += 1;
    if (m.key_size == @as(i64, @sizeOf(ps.PsBuf))) {
        const buf_key: *ps.PsBuf = @ptrCast(@alignCast(key));
        ps.ps_rt_str_retain(buf_key.data);
    }
    ps.ps_map_put_owning(m, key, &n);
}

pub fn ps_counter_from_buf(len: i64, p: [*]const u8) callconv(.c) *ps.PsMap {
    const m = ps.ps_map_new(2, 16, 8, if (len < 16) len else 16).?;
    var key: ps.PsBuf = undefined;
    key.len = 1;
    var i: i64 = 0;
    while (i < len) : (i += 1) {
        // A character of the input string is only a view into someone
        // else's backing. Counter keys are owning map keys, so each one
        // crosses the boundary as its own backing object.
        key.data = ps.ps_str_backing(1);
        key.data.?[0] = p[@intCast(i)];
        ps_counter_add(m, &key);
        ps.ps_rt_str_release(key.data);
    }
    return m;
}

pub fn ps_counter_from_seq(s: *ps.PsSeq) callconv(.c) *ps.PsMap {
    const kind: i32 = if (s.elem == 8) 1 else 2;
    const m = ps.ps_map_new(kind, s.elem, 8, if (s.len < 16) s.len else 16).?;
    var cell: [16]u8 = undefined;
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        ps.ps_seq_get(s, i, &cell);
        ps_counter_add(m, &cell);
    }
    return m;
}

pub fn ps_counter_update(dst: *ps.PsMap, src: *ps.PsMap) callconv(.c) void {
    var cell: [16]u8 = undefined;
    var i: i64 = 0;
    while (i < src.len) : (i += 1) {
        var n: i64 = 0;
        ps.ps_map_key_at(src, i, &cell);
        ps.ps_map_val_at(src, i, &n);
        if (ps.ps_map_has(dst, &cell) != 0) {
            var cur: i64 = 0;
            ps.ps_map_get(dst, &cell, &cur);
            n += cur;
        }
        if (dst.key_size == @as(i64, @sizeOf(ps.PsBuf))) {
            const buf_cell: *ps.PsBuf = @ptrCast(@alignCast(&cell));
            ps.ps_rt_str_retain(buf_cell.data);
        }
        ps.ps_map_put_owning(dst, &cell, &n);
    }
}

pub fn ps_counter_from_map(src: *ps.PsMap) callconv(.c) *ps.PsMap {
    const m = ps.ps_map_new(src.key_kind, src.key_size, src.val_size, src.len).?;
    ps_counter_update(m, src);
    return m;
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
// unaffected - the symbols stay cross-object visible inside the link.
comptime {
    @export(&ps_deque_empty, .{ .name = "ps_deque_empty", .visibility = .hidden });
    @export(&ps_deque_from, .{ .name = "ps_deque_from", .visibility = .hidden });
    @export(&ps_deque_len, .{ .name = "ps_deque_len", .visibility = .hidden });
    @export(&ps_deque_append, .{ .name = "ps_deque_append", .visibility = .hidden });
    @export(&ps_deque_appendleft, .{ .name = "ps_deque_appendleft", .visibility = .hidden });
    @export(&ps_deque_get, .{ .name = "ps_deque_get", .visibility = .hidden });
    @export(&ps_deque_pop, .{ .name = "ps_deque_pop", .visibility = .hidden });
    @export(&ps_deque_popleft, .{ .name = "ps_deque_popleft", .visibility = .hidden });
    @export(&ps_counter_add, .{ .name = "ps_counter_add", .visibility = .hidden });
    @export(&ps_counter_from_buf, .{ .name = "ps_counter_from_buf", .visibility = .hidden });
    @export(&ps_counter_from_seq, .{ .name = "ps_counter_from_seq", .visibility = .hidden });
    @export(&ps_counter_update, .{ .name = "ps_counter_update", .visibility = .hidden });
    @export(&ps_counter_from_map, .{ .name = "ps_counter_from_map", .visibility = .hidden });
}
