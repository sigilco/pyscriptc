// The shared extern contract every zig runtime unit imports: the heap
// object layouts of ps_rt.h and the runtime entry points the ported units
// call. Field order and types mirror the C declarations exactly - zig's
// extern struct layout follows the C ABI, so a matching declaration is a
// matching layout. Nothing here emits symbols; the module is type and
// declaration glue only.

// Pointer slots ride i64 cells in the tables the zig units share with the C
// outlines. The casts are width-correct on every target: widening a pointer
// into a slot goes through u64 (a no-op where usize already is 64 bits,
// zero-extension where it is 32), and narrowing a slot back truncates
// through u64 (a no-op on 64-bit targets). A plain @bitCast between the two
// is a compile error wherever the widths differ - wasm32 is the one that
// surfaces it.
pub inline fn ptrAsSlot(p: anytype) i64 {
    return @as(i64, @bitCast(@as(u64, @intFromPtr(p))));
}

pub inline fn slotAsPtr(comptime T: type, slot: i64) T {
    return @ptrFromInt(@as(usize, @truncate(@as(u64, @bitCast(slot)))));
}

pub const PsBuf = extern struct {
    len: i64,
    data: ?[*]u8,
};

pub const PsSeq = extern struct {
    rc: u64,
    len: i64,
    elem: i64,
    data: ?*anyopaque,
    cap: i64,
    idx_slots: ?[*]i32,
    idx_mask: i32,
    idx_count: i64,
    idx_hashes: ?[*]i64,
    idx_kind: i32,
    cell_kind: i32,
};

pub const PsMap = extern struct {
    rc: u64,
    len: i64,
    cap: i64,
    key_kind: i32,
    val_kind: i32,
    key_size: i64,
    val_size: i64,
    keys: ?*anyopaque,
    vals: ?*anyopaque,
    slots: ?[*]i32,
    slot_mask: i32,
    slot_count: i64,
    tombs: i64,
    hashes: ?[*]i64,
    order: ?[*]i32,
    order_len: i64,
    order_dirty: i32,
    orderpos: ?[*]i32,
    rows: i64,
};

// The exception-class codes the ported units raise with; the values mirror
// the enum in ps_rt.h (PS_VALUEERROR = 51, PS_INDEXERROR = 19,
// PS_OVERFLOWERROR = 10).
pub const PS_OVERFLOW: i32 = 10;
pub const PS_INDEX: i32 = 19;
pub const PS_VALUE: i32 = 51;

pub extern fn ps_rt_str_retain(data: ?[*]u8) void;
pub extern fn ps_rt_str_release(data: ?[*]u8) void;
pub extern fn ps_raise_cstr(code: i32, msg: ?[*:0]const u8) noreturn;
pub extern fn ps_raise_code(code: i32) noreturn;

pub extern fn ps_seq_new_k(elem: i64, n: i64, cell_kind: i32) ?*PsSeq;
pub extern fn ps_seq_cell_retain(s: ?*PsSeq, cell: ?*anyopaque) void;
pub extern fn ps_seq_get(s: ?*PsSeq, i: i64, out: ?*anyopaque) void;
pub extern fn ps_ba_get(s: ?*PsSeq, i: i64) i64;

pub extern fn ps_map_new(key_kind: i32, key_size: i64, val_size: i64, cap: i64) ?*PsMap;
pub extern fn ps_map_new_k(key_kind: i32, key_size: i64, val_size: i64, cap: i64, val_kind: i32) ?*PsMap;
pub extern fn ps_map_put_owning_obj(m: ?*PsMap, key: ?*anyopaque, val: ?*anyopaque) void;
pub extern fn ps_obj_retain(obj: ?*anyopaque) void;
pub extern fn ps_map_put_owning(m: ?*PsMap, key: ?*anyopaque, val: ?*anyopaque) void;
pub extern fn ps_map_has(m: ?*PsMap, key: ?*anyopaque) i32;
pub extern fn ps_map_get(m: ?*PsMap, key: ?*anyopaque, out: ?*anyopaque) void;
pub extern fn ps_map_key_at(m: ?*PsMap, i: i64, out: ?*anyopaque) void;
pub extern fn ps_map_val_at(m: ?*PsMap, i: i64, out: ?*anyopaque) void;

pub extern fn ps_str_backing(n: i64) ?[*]u8;

pub extern fn memcpy(dst: ?*anyopaque, src: ?*const anyopaque, n: usize) ?*anyopaque;
pub extern fn memset(dst: ?*anyopaque, c: c_int, n: usize) ?*anyopaque;
pub extern fn malloc(n: usize) ?*anyopaque;
pub extern fn calloc(n: usize, size: usize) ?*anyopaque;
pub extern fn free(p: ?*anyopaque) void;
pub extern fn abort() noreturn;

