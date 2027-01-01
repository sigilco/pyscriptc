// The object core - the zig port of ps_rt.c's ownership machinery: the
// arena, the LSan root set (ps_own/ps_disown), the sequence constructors,
// the generic object retain/release dispatch and the container teardown
// walks. Line-for-line faithful to the C, with these language-mechanics
// divergences:
//
// - std.Thread.Mutex in place of pthread_mutex_t (same pthreads under
//   the hood on the posix targets, correct shapes on every target zig
//   compiles for).
// - zig atomics for the escalated counting path, same seq_cst ordering;
//   add_fetch/sub_fetch return conventions adjusted (zig's atomicRmw
//   returns the OLD value).
// - ReleaseSafe overflow traps are semantics here: the hash mixing uses
//   wrapping operators exactly where the C relies on unsigned wraparound.

const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);
const builtin = @import("builtin");

// 32-bit native targets have no zig-codegen u64 atomics; the compiler-rt
// libcalls are exactly what the C's __atomic builtins lower to there. wasm32
// is neither case: nothing in the wasi link provides the libcalls, and the
// runtime is single-threaded, so the counting falls to plain ops - exactly
// the C master's discipline on every target.
const rc_atomics_native = @bitSizeOf(usize) == 64;
const rc_plain = builtin.cpu.arch.isWasm();
extern fn __atomic_fetch_add_8(ptr: *u64, val: u64, model: c_int) u64;
extern fn __atomic_fetch_sub_8(ptr: *u64, val: u64, model: c_int) u64;

pub fn ps_rc_atomic_add(word: *u64) callconv(.c) void {
    if (rc_atomics_native) {
        _ = @atomicRmw(u64, word, .Add, 1, .seq_cst);
    } else if (comptime rc_plain) {
        word.* +%= 1;
    } else {
        _ = __atomic_fetch_add_8(word, 1, 5);
    }
}

// Returns the count after the decrement.
pub fn ps_rc_atomic_sub(word: *u64) callconv(.c) u64 {
    if (rc_atomics_native) {
        const old = @atomicRmw(u64, word, .Sub, 1, .seq_cst);
        return old -% 1;
    } else if (comptime rc_plain) {
        word.* -%= 1;
        return word.*;
    }
    return __atomic_fetch_sub_8(word, 1, 5) -% 1;
}

// pthread_mutex_lock/unlock through the libc the targets already link
// (winpthreads on windows, the wasi stubs on wasm), matching the C's
// PTHREAD_MUTEX_INITIALIZER discipline: zeroed storage, never destroyed.
// 64 bytes covers every target's pthread_mutex_t here (glibc 40, musl 40,
// macOS 64); the overhang is unused padding in a static allocation.
const PthreadMutex = extern struct {
    data: [64]u8 align(16) = @splat(0),
};
extern fn pthread_mutex_lock(m: *PthreadMutex) c_int;
extern fn pthread_mutex_unlock(m: *PthreadMutex) c_int;

// The arena: a per-thread bump frontier over process-wide chunks, for
// runtime-internal memory that is never freed per object.
const ARENA_CHUNK: i64 = 1 << 16;

var arena_head: ?*anyopaque = null;
var arena_lock: PthreadMutex = .{};

threadlocal var arena_cur: ?[*]u8 = null;
threadlocal var arena_left: i64 = 0;

pub fn ps_arena(n_in: i64) callconv(.c) ?*anyopaque {
    var n = n_in;
    if (n < 1) {
        n = 1;
    }
    n = (n + 15) & ~@as(i64, 15);
    if (n > @divTrunc(ARENA_CHUNK, 4)) {
        return ps.ps_alloc(n);
    }
    if (n > arena_left) {
        const chunk: [*]u8 = @ptrCast(ps.ps_alloc(ARENA_CHUNK).?);
        _ = pthread_mutex_lock(&arena_lock);
        const head_slot: *?*anyopaque = @ptrCast(@alignCast(chunk));
        head_slot.* = arena_head;
        arena_head = @ptrCast(chunk);
        _ = pthread_mutex_unlock(&arena_lock);
        arena_cur = chunk + 16;
        arena_left = ARENA_CHUNK - 16;
    }
    const p = arena_cur.?;
    arena_cur = p + @as(usize, @intCast(n));
    arena_left -= n;
    return @ptrCast(p);
}

// The LSan root set of intentionally live heap objects. Unlike the first
// arena-only registry this set supports removal: a counted object that
// dies leaves the root set before its memory returns to the allocator.
const OWNED_TOMBSTONE: usize = 1;

