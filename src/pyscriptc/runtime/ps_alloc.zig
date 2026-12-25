// The small-object allocator - the zig port of ps_alloc.c (stage 1 of
// #2337), line-for-line faithful to the C: same class table, same chunk
// geometry, same ownership tagging. The design notes in the C header
// comment apply verbatim; the port's divergences are language mechanics
// only:
//
// - zig atomics (@atomicLoad/@atomicStore/@atomicRmw/@cmpxchgStrong) in
//   place of the __atomic builtins, same orderings (unordered = relaxed).
// - threadlocal container vars in place of _Thread_local statics.
// - extern libc mmap/clock_gettime/sched_yield with comptime per-os
//   constants in place of the preprocessor's MAP_* selection; the
//   windows/wasm fallback compiles the window machinery away entirely.
// - ReleaseSafe adds bounds and overflow checks the C never had; the hot
//   paths are arithmetic on many-item pointers, which carry no bounds
//   state, so the checks land where they belong (array indexing, int
//   casts) rather than on every pointer step.

const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);
const builtin = @import("builtin");
const std = @import("std");

// The window reservation needs POSIX mmap semantics. Windows and WASI
// keep the system-malloc fallback for the whole allocator in v1, exactly
// as the C's fallback clause specifies.
const SA_SUPPORTED = builtin.os.tag != .windows and !builtin.cpu.arch.isWasm();

const MAP_PRIVATE: c_int = 0x02;
// MAP_ANON: 0x20 on linux and the BSDs-as-linux-like elf targets, 0x1000
// on macOS. MAP_NORESERVE (linux 0x4000) and MAP_FIXED_NOREPLACE (linux
// 0x100000) have no macOS equivalent; the C compiles them out with ifdef
// and the port gates the usages by os tag the same way.
const MAP_ANON: c_int = if (builtin.os.tag == .macos) 0x1000 else 0x20;
const MAP_NORESERVE: c_int = if (builtin.os.tag == .linux) 0x4000 else 0;
const MAP_FIXED_NOREPLACE: c_int = if (builtin.os.tag == .linux) 0x100000 else 0;
const PROT_READ_WRITE: c_int = 0x3; // PROT_READ | PROT_WRITE on every POSIX target here.
const CLOCK_MONOTONIC: c_int = 1;

extern fn mmap(addr: ?*anyopaque, len: usize, prot: c_int, flags: c_int, fd: c_int, offset: i64) ?*anyopaque;
extern fn clock_gettime(clk: c_int, ts: *CTimespec) c_int;
extern fn sched_yield() c_int;
extern fn memset(s: ?*anyopaque, c: c_int, n: usize) ?*anyopaque;

const CTimespec = extern struct {
    tv_sec: i64,
    tv_nsec: i64,
};


// Valgrind client requests: the pool's free-list recycling is invisible to
// memcheck otherwise, because blocks never return to the system allocator.
// The annotations mark a block NOACCESS when it enters a free list and
// UNDEFINED when it is carved back out, so use-after-free, double-free and
// writes into freed neighbors inside the pool raise memcheck errors exactly
// as system-malloc memory does natively. Off valgrind the magic sequences
// are no-op rotations; the RUNNING_ON_VALGRIND check is cached, so the cost
// on real hardware is one predicted branch per allocation operation.
// x86_64 only: the lane runs linux x86_64, other targets compile the
// no-op.
const VG_RUNNING: u64 = 0x1001;
const VG_MC_BASE: u64 = 0x4d430000; // 'M' << 24 | 'C' << 16
const VG_MAKE_NOACCESS: u64 = VG_MC_BASE;
const VG_MAKE_UNDEFINED: u64 = VG_MC_BASE + 1;
const VG_MAKE_DEFINED: u64 = VG_MC_BASE + 2;

