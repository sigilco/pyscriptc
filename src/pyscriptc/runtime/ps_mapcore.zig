// The map container core - the zig port of ps_rt.c's map operations: the
// open-addressing index (#382), the owning put family, the teardown walk,
// delete/reset and the iteration-order cache. Line-for-line faithful; the
// hash mixing uses zig's wrapping operators exactly where the C relies on
// unsigned wraparound.

const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);

pub extern fn ps_rc_atomic_sub(word: *u64) u64;

fn mix64(x_in: u64) u64 {
    var x = x_in;
    x +%= 0x9E3779B97F4A7C15;
    x = (x ^ (x >> 30)) *% 0xBF58476D1CE4E5B9;
    x = (x ^ (x >> 27)) *% 0x94D049BB133111EB;
    return x ^ (x >> 31);
}

fn keyHash(m: *ps.PsMap, key: ?*const anyopaque) i64 {
    if (m.key_kind == 1) {
        var k: i64 = 0;
        _ = ps.memcpy(&k, key, 8);
        return @bitCast(mix64(@bitCast(k)));
    }
    if (m.key_kind == 4) {
        // The tuple key (issue #1368): the cell holds the record's pointer
        // and the record hashes field-wise, the way CPython hashes a
        // tuple.
        var rec: ?*anyopaque = null;
        _ = ps.memcpy(@ptrCast(&rec), key, @sizeOf(?*anyopaque));
        return ps.ps_tuple_key_hash(rec);
    }
    var b: ps.PsBuf = undefined;
    _ = ps.memcpy(&b, key, @sizeOf(ps.PsBuf));
    var h: u64 = 0xCBF29CE484222325;
    var i: i64 = 0;
    while (i < b.len) : (i += 1) {
        h ^= b.data.?[@intCast(i)];
        h *%= 0x100000001B3;
    }
    return @bitCast(mix64(h));
}

const DEAD_HASH: i64 = std_math_minint_i64;
const std_math_minint_i64: i64 = -9223372036854775808;

// The probe table is a power of two with two slots per dense row, so the
// load never passes one half and a probe always ends on an empty slot.
fn slotCount(cap: i64) i64 {
    const want = cap * 2;
    var n: i64 = 16;
    while (n < want) {
        n *= 2;
    }
    return n;
}

// Rebuild the probe table from the cached hashes.
fn indexBuild(m: *ps.PsMap) void {
    const n = slotCount(m.cap);
    const slots_raw = ps.calloc(@intCast(n), @sizeOf(i32));
    if (slots_raw == null) {
        ps.abort();
    }
    ps.free(@ptrCast(m.slots));
    m.slots = @ptrCast(@alignCast(slots_raw));
    m.slot_count = n;
    m.slot_mask = @intCast(n - 1);
    m.tombs = 0;
    const mask: u64 = @bitCast(@as(i64, m.slot_mask));
    var i: i64 = 0;
    while (i < m.rows) : (i += 1) {
        if (m.hashes.?[@intCast(i)] == DEAD_HASH) {
            continue;
        }
        var at: usize = @intCast(@as(u64, @bitCast(m.hashes.?[@intCast(i)])) & mask);
        while (m.slots.?[at] != 0) {
            at = (at + 1) & @as(usize, @intCast(m.slot_mask));
        }
        m.slots.?[at] = @intCast(i + 1);
    }
}

pub fn ps_map_new_k(key_kind: i32, key_size: i64, val_size: i64, cap: i64, val_kind: i32) callconv(.c) ?*ps.PsMap {
    if (cap < 0 or key_size <= 0 or val_size <= 0) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    // ps_alloc, not the arena: the teardown discipline frees map shells
    // individually, and the bump-allocated arena memory is never freed
    // per object.
    const m: *ps.PsMap = @ptrCast(@alignCast(ps.ps_alloc(@sizeOf(ps.PsMap)).?));
    m.rc = ps.rcNew(ps.PS_LAYOUT_DICT);
    m.key_kind = key_kind;
    m.val_kind = val_kind;
    m.key_size = key_size;
    m.val_size = val_size;
    m.cap = cap;
    m.len = 0;
    m.rows = 0;
    if (cap > 0) {
        m.keys = ps.calloc(@intCast(cap), @intCast(key_size));
        m.vals = ps.calloc(@intCast(cap), @intCast(val_size));
        m.hashes = @ptrCast(@alignCast(ps.calloc(@intCast(cap), @sizeOf(i64))));
        m.order = @ptrCast(@alignCast(ps.calloc(@intCast(cap), @sizeOf(i32))));
        m.orderpos = @ptrCast(@alignCast(ps.calloc(@intCast(cap), @sizeOf(i32))));
        if (m.keys == null or m.vals == null or m.hashes == null or m.order == null or m.orderpos == null) {
            ps.abort();
        }
        indexBuild(m);
    }
    return m;
}