var owned_slots: ?[*]?*anyopaque = null;
var owned_cap: usize = 0;
var owned_len: usize = 0;
var owned_tombs: usize = 0;
var owned_lock: PthreadMutex = .{};

inline fn ownedHash(obj: ?*anyopaque) usize {
    // u64 regardless of pointer width: the C's uintptr_t shift-by-33 is
    // only meaningful on 64-bit, and the hash needs no cross-platform
    // agreement - it keys a process-local probe table.
    var x: u64 = @intFromPtr(obj);
    x ^= x >> 33;
    x *%= 0xff51afd7ed558ccd;
    x ^= x >> 33;
    return @intCast(x & 0xffffffff);
}

fn ownedProbe(obj: ?*anyopaque, for_insert: bool) usize {
    const slots = owned_slots.?;
    var at = ownedHash(obj) & (owned_cap - 1);
    var first_tomb: usize = ~@as(usize, 0);
    while (true) {
        const cur = slots[at];
        if (cur == null) {
            return if (for_insert and first_tomb != ~@as(usize, 0)) first_tomb else at;
        }
        if (cur == obj) {
            return at;
        }
        if (@intFromPtr(cur) == OWNED_TOMBSTONE and first_tomb == ~@as(usize, 0)) {
            first_tomb = at;
        }
        at = (at + 1) & (owned_cap - 1);
    }
}

fn ownedGrow() void {
    const old_cap = owned_cap;
    const old = owned_slots;
    const cap: usize = if (old_cap == 0) 128 else old_cap * 2;
    const raw = ps.calloc(cap, @sizeOf(?*anyopaque)) orelse ps.abort();
    const slots: [*]?*anyopaque = @ptrCast(@alignCast(raw));
    owned_slots = slots;
    owned_cap = cap;
    owned_len = 0;
    owned_tombs = 0;
    var i: usize = 0;
    while (i < old_cap) : (i += 1) {
        const obj = old.?[i];
        if (obj != null and @intFromPtr(obj) != OWNED_TOMBSTONE) {
            const at = ownedProbe(obj, true);
            slots[at] = obj;
            owned_len += 1;
        }
    }
    ps.free(@ptrCast(old));
}

fn ownedInsert(obj: ?*anyopaque) void {
    if (owned_cap == 0 or (owned_len + owned_tombs + 1) * 4 >= owned_cap * 3) {
        ownedGrow();
    }
    const at = ownedProbe(obj, true);
    const slots = owned_slots.?;
    if (slots[at] != obj) {
        if (slots[at] != null and @intFromPtr(slots[at]) == OWNED_TOMBSTONE) {
            owned_tombs -= 1;
        }
        slots[at] = obj;
        owned_len += 1;
    }
}

fn ownedRemove(obj: ?*anyopaque) void {
    if (owned_cap != 0) {
        const at = ownedProbe(obj, false);
        const slots = owned_slots.?;
        if (slots[at] == obj) {
            slots[at] = @ptrFromInt(OWNED_TOMBSTONE);
            owned_len -= 1;
            owned_tombs += 1;
        }
    }
}

// The anchoring entry the runtime modules that allocate their own heap
// objects call. Nothing is freed; the anchor keeps LSan silent. The table
// exists only for that sanitizer root set, so the WASI lane - which has no
// sanitizer consumer for it - skips the hash and mutex work entirely. Native
// targets keep the lock because program threads share the root set; wasm programs
// reject threads instead.
pub fn ps_own(obj: ?*anyopaque) callconv(.c) void {
    if (obj == null) {
        return;
    }
    if (comptime builtin.cpu.arch.isWasm()) {
        return;
    }
    _ = pthread_mutex_lock(&owned_lock);
    defer _ = pthread_mutex_unlock(&owned_lock);
    ownedInsert(obj);
}

pub fn ps_disown(obj: ?*anyopaque) callconv(.c) void {
    if (obj == null) {
        return;
    }
    if (comptime builtin.cpu.arch.isWasm()) {
        return;
    }
    _ = pthread_mutex_lock(&owned_lock);
    defer _ = pthread_mutex_unlock(&owned_lock);
    ownedRemove(obj);
}