inline fn vgClientRequest(req: u64, a1: u64, a2: u64) u64 {
    if (comptime builtin.cpu.arch != .x86_64) {
        return 0;
    }
    var args: [6]u64 = .{ req, a1, a2, 0, 0, 0 };
    const def: u64 = 0; // the default rdx carries when not under valgrind
    // The magic sequence as raw bytes: rolq $3/$13/$61/$51 %rdi - the
    // rotations sum to 128, an identity on the register - then
    // xchgq %rbx,%rbx. The byte form sidesteps the template's dollar
    // escaping eating the immediate rotation counts.
    const result = asm volatile (
        \\.byte 0x48, 0xc1, 0xc7, 0x03
        \\.byte 0x48, 0xc1, 0xc7, 0x0d
        \\.byte 0x48, 0xc1, 0xc7, 0x3d
        \\.byte 0x48, 0xc1, 0xc7, 0x33
        \\.byte 0x48, 0x87, 0xdb
        : [res] "={rdx}" (-> u64)
        : [ptr] "{rax}" (&args),
          [def] "{rdx}" (def)
        : .{ .memory = true }
    );
    return result;
}

var vg_cache: u8 = 2; // 2 = unchecked; the check is idempotent, races benign

inline fn vgOn() bool {
    if (comptime builtin.cpu.arch != .x86_64) {
        return false;
    }
    if (vg_cache == 2) {
        vg_cache = @intFromBool(vgClientRequest(VG_RUNNING, 0, 0) != 0);
    }
    return vg_cache == 1;
}

inline fn vgNoaccess(p: ?*anyopaque, sz: usize) void {
    if (vgOn()) {
        _ = vgClientRequest(VG_MAKE_NOACCESS, @intFromPtr(p), sz);
    }
}

inline fn vgUndefined(p: ?*anyopaque, sz: usize) void {
    if (vgOn()) {
        _ = vgClientRequest(VG_MAKE_UNDEFINED, @intFromPtr(p), sz);
    }
}

// DEFINED, not UNDEFINED, is the honest annotation when a block leaves a
// free list: every byte holds a real value (the link, the old contents),
// and ps_alloc memsets before handout anyway, so no uninitialised-read
// class exists inside pool memory. NOACCESS on free is what arms the
// use-after-free and double-free detection.
inline fn vgDefined(p: ?*anyopaque, sz: usize) void {
    if (vgOn()) {
        _ = vgClientRequest(VG_MAKE_DEFINED, @intFromPtr(p), sz);
    }
}

const SA_FINE_MAX: u32 = 128;
const SA_WIDE: u32 = 6;
const SA_NCLASS: usize = 40;
const SA_MAX: usize = 512;

inline fn saClass(n: usize) usize {
    const k = (n - 1) >> 3;
    return if (k < SA_FINE_MAX / 8) k else (k + SA_FINE_MAX / 8) >> 1;
}

inline fn saClassSize(c: usize) usize {
    if (c < SA_FINE_MAX / 8) {
        return (c + 1 + @intFromBool(c == SA_WIDE)) * 8;
    }
    return (c + 1 - SA_FINE_MAX / 16) * 16;
}

// The free-list link, safe-linked glibc-style (PROTECT_PTR): the stored
// value is the raw next pointer xored with this block's own address
// shifted right 12. An attacker overwriting the link with a chosen target
// cannot know the mangling key without a separate read primitive, and a
// linear heap overflow that tramples the link produces a misaligned or
// wild unmangled value, which the reveal path refuses with an abort
// instead of following. The head pointers live in thread-local and static
// memory outside the pool, so the in-block links are the whole forgeable
// surface. Cost is one shift and one xor per link write and per link
// read, all on paths already dominated by the memory access itself.
const PsSaBlock = extern struct {
    next: usize,
};

inline fn slKey(pos: *const PsSaBlock) usize {
    return @intFromPtr(pos) >> 12;
}

inline fn slProtect(pos: *const PsSaBlock, ptr: ?*PsSaBlock) usize {
    const raw: usize = if (ptr) |p| @intFromPtr(p) else 0;
    return slKey(pos) ^ raw;
}

inline fn slReveal(pos: *const PsSaBlock, mangled: usize) ?*PsSaBlock {
    const raw = slKey(pos) ^ mangled;
    if (raw == 0) {
        return null;
    }
    // Every pool block is 8-aligned: chunks are chunk-aligned and class
    // sizes are multiples of 8, so a link unmangling to a misaligned
    // value is corruption - either the link bytes were overwritten or the
    // block itself never was a live free-list member (double-free of a
    // reallocated block is the common case). Refusing loudly here converts
    // the free-list-overwrite exploit primitive into a crash.
    if (raw & 7 != 0) {
        ps.abort();
    }
    return @ptrFromInt(raw);
}