// The object-core extension: the refcount word contract of ps_rc.h as zig
// inlines (pure bit arithmetic, so the port spells the same operations the
// C statics inline), the exception structs the KeyError path builds
// against, and the wider libc surface the container cores use.
pub const PS_KEY: i32 = 20;

pub const PS_LAYOUT_LIST: u32 = 4;
pub const PS_LAYOUT_DICT: u32 = 5;
pub const PS_LAYOUT_TUPLE: u32 = 7;
pub const PS_LAYOUT_ITER: u32 = 10;
pub const PS_LAYOUT_BYTEARRAY: u32 = 11;
pub const PS_LAYOUT_TUPLE_KEY: u32 = 12;
pub const PS_LAYOUT_UNION: u32 = 13;
pub const PS_LAYOUT_USER_BASE: u32 = 16;

pub const RC_COUNT_MASK: u64 = 0xFFFFFFFF;
pub const RC_PROGRAM: u64 = @as(u64, 1) << 63;
pub const RC_IMMORTAL: u64 = RC_PROGRAM | RC_COUNT_MASK;

pub inline fn rcNew(layout: u32) u64 {
    return 1 | (@as(u64, layout) << 32);
}

pub inline fn rcCount(rc: u64) u32 {
    return @intCast(rc & RC_COUNT_MASK);
}

pub inline fn rcLayout(rc: u64) u32 {
    return @intCast((rc >> 32) & 0x3FFFFFFF);
}

pub inline fn rcIsImmortal(rc: u64) bool {
    // The program bit marks the compile-time immortals; a count saturated
    // at all-ones joins them dynamically, exactly as ps_rc.h specifies -
    // the pinned object leaks in the safe direction rather than carrying
    // its next increment into the layout bits or wrapping to zero.
    return (rc & (RC_PROGRAM | RC_COUNT_MASK)) >= RC_COUNT_MASK;
}

// The thread-escalation flag of ps_rc.h: while zero the owner-thread
// non-atomic fast path stands; the first thread start publishes one and
// every later pair escalates to atomic RMWs.
pub extern var ps_rc_threads_live: c_int;

pub inline fn rcThreaded() bool {
    return @atomicLoad(c_int, &ps_rc_threads_live, .acquire) != 0;
}

pub const PsExc = extern struct {
    code: i32,
    flags: i32,
    name: PsBuf,
    message: PsBuf,
    cause: ?*PsExc,
    args: ?*PsSeq,
    payload: ?*anyopaque,
    exit_status: i64,
};

pub const PS_EXC_FLAG_PREQUOTED: i32 = 1;

pub const PsGrow = extern struct {
    data: ?[*]u8,
    len: i64,
    cap: i64,
};

// The exception-machinery surface the KeyError path of ps_map_get builds
// with; ps_current/ps_exc_new/ps_deliver were file-statics of ps_rt.c
// until the zig extraction, exported now exactly because the map core
// lives across the boundary.
pub extern threadlocal var ps_current: ?*PsExc;
pub extern fn ps_exc_new(code: i32) *PsExc;
pub extern fn ps_deliver() noreturn;
pub extern fn ps_report_quoted(g: *PsGrow, msg: *const PsBuf) void;
pub extern fn ps_grow_init(g: *PsGrow) void;
pub extern fn ps_grow_finish(g: *PsGrow, out: *PsBuf) void;

// The tuple-key machinery of issue #1368, living outside the ported zone.
pub extern fn ps_tuple_key_hash(key: ?*anyopaque) i64;
pub extern fn ps_tuple_key_eq(a: ?*anyopaque, b: ?*anyopaque) i32;
pub extern fn ps_tuple_key_repr(key: ?*anyopaque, out: *PsBuf) void;
pub extern fn ps_tuple_key_release(key: ?*anyopaque) void;

// Both allocation worlds the container cores use: ps_alloc/ps_free for the
// counted shells, the system pair for the dense arrays.
pub extern fn ps_alloc(n: i64) ?*anyopaque;
pub extern fn ps_free(p: ?*anyopaque) void;

pub extern fn memcmp(a: ?*const anyopaque, b: ?*const anyopaque, n: usize) c_int;
pub extern fn realloc(p: ?*anyopaque, n: usize) ?*anyopaque;
pub extern fn strlen(s: ?[*:0]const u8) usize;
pub extern fn write(fd: c_int, buf: ?*const anyopaque, n: usize) isize;
pub extern fn snprintf(buf: ?[*]u8, size: usize, fmt: [*:0]const u8, ...) c_int;