pub fn ps_seq_new_k(elem: i64, n: i64, cell_kind: i32) callconv(.c) ?*ps.PsSeq {
    if (elem <= 0 or n < 0) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    if (n > 0 and @as(u64, @intCast(n)) > ~@as(u64, 0) / @as(u64, @intCast(elem))) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    const s: *ps.PsSeq = @ptrCast(@alignCast(ps.ps_alloc(@sizeOf(ps.PsSeq)).?));
    ps_own(s);
    s.rc = ps.rcNew(ps.PS_LAYOUT_LIST);
    s.len = n;
    s.elem = elem;
    s.cap = n;
    s.idx_slots = null;
    s.idx_mask = 0;
    s.idx_count = 0;
    s.idx_hashes = null;
    s.idx_kind = 0;
    s.cell_kind = cell_kind;
    if (n == 0) {
        s.data = null;
        return s;
    }
    s.data = ps.calloc(@intCast(n), @intCast(elem));
    if (s.data == null) {
        ps.abort();
    }
    return s;
}

pub fn ps_seq_new(elem: i64, n: i64) callconv(.c) ?*ps.PsSeq {
    // The untagged legacy entry: scalar cells are the safe default, since
    // a missing tag leaks members rather than releasing memory it
    // misreads.
    return ps_seq_new_k(elem, n, 0);
}

pub fn ps_seq_len(s: *ps.PsSeq) callconv(.c) i64 {
    return s.len;
}

// The bytearray constructors (issue #2477). A bytearray is a sequence
// whose element size is 1: the stable-header layout the aliasing
// discipline demands (a reallocating append stays visible through every
// alias because the aliases share this one header), with the byte content
// packed. The constructors are ps_seq_new_k with the bytearray layout id
// in the rc word so teardown and introspection can tell the mutable byte
// sequence from a list; every other sequence primitive (len, push, set,
// slice) reads s.elem at runtime and works on the elem-1 shape verbatim.
fn baNew(n: i64) ?*ps.PsSeq {
    const s = ps_seq_new_k(1, n, 0) orelse return null;
    // A fresh object's word is exactly count 1 plus the layout id - no
    // flags exist yet, so the rewrite is the whole word, not a bit merge.
    s.rc = ps.rcNew(ps.PS_LAYOUT_BYTEARRAY);
    return s;
}

pub fn ps_ba_zero(n: i64) callconv(.c) ?*ps.PsSeq {
    // calloc zeroes the data, which is exactly `bytearray(n)`.
    if (n < 0) {
        ps.ps_raise_code(ps.PS_VALUE);
    }
    return baNew(n);
}

pub fn ps_ba_copy_of(len: i64, data: ?[*]const u8) callconv(.c) ?*ps.PsSeq {
    // `bytearray(b)` / the str form's utf-8 content: a copy always, since
    // mutating the result must never reach the immutable source.
    const s = baNew(len) orelse return null;
    if (len > 0) {
        if (data == null) {
            ps.abort();
        }
        const base: [*]u8 = @ptrCast(s.data.?);
        _ = ps.memcpy(@ptrCast(base), @ptrCast(data.?), @intCast(len));
    }
    return s;
}

pub fn ps_ba_copy_ba(src: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    // `bytearray(ba)`: a copy always in CPython - mutating either must
    // never reach the other.
    const s = baNew(src.len) orelse return null;
    if (src.len > 0) {
        const dst: [*]u8 = @ptrCast(s.data.?);
        const bytes: [*]const u8 = @ptrCast(src.data.?);
        _ = ps.memcpy(@ptrCast(dst), @ptrCast(bytes), @intCast(src.len));
    }
    return s;
}

pub fn ps_ba_from_ints(src: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    // `bytearray(iterable-of-int)`: the narrowing copy. The integer cells
    // arrive eight bytes wide (the list-of-int shape); every value must
    // fit a byte, CPython's ValueError otherwise.
    const s = baNew(src.len) orelse return null;
    if (src.len == 0) {
        return s;
    }
    const out: [*]u8 = @ptrCast(s.data.?);
    const cells: [*]const i64 = @ptrCast(@alignCast(src.data.?));
    var i: usize = 0;
    while (i < @as(usize, @intCast(src.len))) : (i += 1) {
        const v = cells[i];
        if (v < 0 or v > 255) {
            ps.ps_raise_code(ps.PS_VALUE);
        }
        out[i] = @intCast(v);
    }
    return s;
}

// Retain the backing of one str/bytes cell copied into a second owning
// container.
pub fn ps_seq_cell_retain(s: *ps.PsSeq, cell: ?*anyopaque) callconv(.c) void {
    if (s.elem == @sizeOf(ps.PsBuf)) {
        const buf: *ps.PsBuf = @ptrCast(@alignCast(cell));
        ps.ps_rt_str_retain(buf.data);
    } else if (s.cell_kind == 2 and s.elem == @sizeOf(?*anyopaque)) {
        const shell = @as(*?*anyopaque, @ptrCast(@alignCast(cell))).*;
        if (shell != null) {
            ps_obj_retain(shell);
        }
    }
}