// Double-free detection on the owning thread's push: the block being
// pushed is already the head of its class list. The interleaved shapes
// the head comparison cannot see are caught instead by the reveal path's
// alignment refusal when the corruption is followed.
inline fn slDoubleFree(head: ?*PsSaBlock, blk: *PsSaBlock) void {
    if (head) |h| {
        if (h == blk) {
            ps.abort();
        }
    }
}

// The window: one process-wide reservation handed out in 4 MiB chunks.
// The chunk table records each chunk's owner as (tag << 0) | class in one
// uint16 - the tag in the high byte, the class in the low - or 0 for a
// chunk that holds no small blocks.
const SA_CHUNK_SHIFT: u6 = 22;
const SA_CHUNK: usize = @as(usize, 1) << SA_CHUNK_SHIFT;
const SA_WINDOW_CHUNKS: usize = 7168;
const SA_MAP_CHUNKS: usize = 8192;

var sa_chunks: [SA_WINDOW_CHUNKS]u16 = @splat(0);
var sa_chunk_map: [SA_MAP_CHUNKS]u16 = @splat(0);
var sa_map_first: usize = std_max;

const std_max: usize = ~@as(usize, 0);

var sa_window: ?[*]u8 = null;
var sa_window_chunks: usize = 0;
var sa_window_top: usize = 0;
var sa_window_refused: bool = false;
var sa_window_lock: u8 = 0;

fn saSpinTake(lock: *u8) void {
    while (@atomicRmw(u8, lock, .Xchg, 1, .acquire) != 0) {
        _ = sched_yield();
    }
}

fn saWindowLockTake() void {
    saSpinTake(&sa_window_lock);
}

fn saWindowLockDrop() void {
    @atomicStore(u8, &sa_window_lock, 0, .release);
}

inline fn saChunkSet(i: usize, v: u16) void {
    @atomicStore(u16, &sa_chunks[i], v, .unordered);
    if (sa_map_first != std_max) {
        @atomicStore(u16, &sa_chunk_map[sa_map_first + i], v, .unordered);
    }
}

fn saMap(span: usize) ?[*]u8 {
    const flags = MAP_PRIVATE | MAP_ANON | MAP_NORESERVE;
    const p = mmap(null, span, PROT_READ_WRITE, flags, -1, 0);
    // MAP_FAILED is (void*)-1; a null return is not POSIX but costs nothing
    // to refuse alongside it.
    if (p == null or @intFromPtr(p) == std_max) {
        return null;
    }
    return @ptrCast(p);
}

// The window slides within [4 GiB, 32 GiB): the fixed low range keeps the
// chunk map indexed by absolute address over exactly the first 32 GiB,
// keeps every window block inside the range the sanitizers shadow, and
// leaves the C library's own arena the room it expects.
const SA_WINDOW_LOW: usize = @as(usize, 4) << 30;
const SA_WINDOW_HIGH: usize = @as(usize, 32) << 30;

fn saMapFixed(at: usize, span: usize) ?[*]u8 {
    if (builtin.os.tag != .linux) {
        // Pre-4.17 kernels and non-linux POSIX have no exact-placement
        // primitive without clobber risk; the caller's fallback applies.
        return null;
    }
    const flags = MAP_PRIVATE | MAP_ANON | MAP_NORESERVE | MAP_FIXED_NOREPLACE;
    const p = mmap(@ptrFromInt(at), span, PROT_READ_WRITE, flags, -1, 0);
    if (p == null or @intFromPtr(p) == std_max) {
        return null;
    }
    return @ptrCast(p);
}

