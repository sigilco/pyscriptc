// copy.copy / copy.deepcopy for list and dict containers - the zig port of
// ps_copy.c. Shallow copies memcpy the container cells (str/bytes PsBufs
// share data; that is correct because buffers are immutable). deepcopy
// walks a %ps.copy.ty table emitted per call site by the LLVM emitter:
// kinds 1 int, 2 float, 3 str, 4 bytes, 5 list, 6 dict. Dict keys are
// atomic in the subset and are shared.
//
// The port is line-for-line faithful: the byte-exactness gates compare the
// compiled programs, not the source. Where the C relies on unchecked
// pointer arithmetic the zig keeps the same arithmetic through many-item
// pointers; the safety the port buys is the explicit optionality (no null
// literals where a pointer is required) and defer-scoped buffer release.

const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);

const PsCpType = extern struct {
    kind: i32,
    child: i32,
};

fn retainBufCell(cell: *ps.PsBuf) void {
    ps.ps_rt_str_retain(cell.data);
}

pub fn ps_copy_seq(s: *ps.PsSeq) callconv(.c) *ps.PsSeq {
    const out = ps.ps_seq_new_k(s.elem, s.len, s.cell_kind).?;
    if (s.len > 0) {
        const nbytes: usize = @intCast(s.elem * s.len);
        _ = ps.memcpy(out.data, s.data, nbytes);
        var i: i64 = 0;
        const base: [*]u8 = @ptrCast(out.data.?);
        const stride: usize = @intCast(out.elem);
        while (i < out.len) : (i += 1) {
            ps.ps_seq_cell_retain(out, @ptrCast(base + @as(usize, @intCast(i)) * stride));
        }
    }
    return out;
}

pub fn ps_copy_map(m: *ps.PsMap) callconv(.c) *ps.PsMap {
    // The kind tag carries over: a shell-valued copy whose val_kind stays
    // 0 is invisible to the teardown walk and every member leaks.
    const out = ps.ps_map_new_k(m.key_kind, m.key_size, m.val_size, m.len, m.val_kind).?;
    const kbuf = ps.malloc(@intCast(m.key_size)) orelse ps.abort();
    const vbuf = ps.malloc(@intCast(m.val_size)) orelse ps.abort();
    defer ps.free(kbuf);
    defer ps.free(vbuf);
    const buf_size: i64 = @sizeOf(ps.PsBuf);
    const ptr_size: i64 = @sizeOf(?*anyopaque);
    var i: i64 = 0;
    while (i < m.len) : (i += 1) {
        ps.ps_map_key_at(m, i, kbuf);
        ps.ps_map_val_at(m, i, vbuf);
        if (m.key_kind == 4 and m.key_size == ptr_size) {
            // Copying a row is a second owner of the tuple-key record;
            // only a freshly packed probe may transfer without a retain.
            const rec: ?*anyopaque = @as(*?*anyopaque, @ptrCast(@alignCast(kbuf))).*;
            if (rec != null) {
                ps.ps_obj_retain(rec);
            }
        } else if (m.key_size == buf_size) {
            retainBufCell(@ptrCast(@alignCast(kbuf)));
        }
        if (m.val_size == buf_size) {
            retainBufCell(@ptrCast(@alignCast(vbuf)));
        }
        if (m.val_kind == 2 and m.val_size == ptr_size) {
            // Shell values need the destination's own reference, the same
            // composite-operation counting ps_map_update carries.
            const shell: ?*anyopaque = @as(*?*anyopaque, @ptrCast(@alignCast(vbuf))).*;
            if (shell != null) {
                ps.ps_obj_retain(shell);
            }
            ps.ps_map_put_owning_obj(out, kbuf, vbuf);
        } else {
            ps.ps_map_put_owning(out, kbuf, vbuf);
        }
    }
    return out;
}