// The generic object retain: half of the container-store rule - a
// container increfs what it stores. The increment needs no layout
// dispatch: every heap object's rc word is the first member.
pub fn ps_obj_retain(obj: ?*anyopaque) callconv(.c) void {
    if (obj == null) {
        return;
    }
    const word: *u64 = @ptrCast(@alignCast(obj));
    if (ps.rcIsImmortal(word.*)) {
        return;
    }
    if (ps.rcThreaded()) {
        ps_rc_atomic_add(word);
        return;
    }
    word.* += 1;
}

pub fn ps_seq_retain(s: ?*ps.PsSeq) callconv(.c) void {
    if (s == null or ps.rcIsImmortal(s.?.rc)) {
        return;
    }
    if (ps.rcThreaded()) {
        ps_rc_atomic_add(&s.?.rc);
        return;
    }
    s.?.rc += 1;
}

// The countdown shared by every container release: returns true when the
// object dies on this call. The double-release guard writes to stderr and
// aborts, exactly as the C.
inline fn releaseCountdown(rc: *u64, comptime what: []const u8) bool {
    if (ps.rcThreaded()) {
        const next = ps_rc_atomic_sub(rc);
        if (ps.rcCount(next) != 0) {
            return false;
        }
        return true;
    }
    const count = ps.rcCount(rc.*);
    if (count > 1) {
        rc.* -= 1;
        return false;
    }
    if (count == 0) {
        const msg = "release of dead " ++ what ++ "\n";
        _ = ps.write(2, msg.ptr, msg.len);
        ps.abort();
    }
    return true;
}

// Stage 2's proven-nonescaping list[str] teardown.
pub fn ps_seq_release_strs(s: ?*ps.PsSeq) callconv(.c) void {
    if (s == null) {
        return;
    }
    const seq = s.?;
    if (ps.rcIsImmortal(seq.rc)) {
        return;
    }
    if (!releaseCountdown(&seq.rc, "sequence")) {
        return;
    }
    if (seq.elem == @sizeOf(ps.PsBuf)) {
        if (seq.data != null) {
            const base: [*]u8 = @ptrCast(seq.data.?);
            const stride: usize = @intCast(seq.elem);
            var i: i64 = 0;
            while (i < seq.len) : (i += 1) {
                const cell: *ps.PsBuf = @ptrCast(@alignCast(base + @as(usize, @intCast(i)) * stride));
                const data = cell.data;
                cell.data = null;
                ps.ps_rt_str_release(data);
            }
        }
    }
    ps.free(@ptrCast(seq.idx_slots));
    ps.free(@ptrCast(seq.idx_hashes));
    ps.free(seq.data);
    ps_disown(seq);
    ps.ps_free(seq);
}

pub fn ps_seq_release_strs_rebind(s: ?*ps.PsSeq, next: ?*ps.PsSeq) callconv(.c) void {
    if (s != next) {
        ps_seq_release_strs(s);
    }
}

// Stage 3's scalar-element variant: no member walk.
pub fn ps_seq_release_scalars(s: ?*ps.PsSeq) callconv(.c) void {
    if (s == null) {
        return;
    }
    const seq = s.?;
    if (ps.rcIsImmortal(seq.rc)) {
        return;
    }
    if (!releaseCountdown(&seq.rc, "sequence")) {
        return;
    }
    ps.free(@ptrCast(seq.idx_slots));
    ps.free(@ptrCast(seq.idx_hashes));
    ps.free(seq.data);
    ps_disown(seq);
    ps.ps_free(seq);
}

pub fn ps_seq_release_scalars_rebind(s: ?*ps.PsSeq, next: ?*ps.PsSeq) callconv(.c) void {
    if (s != next) {
        ps_seq_release_scalars(s);
    }
}