fn saWindowReserve() bool {
    censusMaybeRegister();
    if (@atomicLoad(?[*]u8, &sa_window, .acquire) != null) {
        return true;
    }
    saWindowLockTake();
    if (sa_window == null and !sa_window_refused) {
        var p: ?[*]u8 = null;
        const want: usize = SA_WINDOW_CHUNKS << SA_CHUNK_SHIFT;
        const minimum: usize = @as(usize, 1) << 30;
        var size: usize = want;
        var base: usize = SA_WINDOW_LOW;
        while (true) {
            if (builtin.os.tag != .linux) {
                // macOS and the other POSIX targets: the window goes
                // wherever the system puts it - correct through the
                // chunk-table lookup regardless.
                if (saMap(size)) |got| {
                    p = got;
                    break;
                }
                size /= 2;
                if (size < minimum) {
                    break;
                }
                continue;
            }
            // A slide candidate within the low range, whole chunks.
            const room: usize = SA_WINDOW_HIGH - SA_WINDOW_LOW - size;
            var slide: usize = 0;
            if (room != 0) {
                const slide_chunks = room >> SA_CHUNK_SHIFT;
                var r: usize = 0;
                if (builtin.os.tag == .linux) {
                    var tspec: CTimespec = undefined;
                    _ = clock_gettime(CLOCK_MONOTONIC, &tspec);
                    r = @as(usize, @bitCast(tspec.tv_nsec)) ^ (@as(usize, @bitCast(tspec.tv_sec)) << 20) ^ @intFromPtr(&r);
                } else {
                    r = @intFromPtr(&r);
                }
                if (slide_chunks != 0) {
                    slide = (r % (slide_chunks + 1)) << SA_CHUNK_SHIFT;
                }
            }
            if (saMapFixed(base + slide, size)) |got| {
                p = got;
                break;
            }
            // The candidate was occupied: slide forward a chunk at a time,
            // halve the window at the range end.
            base += SA_CHUNK;
            if (base + size > SA_WINDOW_HIGH) {
                base = SA_WINDOW_LOW;
                size /= 2;
                if (size < minimum) {
                    break;
                }
            }
        }
        if (p != null and size >= minimum) {
            sa_window_chunks = size >> SA_CHUNK_SHIFT;
            if (@intFromPtr(p.?) + size <= @as(usize, SA_MAP_CHUNKS) << SA_CHUNK_SHIFT) {
                sa_map_first = @intFromPtr(p.?) >> SA_CHUNK_SHIFT;
            }
            @atomicStore(?[*]u8, &sa_window, p, .release);
        } else {
            sa_window_refused = true;
        }
    }
    saWindowLockDrop();
    return @atomicLoad(?[*]u8, &sa_window, .acquire) != null;
}

// Takes one chunk for `owner` from the window's top with one atomic add;
// null when the window has no room left.
fn saChunkTake(owner: u16) ?[*]u8 {
    const w = @atomicLoad(?[*]u8, &sa_window, .acquire) orelse return null;
    const i = @atomicRmw(usize, &sa_window_top, .Add, 1, .monotonic);
    if (i >= sa_window_chunks) {
        return null;
    }
    saChunkSet(i, owner);
    const chunk = w + (i << SA_CHUNK_SHIFT);
    // The carve path never memsets: it relies on the OS zero-fill of the
    // fresh map, which memcheck does not model. DEFINED is the exact
    // contract - every byte reads as a real zero.
    vgDefined(chunk, SA_CHUNK);
    return chunk;
}

// Per-thread arenas: each thread carves its size classes from chunks of
// its own, so the common case never touches an atomic. The arena
// registers a tag at first use.
const SA_MAX_ARENAS: usize = 128;
const SA_TAG_NONE = 0x7f00;

const PsSaState = struct {
    tag: u64, // (index + 1) << 8 while registered
    free: [SA_NCLASS]?*PsSaBlock,
    bump: [SA_NCLASS]?[*]u8,
    lim: [SA_NCLASS]?[*]u8,
};

threadlocal var sa: PsSaState = .{
    .tag = SA_TAG_NONE,
    .free = @splat(null),
    .bump = @splat(null),
    .lim = @splat(null),
};

// The remote-free inboxes, one per registered arena: a lock-free Treiber
// stack of blocks other threads freed.
const PsSaRemote = struct {
    head: ?*PsSaBlock,
};

var sa_remotes: [SA_MAX_ARENAS]PsSaRemote = @splat(.{ .head = null });
var sa_arena_count: usize = 0;
threadlocal var sa_arena_index: usize = idx_none;

const idx_none: usize = ~@as(usize, 0);

fn saRegister() usize {
    if (sa_arena_index != idx_none) {
        return sa_arena_index;
    }
    const i = @atomicRmw(usize, &sa_arena_count, .Add, 1, .acq_rel);
    if (i >= SA_MAX_ARENAS) {
        // More threads than arenas: the arena stays unregistered, the tag
        // matches nothing, and every alloc falls to the slow path, which
        // uses the system allocator. Correct, only slower.
        sa_arena_index = idx_none - 1;
        return sa_arena_index;
    }
    sa_arena_index = i;
    sa.tag = @as(u64, i + 1) << 8;
    return i;
}