fn cpSeq(s: *const ps.PsSeq, t: [*]const PsCpType, elem: i32) *ps.PsSeq {
    const out = ps.ps_seq_new_k(s.elem, s.len, s.cell_kind).?;
    const sp: [*]const u8 = @ptrCast(s.data.?);
    const dp: [*]u8 = @ptrCast(out.data.?);
    const stride: usize = @intCast(s.elem);
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        const at: usize = @as(usize, @intCast(i)) * stride;
        cpVal(t, elem, @ptrCast(sp + at), @ptrCast(dp + at));
    }
    return out;
}

fn cpMap(m: *const ps.PsMap, t: [*]const PsCpType, vidx: i32) *ps.PsMap {
    const out = ps.ps_map_new_k(m.key_kind, m.key_size, m.val_size, m.len, m.val_kind).?;
    const kbuf = ps.malloc(@intCast(m.key_size)) orelse ps.abort();
    const vbuf = ps.malloc(@intCast(m.val_size)) orelse ps.abort();
    const vout = ps.malloc(@intCast(m.val_size)) orelse ps.abort();
    defer ps.free(kbuf);
    defer ps.free(vbuf);
    defer ps.free(vout);
    const buf_size: i64 = @sizeOf(ps.PsBuf);
    const ptr_size: i64 = @sizeOf(?*anyopaque);
    var i: i64 = 0;
    while (i < m.len) : (i += 1) {
        // The cast-away of const mirrors the C: key_at/val_at never mutate
        // through the map pointer, but the shared signature is non-const.
        const mm: *ps.PsMap = @constCast(m);
        ps.ps_map_key_at(mm, i, kbuf);
        ps.ps_map_val_at(mm, i, vbuf);
        cpVal(t, vidx, @ptrCast(vbuf), @ptrCast(vout));
        if (m.key_kind == 4 and m.key_size == ptr_size) {
            const rec: ?*anyopaque = @as(*?*anyopaque, @ptrCast(@alignCast(kbuf))).*;
            if (rec != null) {
                ps.ps_obj_retain(rec);
            }
        } else if (m.key_size == buf_size) {
            retainBufCell(@ptrCast(@alignCast(kbuf)));
        }
        ps.ps_map_put_owning(out, kbuf, vout);
    }
    return out;
}

fn cpVal(t: [*]const PsCpType, idx: i32, src: ?*const anyopaque, out: ?*anyopaque) void {
    const uidx: usize = @intCast(idx);
    switch (t[uidx].kind) {
        1, 2 => {
            _ = ps.memcpy(out, src, 8);
        },
        3, 4 => {
            _ = ps.memcpy(out, src, @sizeOf(ps.PsBuf));
            retainBufCell(@ptrCast(@alignCast(out)));
        },
        5 => {
            const cell: *?*ps.PsSeq = @ptrCast(@alignCast(out));
            const src_cell: *const ?*ps.PsSeq = @ptrCast(@alignCast(src));
            cell.* = cpSeq(src_cell.*.?, t, t[uidx].child);
        },
        6 => {
            const cell: *?*ps.PsMap = @ptrCast(@alignCast(out));
            const src_cell: *const ?*ps.PsMap = @ptrCast(@alignCast(src));
            cell.* = cpMap(src_cell.*.?, t, t[uidx].child);
        },
        else => {},
    }
}

pub fn ps_copy_deep(t: [*]const PsCpType, root: i32, src: ?*const anyopaque) callconv(.c) ?*anyopaque {
    const uroot: usize = @intCast(root);
    if (t[uroot].kind == 5) {
        return cpSeq(@ptrCast(@alignCast(src)), t, t[uroot].child);
    }
    if (t[uroot].kind == 6) {
        return cpMap(@ptrCast(@alignCast(src)), t, t[uroot].child);
    }
    return null;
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
    @export(&ps_copy_seq, .{ .name = "ps_copy_seq", .visibility = .hidden });
    @export(&ps_copy_map, .{ .name = "ps_copy_map", .visibility = .hidden });
    @export(&ps_copy_deep, .{ .name = "ps_copy_deep", .visibility = .hidden });
}