// Stage 3's generalized teardown: the member walk is driven by the
// cell_kind tag.
pub fn ps_seq_release_objects(s: ?*ps.PsSeq) callconv(.c) void {
    if (s == null) {
        return;
    }
    const seq = s.?;
    if (ps.rcIsImmortal(seq.rc)) {
        return;
    }
    if (!releaseCountdown(&seq.rc, "sequence")) {
        return;
    }
    if (seq.data != null) {
        const base: [*]u8 = @ptrCast(seq.data.?);
        const stride: usize = @intCast(seq.elem);
        if (seq.cell_kind == 1 and seq.elem == @sizeOf(ps.PsBuf)) {
            var i: i64 = 0;
            while (i < seq.len) : (i += 1) {
                const cell: *ps.PsBuf = @ptrCast(@alignCast(base + @as(usize, @intCast(i)) * stride));
                const data = cell.data;
                cell.data = null;
                ps.ps_rt_str_release(data);
            }
        } else if (seq.cell_kind == 2 and seq.elem == @sizeOf(?*anyopaque)) {
            const cells: [*]?*anyopaque = @ptrCast(@alignCast(seq.data.?));
            var i: i64 = 0;
            while (i < seq.len) : (i += 1) {
                const idx: usize = @intCast(i);
                const member = cells[idx];
                cells[idx] = null;
                ps_obj_release(member);
            }
        }
    }
    ps.free(@ptrCast(seq.idx_slots));
    ps.free(@ptrCast(seq.idx_hashes));
    ps.free(seq.data);
    ps_disown(seq);
    ps.ps_free(seq);
}

pub fn ps_seq_release_objects_rebind(s: ?*ps.PsSeq, next: ?*ps.PsSeq) callconv(.c) void {
    if (s != next) {
        ps_seq_release_objects(s);
    }
}

pub extern fn ps_map_release_objects(m: ?*ps.PsMap) void;

// The layout descriptor table (step 2 of the layout-descriptor spike,
// ported from the C dispatch): one entry per layout id, either a custom
// walker for the variable-length families (seq and map cell arrays are
// not a fixed field layout) or a field descriptor the universal record
// walker interprets. The table is the single dispatch point
// ps_obj_release consults, so a family joins the teardown discipline by
// registration alone - compiler-emitted user class descriptors plug into
// the same row shape.
const PsFieldDesc = extern struct {
    offset: u16,
    kind: u8, // 0 scalar, 1 str backing, 2 object pointer, 3 borrowed
    pad: u8,
};

const PsLayoutDesc = extern struct {
    field_count: u8,
    fields: ?[*]const PsFieldDesc,
};

const PsWalker = *const fn (?*anyopaque) callconv(.c) void;

const PsLayoutEntry = extern struct {
    custom: ?PsWalker,
    desc: ?*const PsLayoutDesc,
};

// The iterator shell (the layout spike's retype): the iter state
// {seq, idx} as a first-class runtime object instead of a
// compiler-synthetic class instance. The shell retains the sequence it
// walks, so an iterator keeps its source alive exactly like CPython's
// iterator objects do; the cursor is plain scalar state.
pub const PsIter = extern struct {
    rc: u64,
    seq: ?*anyopaque,
    idx: i64,
};

const ps_iter_fields = [_]PsFieldDesc{
    .{ .offset = @intCast(@offsetOf(PsIter, "seq")), .kind = 2, .pad = 0 },
    .{ .offset = @intCast(@offsetOf(PsIter, "idx")), .kind = 0, .pad = 0 },
};
const ps_iter_desc = PsLayoutDesc{ .field_count = 2, .fields = &ps_iter_fields };

const PsUnion = extern struct {
    rc: u64,
    tag: i32,
    shape: i32,
    i: i64,
    b: ps.PsBuf,
    p: ?*anyopaque,
};

fn unionWalk(obj: ?*anyopaque) callconv(.c) void {
    if (obj == null) {
        return;
    }
    const u: *PsUnion = @ptrCast(@alignCast(obj));
    if (ps.rcIsImmortal(u.rc)) {
        return;
    }
    if (!releaseCountdown(&u.rc, "union")) {
        return;
    }
    if (u.shape == 1) {
        const data = u.b.data;
        u.b.data = null;
        ps.ps_rt_str_release(data);
    } else if (u.shape == 2) {
        const member = u.p;
        u.p = null;
        ps_obj_release(member);
    }
    ps_disown(obj);
    ps.ps_free(obj);
}

fn seqWalk(obj: ?*anyopaque) callconv(.c) void {
    ps_seq_release_objects(@ptrCast(@alignCast(obj)));
}

fn mapWalk(obj: ?*anyopaque) callconv(.c) void {
    ps_map_release_objects(@ptrCast(@alignCast(obj)));
}

fn tupleKeyWalk(obj: ?*anyopaque) callconv(.c) void {
    ps.ps_tuple_key_release(obj);
}

const PS_LAYOUT_TABLE_SIZE = 64;