// Carves one block of class c from the bump frontier, or null when the
// chunk is full. The frontier is zeroed pages on first touch, so a fresh
// carve needs no memset - the reuse path zeroes instead.
inline fn saCarve(c: usize, sz: usize) ?*anyopaque {
    const p = sa.bump[c] orelse return null;
    const next = p + sz;
    const lim = sa.lim[c] orelse return null;
    if (@intFromPtr(next) > @intFromPtr(lim)) {
        return null;
    }
    sa.bump[c] = next;
    return @ptrCast(p);
}

fn saRefill(c: usize, sz: usize) ?*anyopaque {
    // Drain the remote inbox first: blocks other threads freed become this
    // arena's again, class by class. Cheap because refills are rare.
    const idx = sa_arena_index;
    if (idx < SA_MAX_ARENAS) {
        var inbox = @atomicRmw(?*PsSaBlock, &sa_remotes[idx].head, .Xchg, null, .acquire);
        while (inbox) |blk| {
            // The inbox chain is classless: each block's class comes from
            // its chunk-table entry.
            const w = @atomicLoad(?[*]u8, &sa_window, .unordered);
            const off = (@intFromPtr(blk) -% @intFromPtr(w.?)) >> SA_CHUNK_SHIFT;
            const bc: usize = sa_chunks[off] & 0xff;
            vgDefined(blk, saClassSize(bc));
            const next = slReveal(blk, blk.next);
            blk.next = slProtect(blk, sa.free[bc]);
            sa.free[bc] = blk;
            inbox = next;
        }
        if (sa.free[c]) |head| {
            vgDefined(head, sz);
            sa.free[c] = slReveal(head, head.next);
            _ = memset(head, 0, sz);
            return head;
        }
    }
    const chunk = saChunkTake(@truncate(sa.tag | @as(u64, c)));
    if (chunk == null) {
        // The window is exhausted or refused: small blocks fall to the
        // system allocator.
        const p = ps.calloc(1, sz);
        if (p == null) {
            ps.abort();
        }
        return p;
    }
    const bytes = SA_CHUNK / sz * sz;
    sa.bump[c] = chunk.? + sz;
    sa.lim[c] = chunk.? + bytes;
    return @ptrCast(chunk.?);
}

// The fast path: free-list pop, then bump carve, then the slow refill.
inline fn saAllocSmall(n: usize, zeroed: bool) ?*anyopaque {
    const c: usize = saClass(n);
    const sz = saClassSize(c);
    if (sa.free[c]) |head| {
        vgDefined(head, sz);
        sa.free[c] = slReveal(head, head.next);
        if (zeroed) {
            _ = memset(head, 0, sz);
        }
        return head;
    }
    if (saCarve(c, sz)) |p| {
        return p;
    }
    return saRefill(c, sz);
}

// Whether p is a small block of the calling thread's arena: the chunk
// map's entry xors with the thread's tag to below 256, and the low byte
// is the class.
inline fn saOwn(p: ?*const anyopaque, class_out: *u32) bool {
    const idx = @intFromPtr(p) >> SA_CHUNK_SHIFT;
    if (idx >= SA_MAP_CHUNKS) {
        return false;
    }
    const entry: u32 = sa_chunk_map[idx];
    const x = entry ^ @as(u32, @intCast(sa.tag & 0xffffffff));
    if (x < 256) {
        class_out.* = x;
        return true;
    }
    return false;
}

// The arena index of the tag in a chunk-table entry, or idx_none for the
// empty tag.
inline fn saEntryArena(entry: u32) usize {
    const t = entry & 0xff00;
    if (t == 0 or t == SA_TAG_NONE) {
        return idx_none;
    }
    return (t >> 8) - 1;
}

fn saFreeForeign(p: ?*anyopaque, entry: u32) void {
    const idx = saEntryArena(entry);
    if (idx < SA_MAX_ARENAS) {
        // Lock-free push onto the owner's inbox. The owner drains on
        // refill; if the owner thread has exited, the blocks strand with
        // its arena (the v1 leak, documented).
        const r = &sa_remotes[idx];
        const blk: *PsSaBlock = @ptrCast(@alignCast(p));
        while (true) {
            const head = @atomicLoad(?*PsSaBlock, &r.head, .unordered);
            blk.next = slProtect(blk, head);
            if (@cmpxchgStrong(?*PsSaBlock, &r.head, head, blk, .release, .monotonic) == null) {
                break;
            }
        }
        vgNoaccess(blk, saClassSize(entry & 0xff));
        return;
    }
    // A chunk-table entry of 0: not a small block at all.
    ps.free(p);
}