// The untagged legacy entry point: kind 0, the leak-safe default.
pub fn ps_map_new(key_kind: i32, key_size: i64, val_size: i64, cap: i64) callconv(.c) ?*ps.PsMap {
    return ps_map_new_k(key_kind, key_size, val_size, cap, 0);
}

pub fn ps_map_len(m: *ps.PsMap) callconv(.c) i64 {
    return m.len;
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

fn keyEq(m: *ps.PsMap, a: ?*const anyopaque, b: ?*const anyopaque) bool {
    if (m.key_kind == 1) {
        var ka: i64 = 0;
        var kb: i64 = 0;
        _ = ps.memcpy(&ka, a, 8);
        _ = ps.memcpy(&kb, b, 8);
        return ka == kb;
    }
    if (m.key_kind == 4) {
        // The tuple key (issue #1368): the cells hold the records'
        // pointers and the records compare field-wise.
        var ra: ?*anyopaque = null;
        var rb: ?*anyopaque = null;
        _ = ps.memcpy(@ptrCast(&ra), a, @sizeOf(?*anyopaque));
        _ = ps.memcpy(@ptrCast(&rb), b, @sizeOf(?*anyopaque));
        return ps.ps_tuple_key_eq(ra, rb) != 0;
    }
    var ba: ps.PsBuf = undefined;
    var bb: ps.PsBuf = undefined;
    _ = ps.memcpy(&ba, a, 16);
    _ = ps.memcpy(&bb, b, 16);
    return bufEq(ba, bb);
}

// The dense row holding key, or -1 when it is absent.
fn mapFind(m: *ps.PsMap, key: ?*const anyopaque) i64 {
    if (m.slot_mask == 0 or m.len == 0) {
        return -1;
    }
    const h = keyHash(m, key);
    const mask: u64 = @bitCast(@as(i64, m.slot_mask));
    var at: usize = @intCast(@as(u64, @bitCast(h)) & mask);
    const kstride: usize = @intCast(m.key_size);
    const kbase: [*]u8 = @ptrCast(m.keys.?);
    while (m.slots.?[at] != 0) {
        const cell = m.slots.?[at];
        if (cell > 0) {
            const i: usize = @intCast(cell - 1);
            if (m.hashes.?[i] == h and keyEq(m, kbase + i * kstride, key)) {
                return cell - 1;
            }
        }
        at = (at + 1) & @as(usize, @intCast(m.slot_mask));
    }
    return -1;
}

fn mapGrow(m: *ps.PsMap) void {
    const cap: i64 = if (m.cap == 0) 4 else m.cap * 2;
    if (cap < m.rows + 1) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    if (@as(u64, @intCast(cap)) > ~@as(u64, 0) / @as(u64, @intCast(m.key_size)) or
        @as(u64, @intCast(cap)) > ~@as(u64, 0) / @as(u64, @intCast(m.val_size)))
    {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    const keys = ps.realloc(m.keys, @as(usize, @intCast(cap)) * @as(usize, @intCast(m.key_size)));
    const vals = ps.realloc(m.vals, @as(usize, @intCast(cap)) * @as(usize, @intCast(m.val_size)));
    const hashes = ps.realloc(@ptrCast(m.hashes), @as(usize, @intCast(cap)) * @sizeOf(i64));
    const order = ps.realloc(@ptrCast(m.order), @as(usize, @intCast(cap)) * @sizeOf(i32));
    const orderpos = ps.realloc(@ptrCast(m.orderpos), @as(usize, @intCast(cap)) * @sizeOf(i32));
    if (keys == null or vals == null or hashes == null or order == null or orderpos == null) {
        ps.abort();
    }
    m.keys = keys;
    m.vals = vals;
    m.hashes = @ptrCast(@alignCast(hashes));
    m.order = @ptrCast(@alignCast(order));
    m.orderpos = @ptrCast(@alignCast(orderpos));
    m.cap = cap;
    indexBuild(m);
}

fn mapPutImpl(m: *ps.PsMap, key: ?*anyopaque, val: ?*anyopaque, owning: i32) void {
    if (m.slot_mask == 0) {
        indexBuild(m);
    }
    const h = keyHash(m, key);
    const mask: u64 = @bitCast(@as(i64, m.slot_mask));
    var at: usize = @intCast(@as(u64, @bitCast(h)) & mask);
    const kstride: usize = @intCast(m.key_size);
    const vstride: usize = @intCast(m.val_size);
    const buf_size: usize = @sizeOf(ps.PsBuf);
    const ptr_size: usize = @sizeOf(?*anyopaque);
    while (m.slots.?[at] != 0) {
        const cell = m.slots.?[at];
        if (cell > 0) {
            const i: usize = @intCast(cell - 1);
            // The arrays are only dereferenced on a hit, exactly as the C:
            // a cap-0 map probes an empty table with null keys/vals, and
            // the insert path below grows them first.
            const kbase: [*]u8 = @ptrCast(m.keys.?);
            const vbase: [*]u8 = @ptrCast(m.vals.?);
            if (m.hashes.?[i] == h and keyEq(m, kbase + i * kstride, key)) {
                var old_val: ?[*]u8 = null;
                var old_obj: ?*anyopaque = null;
                if (owning == 1 and vstride == buf_size) {
                    old_val = @as(*ps.PsBuf, @ptrCast(@alignCast(vbase + i * vstride))).data;
                }
                if (owning == 2 and vstride == ptr_size) {
                    old_obj = @as(*?*anyopaque, @ptrCast(@alignCast(vbase + i * vstride))).*;
                }
                _ = ps.memcpy(vbase + i * vstride, val, vstride);
                // CPython keeps the first equal key object. The incoming
                // probe record was freshly packed for this store, so its
                // ownership dies here rather than riding the row.
                consumeTupleProbe(m, key);
                if (owning != 0) {
                    if (kstride == buf_size) {
                        // CPython keeps the first equal key object. The
                        // incoming key's container reference was
                        // speculative.
                        ps.ps_rt_str_release(@as(*ps.PsBuf, @ptrCast(@alignCast(key))).data);
                    }
                    ps.ps_rt_str_release(old_val);
                    if (old_obj != null) {
                        ps_obj_release(old_obj);
                    }
                }
                return;
            }
        }
        at = (at + 1) & @as(usize, @intCast(m.slot_mask));
    }
    if (m.rows == m.cap) {
        mapGrow(m);
    }
    // Delete-heavy workloads fill the table with tombstones; rebuild when
    // they pass a quarter of the table so the probes stay short.
    if (m.tombs * 4 >= m.slot_count) {
        indexBuild(m);
    }
    // The grow/rebuild may have re-based every array and the table; read
    // them fresh.
    const kbase2: [*]u8 = @ptrCast(m.keys.?);
    const vbase2: [*]u8 = @ptrCast(m.vals.?);
    const mask2: u64 = @bitCast(@as(i64, m.slot_mask));
    at = @intCast(@as(u64, @bitCast(h)) & mask2);
    while (m.slots.?[at] != 0) {
        at = (at + 1) & @as(usize, @intCast(m.slot_mask));
    }
    const i: usize = @intCast(m.rows);
    m.rows += 1;
    m.len += 1;
    _ = ps.memcpy(kbase2 + i * kstride, key, kstride);
    m.hashes.?[i] = h;
    m.slots.?[at] = @intCast(i + 1);
    // The order cache holds the live rows in insertion order. It is
    // appendable while it is in sync; a delete leaves a hole in it, so
    // the next iteration rebuilds it from the dense rows.
    if (m.order_dirty == 0 and m.order_len < m.cap) {
        m.order.?[@intCast(m.order_len)] = @intCast(i);
        m.orderpos.?[i] = @intCast(m.order_len);
        m.order_len += 1;
    } else {
        m.order_dirty = 1;
    }
    _ = ps.memcpy(vbase2 + i * vstride, val, vstride);
}

pub fn ps_map_put(m: *ps.PsMap, key: ?*anyopaque, val: ?*anyopaque) callconv(.c) void {
    mapPutImpl(m, key, val, 0);
}

pub fn ps_map_put_owning(m: *ps.PsMap, key: ?*anyopaque, val: ?*anyopaque) callconv(.c) void {
    mapPutImpl(m, key, val, 1);
}

pub fn ps_map_put_owning_obj(m: *ps.PsMap, key: ?*anyopaque, val: ?*anyopaque) callconv(.c) void {
    mapPutImpl(m, key, val, 2);
}

pub extern fn ps_obj_release(obj: ?*anyopaque) void;
pub extern fn ps_seq_new_k(elem: i64, n: i64, cell_kind: i32) ?*ps.PsSeq;
pub extern fn ps_seq_set(s: *ps.PsSeq, i: i64, src: ?*anyopaque) void;

// The map twin of ps_seq_release_objects: the teardown a proven
// nonescaping dict with shell values gets at scope exit.
pub fn ps_map_release_objects(m_in: ?*ps.PsMap) callconv(.c) void {
    if (m_in == null) {
        return;
    }
    const m = m_in.?;
    if (ps.rcIsImmortal(m.rc)) {
        return;
    }
    if (ps.rcThreaded()) {
        const next = ps_rc_atomic_sub(&m.rc);
        if (ps.rcCount(next) != 0) {
            return;
        }
    } else {
        const count = ps.rcCount(m.rc);
        if (count > 1) {
            m.rc -= 1;
            return;
        }
        if (count == 0) {
            const msg = "release of dead map\n";
            _ = ps.write(2, msg.ptr, msg.len);
            ps.abort();
        }
    }
    // The row walk ends the container's references: shell values when
    // val_kind tags them, str keys whenever the rows carry them.
    const ptr_size: usize = @sizeOf(?*anyopaque);
    const buf_size: usize = @sizeOf(ps.PsBuf);
    const walk_vals = m.vals != null and m.val_kind == 2 and m.val_size == ptr_size;
    const walk_str_vals = m.vals != null and m.val_kind == 1 and m.val_size == buf_size;
    const walk_keys = m.keys != null and m.key_kind != 1 and m.key_kind != 4 and m.key_size == buf_size;
    const walk_tuple_keys = m.keys != null and m.key_kind == 4 and m.key_size == ptr_size;
    if (walk_vals or walk_str_vals or walk_keys or walk_tuple_keys) {
        const vstride: usize = @intCast(m.val_size);
        const kstride: usize = @intCast(m.key_size);
        const vbase: [*]u8 = @ptrCast(m.vals.?);
        const kbase: [*]u8 = @ptrCast(m.keys.?);
        var i: i64 = 0;
        while (i < m.rows) : (i += 1) {
            const ui: usize = @intCast(i);
            if (m.hashes.?[ui] == DEAD_HASH) {
                continue;
            }
            if (walk_vals) {
                const val = @as(*?*anyopaque, @ptrCast(@alignCast(vbase + ui * vstride))).*;
                ps_obj_release(val);
            }
            if (walk_str_vals) {
                const val: *ps.PsBuf = @ptrCast(@alignCast(vbase + ui * vstride));
                const vdata = val.data;
                val.data = null;
                ps.ps_rt_str_release(vdata);
            }
            if (walk_keys) {
                const key: *ps.PsBuf = @ptrCast(@alignCast(kbase + ui * kstride));
                const data = key.data;
                key.data = null;
                ps.ps_rt_str_release(data);
            }
            if (walk_tuple_keys) {
                const rec = @as(*?*anyopaque, @ptrCast(@alignCast(kbase + ui * kstride))).*;
                ps.ps_tuple_key_release(rec);
            }
        }
    }
    ps.free(@ptrCast(m.slots));
    ps.free(@ptrCast(m.hashes));
    ps.free(@ptrCast(m.order));
    ps.free(@ptrCast(m.orderpos));
    ps.free(m.keys);
    ps.free(m.vals);
    ps_disown(m);
    ps.ps_free(m);
}

pub extern fn ps_disown(obj: ?*anyopaque) void;

// Tuple-key operations consume the freshly packed probe record. This keeps
// the ownership balanced even where the operation raises: a store transfers
// the record into the row or ends it on overwrite, while reads, membership
// tests and deletes end it after the hash/equality probe.
fn consumeTupleProbe(m: *ps.PsMap, key: ?*anyopaque) void {
    if (m.key_kind != 4) {
        return;
    }
    var rec: ?*anyopaque = null;
    _ = ps.memcpy(@ptrCast(&rec), key, @sizeOf(?*anyopaque));
    ps.ps_tuple_key_release(rec);
}

pub fn ps_map_release_objects_rebind(m: ?*ps.PsMap, next: ?*ps.PsMap) callconv(.c) void {
    if (m != next) {
        ps_map_release_objects(m);
    }
}

pub fn ps_map_get(m: *ps.PsMap, key: ?*anyopaque, out: ?*anyopaque) callconv(.c) void {
    const at = mapFind(m, key);
    if (at < 0) {
        // CPython's KeyError message is the key's repr: 'missing' or 42.
        var msg: [280]u8 = undefined;
        if (m.key_kind == 1) {
            const k = @as(*i64, @ptrCast(@alignCast(key))).*;
            _ = ps.snprintf(&msg, 280, "%lld", @as(c_longlong, k));
        } else if (m.key_kind == 4) {
            // The tuple key (issue #1368): the message is the tuple's
            // repr, the way a str key's message is the str's repr.
            var rec: ?*anyopaque = null;
            _ = ps.memcpy(@ptrCast(&rec), key, @sizeOf(?*anyopaque));
            var repr: ps.PsBuf = undefined;
            ps.ps_tuple_key_repr(rec, &repr);
            const plen: c_int = @intCast(if (repr.len < 250) repr.len else 250);
            _ = ps.snprintf(&msg, 280, "%.*s", plen, repr.data);
            ps.ps_rt_str_release(repr.data);
        } else {
            const k: *ps.PsBuf = @ptrCast(@alignCast(key));
            var g: ps.PsGrow = undefined;
            var quoted: ps.PsBuf = undefined;
            ps.ps_grow_init(&g);
            ps.ps_report_quoted(&g, k);
            ps.ps_grow_finish(&g, &quoted);
            const plen: c_int = @intCast(if (quoted.len < 250) quoted.len else 250);
            _ = ps.snprintf(&msg, 280, "%.*s", plen, quoted.data);
            ps.free(@ptrCast(quoted.data));
        }
        const e = ps.ps_exc_new(ps.PS_KEY);
        _ = ps.snprintf(e.message.data, 256, "%s", @as([*:0]const u8, @ptrCast(&msg)));
        e.message.len = @intCast(ps.strlen(@ptrCast(e.message.data)));
        e.flags = ps.PS_EXC_FLAG_PREQUOTED;
        ps.ps_current = e;
        consumeTupleProbe(m, key);
        ps.ps_deliver();
    }
    _ = ps.memcpy(out, @as([*]u8, @ptrCast(m.vals.?)) + @as(usize, @intCast(at)) * @as(usize, @intCast(m.val_size)), @intCast(m.val_size));
    consumeTupleProbe(m, key);
}

pub fn ps_map_has(m: *ps.PsMap, key: ?*anyopaque) callconv(.c) i32 {
    const hit = mapFind(m, key) >= 0;
    consumeTupleProbe(m, key);
    return @intFromBool(hit);
}

// Delete the key the probe finds: the dense row is marked dead and its
// slot becomes a tombstone, so the probe chain of the other keys stays
// intact and the survivors keep their insertion order.
pub fn ps_map_delete(m: *ps.PsMap, key: ?*anyopaque) callconv(.c) i64 {
    const at = mapFind(m, key);
    if (at < 0) {
        consumeTupleProbe(m, key);
        return -1;
    }
    const h = m.hashes.?[@intCast(at)];
    const mask: u64 = @bitCast(@as(i64, m.slot_mask));
    var slot: usize = @intCast(@as(u64, @bitCast(h)) & mask);
    while (m.slots.?[slot] != 0) {
        if (m.slots.?[slot] > 0 and m.slots.?[slot] - 1 == at) {
            m.slots.?[slot] = -1;
            m.tombs += 1;
            break;
        }
        slot = (slot + 1) & @as(usize, @intCast(m.slot_mask));
    }
    m.hashes.?[@intCast(at)] = DEAD_HASH;
    m.len -= 1;
    // The order cache holds the live rows in insertion order. A delete
    // leaves a hole at the dead row's position; while the cache is in
    // sync that hole is closed in place, so a pop-heavy LRU workload
    // does not force a full rebuild on the next iteration.
    if (m.order_dirty == 0 and m.order != null) {
        const p = m.orderpos.?[@intCast(at)];
        if (0 <= p and p < m.order_len) {
            var i: i64 = p;
            while (i < m.order_len - 1) : (i += 1) {
                m.order.?[@intCast(i)] = m.order.?[@intCast(i + 1)];
                m.orderpos.?[@intCast(m.order.?[@intCast(i)])] = @intCast(i);
            }
            m.order_len -= 1;
        }
    } else {
        m.order_dirty = 1;
    }
    consumeTupleProbe(m, key);
    return at;
}

// Owning-delete twin for emitted str/bytes dictionaries.
pub fn ps_map_del_owning(m: *ps.PsMap, key: ?*anyopaque) callconv(.c) void {
    const at = mapFind(m, key);
    if (at < 0) {
        consumeTupleProbe(m, key);
        ps.ps_raise_code(ps.PS_KEY);
    }
    const uat: usize = @intCast(at);
    const kstride: usize = @intCast(m.key_size);
    const vstride: usize = @intCast(m.val_size);
    const kbase: [*]u8 = @ptrCast(m.keys.?);
    const vbase: [*]u8 = @ptrCast(m.vals.?);
    const buf_size: usize = @sizeOf(ps.PsBuf);
    const ptr_size: usize = @sizeOf(?*anyopaque);
    var old_key: ?[*]u8 = null;
    var old_tuple_key: ?*anyopaque = null;
    var old_val: ?[*]u8 = null;
    if (m.key_kind == 4 and kstride == ptr_size) {
        old_tuple_key = @as(*?*anyopaque, @ptrCast(@alignCast(kbase + uat * kstride))).*;
    } else if (kstride == buf_size) {
        old_key = @as(*ps.PsBuf, @ptrCast(@alignCast(kbase + uat * kstride))).data;
    }
    if (vstride == buf_size) {
        old_val = @as(*ps.PsBuf, @ptrCast(@alignCast(vbase + uat * vstride))).data;
    }
    var old_obj: ?*anyopaque = null;
    if (m.val_kind == 2 and vstride == ptr_size) {
        old_obj = @as(*?*anyopaque, @ptrCast(@alignCast(vbase + uat * vstride))).*;
    }
    _ = ps_map_delete(m, key);
    ps.ps_tuple_key_release(old_tuple_key);
    ps.ps_rt_str_release(old_key);
    ps.ps_rt_str_release(old_val);
    if (old_obj != null) {
        ps_obj_release(old_obj);
    }
}

// Drop every key: the probe table is emptied and the dense rows are
// released, so the map is empty but keeps its capacity.
pub fn ps_map_reset(m: *ps.PsMap) callconv(.c) void {
    const kstride: usize = @intCast(m.key_size);
    const vstride: usize = @intCast(m.val_size);
    const buf_size: usize = @sizeOf(ps.PsBuf);
    const ptr_size: usize = @sizeOf(?*anyopaque);
    var r: i64 = 0;
    while (r < m.rows) : (r += 1) {
        const ur: usize = @intCast(r);
        if (m.hashes.?[ur] == DEAD_HASH) {
            continue;
        }
        if (m.key_kind == 4 and kstride == ptr_size) {
            const rec = @as(*?*anyopaque, @ptrCast(@alignCast(@as([*]u8, @ptrCast(m.keys.?)) + ur * kstride))).*;
            ps.ps_tuple_key_release(rec);
        } else if (kstride == buf_size) {
            ps.ps_rt_str_release(@as(*ps.PsBuf, @ptrCast(@alignCast(@as([*]u8, @ptrCast(m.keys.?)) + ur * kstride))).data);
        }
        if (vstride == buf_size) {
            ps.ps_rt_str_release(@as(*ps.PsBuf, @ptrCast(@alignCast(@as([*]u8, @ptrCast(m.vals.?)) + ur * vstride))).data);
        }
        if (m.val_kind == 2 and vstride == ptr_size) {
            const member = @as(*?*anyopaque, @ptrCast(@alignCast(@as([*]u8, @ptrCast(m.vals.?)) + ur * vstride))).*;
            if (member != null) {
                ps_obj_release(member);
            }
        }
    }
    if (m.slot_count > 0) {
        _ = ps.memset(m.slots, 0, @as(usize, @intCast(m.slot_count)) * @sizeOf(i32));
    }
    m.tombs = 0;
    m.len = 0;
    m.rows = 0;
    m.order_len = 0;
    m.order_dirty = 0;
}

// The dense row of the live key at iteration position p: order[p] when
// the order cache is current, else a rebuild first.
fn mapRowAt(m: *ps.PsMap, p: i64) i64 {
    if (p < 0 or p >= m.len) {
        return -1;
    }
    if (m.order == null or m.order_len < m.len) {
        m.order_dirty = 1;
    }
    if (m.order_dirty != 0) {
        var live: i64 = 0;
        var r: i64 = 0;
        while (r < m.rows and live < m.len) : (r += 1) {
            if (m.hashes.?[@intCast(r)] != DEAD_HASH) {
                m.order.?[@intCast(live)] = @intCast(r);
                m.orderpos.?[@intCast(r)] = @intCast(live);
                live += 1;
            }
        }
        m.order_len = live;
        m.order_dirty = 0;
    }
    return m.order.?[@intCast(p)];
}

pub fn ps_map_key_at(m: *ps.PsMap, i: i64, out: ?*anyopaque) callconv(.c) void {
    const r = mapRowAt(m, i);
    if (r < 0) {
        ps.ps_raise_code(ps.PS_INDEX);
    }
    _ = ps.memcpy(out, @as([*]u8, @ptrCast(m.keys.?)) + @as(usize, @intCast(r)) * @as(usize, @intCast(m.key_size)), @intCast(m.key_size));
}

pub fn ps_dict_keys(m: *ps.PsMap) callconv(.c) ?*ps.PsSeq {
    // The kind tag rides with the key width: str keys are the counted
    // members the teardown walk releases; int keys stay kind 0.
    const kkind: i32 = if (m.key_size == @sizeOf(ps.PsBuf)) 1 else 0;
    const seq = ps_seq_new_k(m.key_size, m.len, kkind).?;
    const kstride: usize = @intCast(m.key_size);
    var p: i64 = 0;
    while (p < m.len) : (p += 1) {
        const kbase: [*]u8 = @ptrCast(m.keys.?);
        const r = mapRowAt(m, p);
        const cell = kbase + @as(usize, @intCast(r)) * kstride;
        if (m.key_size == @sizeOf(ps.PsBuf)) {
            ps.ps_rt_str_retain(@as(*ps.PsBuf, @ptrCast(@alignCast(cell))).data);
        }
        ps_seq_set(seq, p, cell);
    }
    return seq;
}

pub fn ps_map_val_at(m: *ps.PsMap, i: i64, out: ?*anyopaque) callconv(.c) void {
    const r = mapRowAt(m, i);
    if (r < 0) {
        ps.ps_raise_code(ps.PS_INDEX);
    }
    _ = ps.memcpy(out, @as([*]u8, @ptrCast(m.vals.?)) + @as(usize, @intCast(r)) * @as(usize, @intCast(m.val_size)), @intCast(m.val_size));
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
    @export(&ps_map_new_k, .{ .name = "ps_map_new_k", .visibility = .hidden });
    @export(&ps_map_new, .{ .name = "ps_map_new", .visibility = .hidden });
    @export(&ps_map_len, .{ .name = "ps_map_len", .visibility = .hidden });
    @export(&ps_map_put, .{ .name = "ps_map_put", .visibility = .hidden });
    @export(&ps_map_put_owning, .{ .name = "ps_map_put_owning", .visibility = .hidden });
    @export(&ps_map_put_owning_obj, .{ .name = "ps_map_put_owning_obj", .visibility = .hidden });
    @export(&ps_map_release_objects, .{ .name = "ps_map_release_objects", .visibility = .hidden });
    @export(&ps_map_release_objects_rebind, .{ .name = "ps_map_release_objects_rebind", .visibility = .hidden });
    @export(&ps_map_get, .{ .name = "ps_map_get", .visibility = .hidden });
    @export(&ps_map_has, .{ .name = "ps_map_has", .visibility = .hidden });
    @export(&ps_map_delete, .{ .name = "ps_map_delete", .visibility = .hidden });
    @export(&ps_map_del_owning, .{ .name = "ps_map_del_owning", .visibility = .hidden });
    @export(&ps_map_reset, .{ .name = "ps_map_reset", .visibility = .hidden });
    @export(&ps_map_key_at, .{ .name = "ps_map_key_at", .visibility = .hidden });
    @export(&ps_dict_keys, .{ .name = "ps_dict_keys", .visibility = .hidden });
    @export(&ps_map_val_at, .{ .name = "ps_map_val_at", .visibility = .hidden });
}