// User layouts beyond the small builtin-adjacent table are exact too:
// registration time is module-init single-threaded, so a linked overflow
// row is enough. The row count is the number of overflow classes, not a
// fixed process tax, and lookup never collapses two classes onto layout
// zero the way the original cap did.
const PsLayoutOverflow = extern struct {
    layout: usize,
    entry: PsLayoutEntry,
    next: ?*PsLayoutOverflow,
};

var ps_layout_overflow: ?*PsLayoutOverflow = null;

var ps_layouts: [PS_LAYOUT_TABLE_SIZE]PsLayoutEntry = blk: {
    var table: [PS_LAYOUT_TABLE_SIZE]PsLayoutEntry = @splat(.{ .custom = null, .desc = null });
    table[ps.PS_LAYOUT_LIST] = .{ .custom = seqWalk, .desc = null };
    // The bytearray (issue #2477) is the same variable-length sequence
    // shape - scalar byte cells, the packed data buffer - so the sequence
    // walker is its teardown verbatim.
    table[ps.PS_LAYOUT_BYTEARRAY] = .{ .custom = seqWalk, .desc = null };
    table[ps.PS_LAYOUT_DICT] = .{ .custom = mapWalk, .desc = null };
    table[ps.PS_LAYOUT_TUPLE_KEY] = .{ .custom = tupleKeyWalk, .desc = null };
    table[ps.PS_LAYOUT_UNION] = .{ .custom = unionWalk, .desc = null };
    table[ps.PS_LAYOUT_ITER] = .{ .custom = null, .desc = &ps_iter_desc };
    break :blk table;
};

fn walkRecord(obj: ?*anyopaque, desc: *const PsLayoutDesc) void {
    const base: usize = @intFromPtr(obj);
    var i: u8 = 0;
    while (i < desc.field_count) : (i += 1) {
        const f = desc.fields.?[i];
        const slot = base + @as(usize, f.offset);
        if (f.kind == 1) {
            // A str/bytes backing field: the slot is the field base - the
            // inline buf whose data word is the second member, eight bytes
            // in.
            const word: *?[*]u8 = @ptrCast(@alignCast(@as(*anyopaque, @ptrFromInt(slot + 8))));
            const data = word.*;
            word.* = null;
            ps.ps_rt_str_release(data);
        } else if (f.kind == 2) {
            const word: *?*anyopaque = @ptrCast(@alignCast(@as(*anyopaque, @ptrFromInt(slot))));
            const member = word.*;
            word.* = null;
            ps_obj_release(member);
        }
    }
}

// User-layout registration (slice (c) of the step-3 layout program): the
// compiler emits one call per counted class at module init, carrying the
// object's field offsets and kinds as parallel arrays it computed from
// the LLVM struct layout itself. The descriptor lands in the static
// table before any instance exists - registration is module-init
// single-threaded by construction, so the table needs no synchronization.
// kind 1 slots point at the backing field's base (the inline buf -
// the walker reads the data word eight bytes in); kind 2 slots point at
// the object pointer field itself.
pub fn ps_layout_register(layout: i32, count: i32, offsets: ?[*]const i64, kinds: ?[*]const i32) callconv(.c) void {
    if (layout < ps.PS_LAYOUT_USER_BASE or count < 0) {
        return;
    }
    var fields: ?[*]PsFieldDesc = null;
    if (count > 0) {
        const n: usize = @intCast(count);
        const fmem: [*]PsFieldDesc = @ptrCast(@alignCast(ps.ps_alloc(@intCast(@sizeOf(PsFieldDesc) * n)).?));
        var i: usize = 0;
        while (i < n) : (i += 1) {
            fmem[i] = .{
                .offset = @intCast(offsets.?[i]),
                .kind = @intCast(kinds.?[i]),
                .pad = 0,
            };
        }
        fields = fmem;
    }
    const desc: *PsLayoutDesc = @ptrCast(@alignCast(ps.ps_alloc(@sizeOf(PsLayoutDesc)).?));
    desc.field_count = @intCast(count);
    desc.fields = fields;
    const wide: usize = @intCast(layout);
    if (wide < PS_LAYOUT_TABLE_SIZE) {
        ps_layouts[wide].desc = desc;
        return;
    }
    const row: *PsLayoutOverflow = @ptrCast(@alignCast(ps.ps_alloc(@sizeOf(PsLayoutOverflow)).?));
    row.layout = wide;
    row.entry = .{ .custom = null, .desc = desc };
    row.next = ps_layout_overflow;
    ps_layout_overflow = row;
}