// The chunk-table entry of the chunk holding p, by the window base: the
// fallback when the chunk map does not answer. 0 outside the window.
fn saOwner(p: ?*const anyopaque) u32 {
    const w = @atomicLoad(?[*]u8, &sa_window, .acquire) orelse return 0;
    const off = @intFromPtr(p) -% @intFromPtr(w);
    if (off >= sa_window_chunks << SA_CHUNK_SHIFT) {
        return 0;
    }
    return sa_chunks[off >> SA_CHUNK_SHIFT];
}

inline fn saFreeSmall(p: ?*anyopaque) void {
    var c: u32 = 0;
    if (saOwn(p, &c)) {
        const blk: *PsSaBlock = @ptrCast(@alignCast(p));
        slDoubleFree(sa.free[c], blk);
        blk.next = slProtect(blk, sa.free[c]);
        sa.free[c] = blk;
        vgNoaccess(blk, saClassSize(c));
        return;
    }
    // The map may be empty or miss: the table answers by the window base.
    // Another arena's block goes to its owner's inbox; a non-window block
    // is the system allocator's.
    const entry = saOwner(p);
    if (entry != 0) {
        const x = entry ^ @as(u32, @intCast(sa.tag & 0xffffffff));
        if (x < 256) {
            const blk: *PsSaBlock = @ptrCast(@alignCast(p));
            slDoubleFree(sa.free[x], blk);
            blk.next = slProtect(blk, sa.free[x]);
            sa.free[x] = blk;
            vgNoaccess(blk, saClassSize(x));
            return;
        }
    }
    saFreeForeign(p, entry);
}

// The entry points keep the exact contract: zeroed memory, abort on
// failure. Memory from ps_alloc must be freed with ps_free - never the
// system free - and memory from the system malloc must never reach
// ps_free.
// The heap census: a debug observability surface, armed by the
// PS_HEAP_CENSUS environment variable. At process exit the walker scans
// every small-object chunk, classifies each block by its first word, and
// reports per-layout live object counts and bytes on stderr. Live means
// carved and not on any free list the walker can see - the exiting
// thread's own plus the remote inboxes, which covers single-threaded
// programs exactly (the leak-debugging case) and multi-threaded ones
// modulo the other threads' local lists. Blocks whose first word does
// not parse as a sane refcount word - raw index arrays, hash tables,
// never-carved zero memory - are tallied apart rather than attributed,
// so a leak report reads as objects by layout, not as noise. Program-
// lifetime immortals are not leaks and are excluded.
extern fn getenv(name: [*:0]const u8) ?[*:0]u8;
extern fn atexit(func: *const fn () callconv(.c) void) c_int;

var census_checked: bool = false;

fn censusMaybeRegister() void {
    if (census_checked) {
        return;
    }
    census_checked = true;
    const v = getenv("PS_HEAP_CENSUS") orelse return;
    if (v[0] == '1') {
        _ = atexit(psHeapCensus);
    }
}

// The free-set: a sorted dynamic array of every free-list block address,
// grown with the system allocator - the census must never touch the pool
// it inspects. Binary search answers membership.
var census_free_addrs: ?[*]usize = null;
var census_free_len: usize = 0;
var census_free_cap: usize = 0;

fn censusFreeNote(addr: usize) void {
    if (census_free_len == census_free_cap) {
        const cap = if (census_free_cap == 0) 4096 else census_free_cap * 2;
        const p = ps.calloc(cap, @sizeOf(usize));
        if (p == null) {
            return;
        }
        const arr: [*]usize = @ptrCast(@alignCast(p));
        if (census_free_addrs) |old_arr| {
            @memcpy(arr[0..census_free_len], old_arr[0..census_free_len]);
            ps.free(old_arr);
        }
        census_free_addrs = arr;
        census_free_cap = cap;
    }
    census_free_addrs.?[census_free_len] = addr;
    census_free_len += 1;
}

fn censusSort() void {
    const arr = census_free_addrs orelse return;
    std.mem.sort(usize, arr[0..census_free_len], {}, std.sort.asc(usize));
}