fn layoutEntry(layout: usize) ?*PsLayoutEntry {
    if (layout < PS_LAYOUT_TABLE_SIZE) {
        return &ps_layouts[layout];
    }
    var row = ps_layout_overflow;
    while (row) |cur| {
        if (cur.layout == layout) {
            return &cur.entry;
        }
        row = cur.next;
    }
    return null;
}

// The generic object release: one table dispatch on the rc word's
// layout id. Layouts without a registered row leak rather than
// misrelease - the safe direction until their increment lands.
pub fn ps_obj_release(obj: ?*anyopaque) callconv(.c) void {
    if (obj == null) {
        return;
    }
    const word = @as(*u64, @ptrCast(@alignCast(obj))).*;
    if (ps.rcIsImmortal(word)) {
        return;
    }
    // Object members are shells - their rc word is the first member, so
    // the dispatch reads it at the object pointer. str/bytes backing is
    // never a direct object member (the backing's rc word leads the
    // bytes at data - 8 instead); buf cells release through the cell
    // walk, not here.
    // The index cast is width-exact: the mask bounds the value at 30
    // bits, so it fits usize even on 32-bit targets (wasm32 surfaces the
    // mismatch a plain index expression hides on 64-bit hosts).
    const layout: usize = @intCast((word >> 32) & 0x3FFFFFFF);
    const entry = layoutEntry(layout) orelse {
        if (layout >= ps.PS_LAYOUT_USER_BASE) {
            if (!releaseCountdown(@ptrCast(@alignCast(obj)), "object")) {
                return;
            }
            ps_disown(obj);
            ps.ps_free(obj);
        }
        return;
    };
    if (entry.custom) |walker| {
        walker(obj);
        return;
    }
    if (entry.desc) |desc| {
        // A record family: the rc word is the first member, so the
        // countdown acts on the object pointer itself.
        if (!releaseCountdown(@ptrCast(@alignCast(obj)), "object")) {
            return;
        }
        walkRecord(obj, desc);
        ps_disown(obj);
        ps.ps_free(obj);
        return;
    }
    if (layout >= ps.PS_LAYOUT_USER_BASE) {
        // The scalar-class fallback (slice (b) of the step-3 layout
        // program): a user layout with no registered row is a record
        // whose fields carry no counted memory, so the release is the
        // bare countdown and free. A class with str or object fields
        // must register its descriptor row before its instances join
        // the counting discipline - the walk the row carries is what
        // ends the member references the field stores retain. Until
        // then the unrowed release is exact for scalar classes and
        // leak-safe for everything else, never corrupt: members are
        // owned by the slots and containers the counting discipline
        // already covers, so nothing is owed here.
        if (!releaseCountdown(@ptrCast(@alignCast(obj)), "object")) {
            return;
        }
        ps_disown(obj);
        ps.ps_free(obj);
        return;
    }
}

// The rebind twin of the generic object release: the identity guard the
// shell release pairs carry, so re-storing an unchanged object neither
// releases nor retains - the two guards are what keep a rebind balanced
// when old and new alias.
fn ps_obj_release_rebind(obj: ?*anyopaque, next: ?*anyopaque) callconv(.c) void {
    if (obj != next) {
        ps_obj_release(obj);
    }
}

pub fn ps_iter_new(seq: ?*anyopaque) callconv(.c) ?*PsIter {
    const it: *PsIter = @ptrCast(@alignCast(ps.ps_alloc(@sizeOf(PsIter)).?));
    it.rc = ps.rcNew(ps.PS_LAYOUT_ITER);
    it.seq = seq;
    it.idx = 0;
    if (seq != null) {
        ps_obj_retain(seq);
    }
    return it;
}

pub fn ps_iter_seq(it: *PsIter) callconv(.c) ?*anyopaque {
    return it.seq;
}

pub fn ps_iter_idx(it: *PsIter) callconv(.c) i64 {
    return it.idx;
}

pub fn ps_iter_int_at(it: *PsIter, idx: i64) callconv(.c) i64 {
    // An int-element iterator can walk either list cells or a bytearray's
    // packed bytes. The static Iterator[int] type erases that distinction,
    // so the read dispatches on the source object's layout word.
    const seq: *ps.PsSeq = @ptrCast(@alignCast(it.seq.?));
    if (ps.rcLayout(seq.rc) == ps.PS_LAYOUT_BYTEARRAY) {
        return ps.ps_ba_get(seq, idx);
    }
    var out: i64 = 0;
    ps.ps_seq_get(seq, idx, &out);
    return out;
}

pub fn ps_iter_set_idx(it: *PsIter, idx: i64) callconv(.c) void {
    it.idx = idx;
}