fn censusIsFree(addr: usize) bool {
    const arr = census_free_addrs orelse return false;
    var lo: usize = 0;
    var hi: usize = census_free_len;
    while (lo < hi) {
        const mid = (lo + hi) / 2;
        const v = arr[mid];
        if (v == addr) {
            return true;
        }
        if (v < addr) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return false;
}

fn censusCollectList(head_in: ?*PsSaBlock) void {
    var blk = head_in;
    while (blk) |b| {
        censusFreeNote(@intFromPtr(b));
        blk = slReveal(b, b.next);
    }
}

fn censusOut(comptime fmt: []const u8, args: anytype) void {
    var buf: [160]u8 = undefined;
    const s = std.fmt.bufPrint(&buf, fmt, args) catch return;
    _ = ps.write(2, s.ptr, s.len);
}

fn psHeapCensus() callconv(.c) void {
    if (!SA_SUPPORTED) {
        return;
    }
    const w = @atomicLoad(?[*]u8, &sa_window, .acquire) orelse return;
    // The free-set: this thread's class lists plus every remote inbox.
    var c: usize = 0;
    while (c < SA_NCLASS) : (c += 1) {
        censusCollectList(sa.free[c]);
    }
    var ai: usize = 0;
    while (ai < SA_MAX_ARENAS) : (ai += 1) {
        censusCollectList(@atomicLoad(?*PsSaBlock, &sa_remotes[ai].head, .unordered));
    }
    censusSort();
    var per_layout: [64]usize = [_]usize{0} ** 64;
    var per_layout_bytes: [64]usize = [_]usize{0} ** 64;
    var raw_blocks: usize = 0;
    var raw_bytes: usize = 0;
    const top = @atomicLoad(usize, &sa_window_top, .unordered);
    var i: usize = 0;
    while (i < top and i < sa_window_chunks) : (i += 1) {
        const entry = sa_chunks[i];
        if (entry == 0) {
            continue;
        }
        const class: usize = entry & 0xff;
        if (class >= SA_NCLASS) {
            continue;
        }
        const sz = saClassSize(class);
        const base = @intFromPtr(w) + (i << SA_CHUNK_SHIFT);
        var off: usize = 0;
        while (off + sz <= SA_CHUNK) : (off += sz) {
            const addr = base + off;
            const word = @as(*align(1) u64, @ptrFromInt(addr)).*;
            if (censusIsFree(addr)) {
                continue;
            }
            if (word == 0) {
                continue;
            }
            const count = word & 0xffffffff;
            const layout = (word >> 32) & 0x3fffffff;
            const program = (word >> 63) != 0;
            if (!program and count >= 1 and count < 0xffffffff and layout >= 1 and layout < 64) {
                per_layout[layout] += 1;
                per_layout_bytes[layout] += sz;
            } else {
                raw_blocks += 1;
                raw_bytes += sz;
            }
        }
    }
    censusOut("heap census: live objects by layout\n", .{});
    var li: usize = 0;
    while (li < 64) : (li += 1) {
        if (per_layout[li] != 0) {
            censusOut("  layout {d}: {d} objects, {d} bytes\n", .{ li, per_layout[li], per_layout_bytes[li] });
        }
    }
    censusOut("  unattributed: {d} blocks, {d} bytes\n", .{ raw_blocks, raw_bytes });
}

pub fn ps_alloc(n: i64) callconv(.c) ?*anyopaque {
    var size: i64 = n;
    if (size < 1) {
        size = 1;
    }
    if (SA_SUPPORTED) {
        const usize_size: usize = @intCast(size);
        if (usize_size <= SA_MAX and saWindowReserve()) {
            _ = saRegister();
            if (sa_arena_index < SA_MAX_ARENAS) {
                return saAllocSmall(usize_size, true);
            }
        }
    }
    const p = ps.calloc(1, @intCast(size));
    if (p == null) {
        ps.abort();
    }
    return p;
}

pub fn ps_free(p: ?*anyopaque) callconv(.c) void {
    if (p == null) {
        return;
    }
    if (SA_SUPPORTED) {
        saFreeSmall(p);
    } else {
        ps.free(p);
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
    @export(&ps_alloc, .{ .name = "ps_alloc", .visibility = .hidden });
    @export(&ps_free, .{ .name = "ps_free", .visibility = .hidden });
}