pub fn ps_iter_release_objects(it: ?*PsIter) callconv(.c) void {
    // The iterator rides the descriptor table: the release is the
    // universal countdown plus the field walk of ps_iter_desc.
    ps_obj_release(it);
}

pub fn ps_iter_release_objects_rebind(it: ?*PsIter, next: ?*PsIter) callconv(.c) void {
    if (it != next) {
        ps_iter_release_objects(it);
    }
}

// The identity-guarded retain for the rebind store: re-storing the same
// object into the slot it already occupies is a semantic no-op - the slot
// owns exactly that reference already, so neither the retain nor the
// release may fire. The release half of the pair guards internally (the
// rebind variants); this helper gives the retain half the same guard, so
// a loop re-executing the same store op on an unchanged object stays
// balanced instead of leaking one reference per iteration.
pub fn ps_shell_retain_if_neq(old: ?*anyopaque, value: ?*anyopaque) callconv(.c) void {
    if (old != value) {
        ps_obj_retain(value);
    }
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
    @export(&ps_rc_atomic_add, .{ .name = "ps_rc_atomic_add", .visibility = .hidden });
    @export(&ps_rc_atomic_sub, .{ .name = "ps_rc_atomic_sub", .visibility = .hidden });
    @export(&ps_arena, .{ .name = "ps_arena", .visibility = .hidden });
    @export(&ps_own, .{ .name = "ps_own", .visibility = .hidden });
    @export(&ps_disown, .{ .name = "ps_disown", .visibility = .hidden });
    @export(&ps_seq_new_k, .{ .name = "ps_seq_new_k", .visibility = .hidden });
    @export(&ps_seq_new, .{ .name = "ps_seq_new", .visibility = .hidden });
    @export(&ps_seq_len, .{ .name = "ps_seq_len", .visibility = .hidden });
    @export(&ps_ba_zero, .{ .name = "ps_ba_zero", .visibility = .hidden });
    @export(&ps_ba_copy_of, .{ .name = "ps_ba_copy_of", .visibility = .hidden });
    @export(&ps_ba_from_ints, .{ .name = "ps_ba_from_ints", .visibility = .hidden });
    @export(&ps_ba_copy_ba, .{ .name = "ps_ba_copy_ba", .visibility = .hidden });
    @export(&ps_seq_cell_retain, .{ .name = "ps_seq_cell_retain", .visibility = .hidden });
    @export(&ps_obj_retain, .{ .name = "ps_obj_retain", .visibility = .hidden });
    @export(&ps_seq_retain, .{ .name = "ps_seq_retain", .visibility = .hidden });
    @export(&ps_seq_release_strs, .{ .name = "ps_seq_release_strs", .visibility = .hidden });
    @export(&ps_seq_release_strs_rebind, .{ .name = "ps_seq_release_strs_rebind", .visibility = .hidden });
    @export(&ps_seq_release_scalars, .{ .name = "ps_seq_release_scalars", .visibility = .hidden });
    @export(&ps_seq_release_scalars_rebind, .{ .name = "ps_seq_release_scalars_rebind", .visibility = .hidden });
    @export(&ps_seq_release_objects, .{ .name = "ps_seq_release_objects", .visibility = .hidden });
    @export(&ps_seq_release_objects_rebind, .{ .name = "ps_seq_release_objects_rebind", .visibility = .hidden });
    @export(&ps_obj_release, .{ .name = "ps_obj_release", .visibility = .hidden });
    @export(&ps_obj_release_rebind, .{ .name = "ps_obj_release_rebind", .visibility = .hidden });
    @export(&ps_layout_register, .{ .name = "ps_layout_register", .visibility = .hidden });
    @export(&ps_iter_new, .{ .name = "ps_iter_new", .visibility = .hidden });
    @export(&ps_iter_seq, .{ .name = "ps_iter_seq", .visibility = .hidden });
    @export(&ps_iter_idx, .{ .name = "ps_iter_idx", .visibility = .hidden });
    @export(&ps_iter_int_at, .{ .name = "ps_iter_int_at", .visibility = .hidden });
    @export(&ps_iter_set_idx, .{ .name = "ps_iter_set_idx", .visibility = .hidden });
    @export(&ps_iter_release_objects, .{ .name = "ps_iter_release_objects", .visibility = .hidden });
    @export(&ps_iter_release_objects_rebind, .{ .name = "ps_iter_release_objects_rebind", .visibility = .hidden });
    @export(&ps_shell_retain_if_neq, .{ .name = "ps_shell_retain_if_neq", .visibility = .hidden });
}
