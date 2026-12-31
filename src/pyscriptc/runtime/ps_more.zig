// The list/dict method cores, str tier-2 methods and scalar casts - the
// zig port of ps_more.c, line-for-line faithful: same walks, same raise
// words, same exponential-copy and scan shapes. The port's divergences are
// language mechanics only:
//
// - extern libc qsort/memmove/memchr with callconv(.c) comparators in
//   place of the C's static qsort callbacks.
// - std.math.inf/nan and the x != x test in place of the math.h macros.
// - ReleaseSafe adds bounds and overflow checks the C never had; the scans
//   run on many-item pointers exactly where the C runs on raw pointers.

const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);

extern fn memmove(dst: ?*anyopaque, src: ?*const anyopaque, n: usize) ?*anyopaque;
extern fn memchr(s: ?*const anyopaque, c: c_int, n: usize) ?*const anyopaque;
extern fn qsort(base: ?*anyopaque, nmemb: usize, size: usize, compar: *const fn (?*const anyopaque, ?*const anyopaque) callconv(.c) c_int) void;
extern fn ps_seq_new(elem: i64, n: i64) ?*ps.PsSeq;
extern fn ps_seq_push(s: *ps.PsSeq, src: ?*const anyopaque) void;
extern fn ps_seq_index_invalidate(s: *ps.PsSeq) void;
extern fn ps_map_delete(m: *ps.PsMap, key: ?*anyopaque) i64;
extern fn ps_map_reset(m: *ps.PsMap) void;
extern fn ps_obj_release(obj: ?*anyopaque) void;
extern fn ps_buf_copy(out: *ps.PsBuf, p: ?*const anyopaque, n: i64) void;
extern fn ps_utf8_len(c: c_int) c_int;
extern fn ps_str_nchars(n: i64, p: ?[*]const u8) i64;
extern fn ps_unicode_in_upper(cp: u32) c_int;
extern fn ps_unicode_in_lower(cp: u32) c_int;
extern fn ps_unicode_in_digit(cp: u32) c_int;
extern fn ps_unicode_in_decimal(cp: u32) c_int;
extern fn ps_unicode_in_numeric(cp: u32) c_int;
extern fn ps_unicode_cat_packed(cp: u32) u16;
extern fn ps_str_cased(cp: u32) c_int;

const PS_NOTIMPLEMENTEDERROR: i32 = 42;

inline fn ps_cell(s: *ps.PsSeq, i: i64) [*]u8 {
    const base: [*]u8 = @ptrCast(s.data.?);
    return base + @as(usize, @intCast(i)) * @as(usize, @intCast(s.elem));
}

fn ps_seq_gap(s: *ps.PsSeq) void {
    if (s.len == s.cap) {
        const cap: i64 = if (s.cap == 0) 4 else s.cap * 2;
        if (@as(u64, @intCast(cap)) > ~@as(u64, 0) / @as(u64, @intCast(s.elem))) {
            ps.ps_raise_code(ps.PS_OVERFLOW);
        }
        const data = ps.realloc(s.data, @as(usize, @intCast(cap)) * @as(usize, @intCast(s.elem)));
        if (data == null) {
            ps.abort();
        }
        s.data = data;
        s.cap = cap;
    }
}

fn ps_push_view(seq: *ps.PsSeq, p: ?*const anyopaque, n: i64) void {
    var piece: ps.PsBuf = undefined;
    ps_buf_copy(&piece, p, n);
    ps_seq_push(seq, &piece);
}

// list core (R2)

pub fn ps_seq_concat(a: *ps.PsSeq, b: *ps.PsSeq) callconv(.c) ?*ps.PsSeq {
    if (a.elem != b.elem) {
        ps.ps_raise_cstr(ps.PS_VALUE, "list concat element size mismatch");
    }
    const out = ps.ps_seq_new_k(a.elem, a.len + b.len, a.cell_kind).?;
    if (a.len > 0) {
        _ = ps.memcpy(out.data, a.data, @as(usize, @intCast(a.len)) * @as(usize, @intCast(a.elem)));
    }
    if (b.len > 0) {
        _ = ps.memcpy(ps_cell(out, a.len), b.data, @as(usize, @intCast(b.len)) * @as(usize, @intCast(b.elem)));
    }
    var i: i64 = 0;
    while (i < out.len) : (i += 1) {
        ps.ps_seq_cell_retain(out, ps_cell(out, i));
    }
    return out;
}

pub fn ps_seq_repeat(s: *ps.PsSeq, n: i64) callconv(.c) ?*ps.PsSeq {
    if (n <= 0) {
        return ps.ps_seq_new_k(s.elem, 0, s.cell_kind);
    }
    const total: i64 = s.len * n;
    const out = ps.ps_seq_new_k(s.elem, total, s.cell_kind).?;
    if (s.len == 0) {
        return out;
    }
    _ = ps.memcpy(out.data, s.data, @as(usize, @intCast(s.len)) * @as(usize, @intCast(s.elem)));
    // Exponential copy: after the first repetition lands, double what is
    // already in place - log2(n) memcpy calls of growing size instead of n
    // calls at the source width.
    var copied: i64 = s.len;
    while (copied < total) {
        const chunk: i64 = if (copied < total - copied) copied else total - copied;
        const dstbase: [*]u8 = @ptrCast(out.data.?);
        _ = ps.memcpy(
            dstbase + @as(usize, @intCast(copied)) * @as(usize, @intCast(s.elem)),
            out.data,
            @as(usize, @intCast(chunk)) * @as(usize, @intCast(s.elem)),
        );
        copied += chunk;
    }
    var i: i64 = 0;
    while (i < out.len) : (i += 1) {
        ps.ps_seq_cell_retain(out, ps_cell(out, i));
    }
    return out;
}

pub fn ps_seq_extend(dst: *ps.PsSeq, src: *ps.PsSeq) callconv(.c) void {
    if (dst.elem != src.elem) {
        ps.ps_raise_cstr(ps.PS_VALUE, "list extend element size mismatch");
    }
    var i: i64 = 0;
    while (i < src.len) : (i += 1) {
        const cell = ps_cell(src, i);
        ps.ps_seq_cell_retain(dst, cell);
        ps_seq_push(dst, cell);
    }
}

pub fn ps_seq_insert(s: *ps.PsSeq, i_in: i64, src: ?*const anyopaque) callconv(.c) void {
    var i = i_in;
    if (i < 0) {
        i += s.len;
        if (i < 0) {
            i = 0;
        }
    }
    if (i > s.len) {
        i = s.len;
    }
    ps_seq_gap(s);
    _ = memmove(ps_cell(s, i + 1), ps_cell(s, i), @as(usize, @intCast(s.len - i)) * @as(usize, @intCast(s.elem)));
    _ = ps.memcpy(ps_cell(s, i), src, @intCast(s.elem));
    s.len += 1;
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_reverse(s: *ps.PsSeq) callconv(.c) void {
    const tmp = ps.malloc(@intCast(s.elem));
    if (tmp == null) {
        ps.abort();
    }
    var i: i64 = 0;
    while (i < @divTrunc(s.len, 2)) : (i += 1) {
        const a = ps_cell(s, i);
        const b = ps_cell(s, s.len - 1 - i);
        const sz: usize = @intCast(s.elem);
        _ = ps.memcpy(tmp, a, sz);
        _ = ps.memcpy(a, b, sz);
        _ = ps.memcpy(b, tmp, sz);
    }
    ps.free(tmp);
    ps_seq_index_invalidate(s);
}

fn ps_cmp_i64(a: ?*const anyopaque, b: ?*const anyopaque) callconv(.c) c_int {
    const x = @as(*const i64, @ptrCast(@alignCast(a))).*;
    const y = @as(*const i64, @ptrCast(@alignCast(b))).*;
    return if (x < y) -1 else if (x > y) 1 else 0;
}

fn ps_cmp_f64(a: ?*const anyopaque, b: ?*const anyopaque) callconv(.c) c_int {
    const x = @as(*const f64, @ptrCast(@alignCast(a))).*;
    const y = @as(*const f64, @ptrCast(@alignCast(b))).*;
    if (x != x or y != y) {
        return 0;
    }
    return if (x < y) -1 else if (x > y) 1 else 0;
}

fn ps_cmp_buf(a: ?*const anyopaque, b: ?*const anyopaque) callconv(.c) c_int {
    const x: *const ps.PsBuf = @ptrCast(@alignCast(a));
    const y: *const ps.PsBuf = @ptrCast(@alignCast(b));
    const n: i64 = if (x.len < y.len) x.len else y.len;
    const c: c_int = if (n > 0) ps.memcmp(x.data, y.data, @intCast(n)) else 0;
    if (c != 0) {
        return c;
    }
    return if (x.len < y.len) -1 else if (x.len > y.len) 1 else 0;
}

pub fn ps_seq_sort_i64(s: *ps.PsSeq, desc: i64) callconv(.c) void {
    qsort(s.data, @intCast(s.len), @intCast(s.elem), ps_cmp_i64);
    if (desc != 0) {
        ps_seq_reverse(s);
    }
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_sort_f64(s: *ps.PsSeq, desc: i64) callconv(.c) void {
    qsort(s.data, @intCast(s.len), @intCast(s.elem), ps_cmp_f64);
    if (desc != 0) {
        ps_seq_reverse(s);
    }
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_sort_buf(s: *ps.PsSeq, desc: i64) callconv(.c) void {
    qsort(s.data, @intCast(s.len), @intCast(s.elem), ps_cmp_buf);
    if (desc != 0) {
        ps_seq_reverse(s);
    }
    ps_seq_index_invalidate(s);
}

// int.bit_count counts the ones of the absolute value; the unsigned
// negation keeps INT64_MIN correct.
pub fn ps_int_bit_count(v: i64) callconv(.c) i64 {
    var x: u64 = if (v < 0) 0 -% @as(u64, @bitCast(v)) else @bitCast(v);
    var count: i64 = 0;
    while (x != 0) {
        count += @intCast(x & 1);
        x >>= 1;
    }
    return count;
}

// int.bit_length is the bit length of the absolute value, zero for zero.
pub fn ps_int_bit_length(v: i64) callconv(.c) i64 {
    var x: u64 = if (v < 0) 0 -% @as(u64, @bitCast(v)) else @bitCast(v);
    var length: i64 = 0;
    while (x != 0) {
        length += 1;
        x >>= 1;
    }
    return length;
}

// bytes.hex is two lowercase digits per byte, no separator.
pub fn ps_buf_hex(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void {
    const digits = "0123456789abcdef";
    const q: [*]u8 = @ptrCast(ps.malloc(@as(usize, @intCast(n * 2)) + 1).?);
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const c: u8 = p.?[@intCast(i)];
        q[@intCast(i * 2)] = digits[c >> 4];
        q[@intCast(i * 2 + 1)] = digits[c & 0xF];
    }
    ps_buf_copy(out, q, n * 2);
    ps.free(q);
}

fn hexSepByte(sn: i64, sp: ?[*]const u8, sep_is_str: i64) u8 {
    if (sn == 1) {
        const c: u8 = sp.?[0];
        if (c < 0x80) {
            return c;
        }
        ps.ps_raise_cstr(ps.PS_VALUE, "sep must be ASCII.");
    }
    if (sn > 1 and sep_is_str != 0) {
        // A str measures its length in code points. A multi-byte UTF-8
        // spelling is still one separator character when the first width
        // covers the whole buffer; CPython rejects it as non-ASCII, while a
        // spelling of several code points is a length error.
        const width: i64 = ps_utf8_len(sp.?[0]);
        if (width == sn) {
            ps.ps_raise_cstr(ps.PS_VALUE, "sep must be ASCII.");
        }
    }
    ps.ps_raise_cstr(ps.PS_VALUE, "sep must be length 1.");
}

// bytes.hex(sep, bytes_per_sep): positive counts anchor the groups at the
// right edge and negative counts anchor them at the left, exactly as
// CPython spells the direction of the count. The separator itself is one
// ASCII byte after validation, so the output stays byte-shaped even when it
// is NUL or DEL.
pub fn ps_buf_hex_sep(
    n: i64,
    p: ?[*]const u8,
    sn: i64,
    sp: ?[*]const u8,
    step: i64,
    sep_is_str: i64,
    out: *ps.PsBuf,
) callconv(.c) void {
    const digits = "0123456789abcdef";
    const sep: u8 = hexSepByte(sn, sp, sep_is_str);
    const grouped = step != 0 and n > 1 and step < n and step > -n;
    var group: i64 = 0;
    var first: i64 = 0;
    if (grouped) {
        group = if (step < 0) -step else step;
        if (step > 0) {
            first = @mod(n, group);
            if (first == 0) {
                first = group;
            }
        }
    }
    const q: [*]u8 = @ptrCast(ps.malloc(@as(usize, @intCast(n * 3)) + 1).?);
    var at: usize = 0;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        if (grouped and i > 0) {
            const boundary = if (step > 0) i >= first and @mod(i - first, group) == 0 else @mod(i, group) == 0;
            if (boundary) {
                q[at] = sep;
                at += 1;
            }
        }
        const c: u8 = p.?[@intCast(i)];
        q[at] = digits[c >> 4];
        q[at + 1] = digits[c & 0xF];
        at += 2;
    }
    ps_buf_copy(out, q, @intCast(at));
    ps.free(q);
}

// float.hex is the exact binary decomposition: the leading digit is the
// implicit bit, thirteen hex digits are the raw mantissa field, and the
// exponent is the unbiased power. inf and nan print bare.
pub fn ps_float_hex(x: f64, out: *ps.PsBuf) callconv(.c) void {
    const digits = "0123456789abcdef";
    var buf: [64]u8 = undefined;
    const bits: u64 = @bitCast(x);
    if (x != x) {
        ps_buf_copy(out, "nan", 3);
        return;
    }
    var at: usize = 0;
    if (bits >> 63 != 0) {
        buf[at] = '-';
        at += 1;
    }
    if (x == std.math.inf(f64) or x == -std.math.inf(f64)) {
        @memcpy(buf[at .. at + 3], "inf");
        ps_buf_copy(out, &buf, @intCast(at + 3));
        return;
    }
    const mantissa: u64 = bits & 0xFFFFFFFFFFFFF;
    const biased: i32 = @intCast((bits >> 52) & 0x7FF);
    if (biased == 0 and mantissa == 0) {
        @memcpy(buf[at .. at + 8], "0x0.0p+0");
        ps_buf_copy(out, &buf, @intCast(at + 8));
        return;
    }
    buf[at] = '0';
    at += 1;
    buf[at] = 'x';
    at += 1;
    buf[at] = if (biased != 0) '1' else '0';
    at += 1;
    buf[at] = '.';
    at += 1;
    var i: i32 = 12;
    while (i >= 0) : (i -= 1) {
        buf[at] = digits[@intCast((mantissa >> @intCast(i * 4)) & 0xF)];
        at += 1;
    }
    buf[at] = 'p';
    at += 1;
    var exponent: i32 = if (biased != 0) biased - 1023 else -1022;
    if (exponent >= 0) {
        buf[at] = '+';
        at += 1;
    } else {
        buf[at] = '-';
        at += 1;
        exponent = -exponent;
    }
    var num: [8]u8 = undefined;
    var nn: usize = 0;
    while (true) {
        num[nn] = digits[@intCast(@mod(exponent, 10))];
        nn += 1;
        exponent = @divTrunc(exponent, 10);
        if (exponent == 0) break;
    }
    while (nn > 0) {
        nn -= 1;
        buf[at] = num[nn];
        at += 1;
    }
    ps_buf_copy(out, &buf, @intCast(at));
}

const std = @import("std");

// float.as_integer_ratio: exact binary decomposition reduced by the
// trailing zeros. int64 bounds the outcome (the ledgered divergence).
pub fn ps_float_ratio(x: f64, out_: ?[*]i64) callconv(.c) void {
    // The pair is the two fields of the synthetic ratio tuple, whose record
    // heads with the rc word (slice (a) of the step-3 layout program):
    // the contiguous int64 fields start one word in.
    const out: ?[*]i64 = @ptrFromInt(@intFromPtr(out_.?) + 8);
    if (x != x) {
        ps.ps_raise_cstr(ps.PS_VALUE, "cannot convert NaN to integer ratio");
    }
    if (x == std.math.inf(f64) or x == -std.math.inf(f64)) {
        ps.ps_raise_cstr(ps.PS_OVERFLOW, "cannot convert Infinity to integer ratio");
    }
    if (x == 0.0) {
        out.?[0] = 0;
        out.?[1] = 1;
        return;
    }
    const bits: u64 = @bitCast(x);
    const biased: i32 = @intCast((bits >> 52) & 0x7FF);
    var m: u64 = bits & 0xFFFFFFFFFFFFF;
    var e: i32 = undefined;
    if (biased != 0) {
        m |= 0x10000000000000;
        e = biased - 1075;
    } else {
        e = -1074;
    }
    const sign: i64 = if (bits >> 63 != 0) -1 else 1;
    if (e >= 0) {
        var mbits: i32 = 0;
        var t: u64 = m;
        while (t != 0) {
            mbits += 1;
            t >>= 1;
        }
        if (mbits + e > 63) {
            ps.ps_raise_cstr(ps.PS_OVERFLOW, "float ratio exceeds the int64 range");
        }
        out.?[0] = sign * @as(i64, @intCast(m << @intCast(e)));
        out.?[1] = 1;
        return;
    }
    var shift: i32 = -e;
    var tz: i32 = 0;
    while (tz < 63 and ((m >> @intCast(tz)) & 1) == 0) {
        tz += 1;
    }
    const reduce: i32 = if (tz < shift) tz else shift;
    m >>= @intCast(reduce);
    shift -= reduce;
    if (shift > 62) {
        ps.ps_raise_cstr(ps.PS_OVERFLOW, "float ratio exceeds the int64 range");
    }
    out.?[0] = sign * @as(i64, @intCast(m));
    out.?[1] = @as(i64, 1) << @intCast(shift);
}

pub fn ps_int_ratio(v: i64, out_: ?[*]i64) callconv(.c) void {
    // Same rc-first shift as ps_float_ratio.
    const out: ?[*]i64 = @ptrFromInt(@intFromPtr(out_.?) + 8);
    out.?[0] = v;
    out.?[1] = 1;
}

pub fn ps_int_to_bytes(value: i64, length: i64, blen: i64, bp: ?[*]const u8, sgn: i64, out: *ps.PsBuf) callconv(.c) void {
    if (length < 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "length argument must be non-negative");
    }
    var big: bool = undefined;
    if (blen == 3 and ps.memcmp(bp, "big", 3) == 0) {
        big = true;
    } else if (blen == 6 and ps.memcmp(bp, "little", 6) == 0) {
        big = false;
    } else {
        ps.ps_raise_cstr(ps.PS_VALUE, "byteorder must be either 'little' or 'big'");
    }
    if (sgn == 0 and value < 0) {
        ps.ps_raise_cstr(ps.PS_OVERFLOW, "can't convert negative int to unsigned");
    }
    if (length < 8) {
        const bits: i32 = @intCast(length * 8);
        if (sgn != 0) {
            if (if (bits == 0) value != 0 else value >= (@as(i64, 1) << @intCast(bits - 1)) or value < -(@as(i64, 1) << @intCast(bits - 1))) {
                ps.ps_raise_cstr(ps.PS_OVERFLOW, "int too big to convert");
            }
        } else {
            if (if (bits == 0) value != 0 else @as(u64, @bitCast(value)) >= (@as(u64, 1) << @intCast(bits))) {
                ps.ps_raise_cstr(ps.PS_OVERFLOW, "int too big to convert");
            }
        }
    }
    const q: [*]u8 = @ptrCast(ps.malloc(@as(usize, @intCast(length)) + 1).?);
    const uv: u64 = @bitCast(value);
    var i: i64 = 0;
    while (i < length) : (i += 1) {
        const byte: u8 = @truncate(uv >> @intCast(8 * i));
        if (big) {
            q[@intCast(length - 1 - i)] = byte;
        } else {
            q[@intCast(i)] = byte;
        }
    }
    q[@intCast(length)] = 0;
    ps_buf_copy(out, q, length);
    ps.free(q);
}

pub fn ps_int_frombytes(blen: i64, b: ?[*]const u8, olen: i64, order: ?[*]const u8, sgn: i64) callconv(.c) i64 {
    var big: bool = undefined;
    if (olen == 3 and ps.memcmp(order, "big", 3) == 0) {
        big = true;
    } else if (olen == 6 and ps.memcmp(order, "little", 6) == 0) {
        big = false;
    } else {
        ps.ps_raise_cstr(ps.PS_VALUE, "byteorder must be either 'little' or 'big'");
    }
    var acc: u64 = 0;
    var i: i64 = 0;
    while (i < blen) : (i += 1) {
        const byte: u64 = if (big) b.?[@intCast(i)] else b.?[@intCast(blen - 1 - i)];
        acc = (acc << 8) | byte;
    }
    if (sgn != 0 and blen > 0 and blen < 8) {
        const sign_bit: u64 = @as(u64, 1) << @intCast(8 * blen - 1);
        if (acc & sign_bit != 0) {
            return @bitCast(acc -% (sign_bit << 1));
        }
    }
    return @bitCast(acc);
}

// zip(strict=True): the post-loop length verification. The message table
// is positional, compressing the consecutive equal-length run into the
// hyphenated range CPython spells.
pub fn ps_zip_strict_verify(lens: *ps.PsSeq, flag: i64) callconv(.c) void {
    if (flag == 0) {
        return;
    }
    const n: i64 = lens.len;
    var minlen: i64 = -1;
    var stop: i64 = -1;
    var equal = true;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const len = @as(*const i64, @ptrCast(@alignCast(ps_cell(lens, i)))).*;
        if (minlen < 0 or len < minlen) {
            minlen = len;
        }
    }
    i = 0;
    while (i < n) : (i += 1) {
        if (@as(*const i64, @ptrCast(@alignCast(ps_cell(lens, i)))).* != minlen) {
            equal = false;
            break;
        }
    }
    if (equal) {
        return;
    }
    i = 0;
    while (i < n) : (i += 1) {
        if (@as(*const i64, @ptrCast(@alignCast(ps_cell(lens, i)))).* == minlen) {
            stop = i;
            break;
        }
    }
    var run_end: i64 = stop;
    while (run_end + 1 < n and @as(*const i64, @ptrCast(@alignCast(ps_cell(lens, run_end + 1)))).* == minlen) {
        run_end += 1;
    }
    var msg: [256]u8 = undefined;
    var j: i64 = 0;
    while (j < n) : (j += 1) {
        const len = @as(*const i64, @ptrCast(@alignCast(ps_cell(lens, j)))).*;
        if (len == minlen) {
            continue;
        }
        if (j < stop) {
            if (stop == 1) {
                _ = ps.snprintf(&msg, 256, "zip() argument %lld is shorter than argument 1", @as(c_longlong, stop + 1));
            } else {
                _ = ps.snprintf(&msg, 256, "zip() argument %lld is shorter than arguments 1-%lld", @as(c_longlong, stop + 1), @as(c_longlong, stop));
            }
        } else {
            if (run_end == stop) {
                _ = ps.snprintf(&msg, 256, "zip() argument %lld is longer than argument %lld", @as(c_longlong, j + 1), @as(c_longlong, stop + 1));
            } else {
                _ = ps.snprintf(&msg, 256, "zip() argument %lld is longer than arguments %lld-%lld", @as(c_longlong, j + 1), @as(c_longlong, stop + 1), @as(c_longlong, run_end + 1));
            }
        }
        ps.ps_raise_cstr(ps.PS_VALUE, @ptrCast(&msg));
    }
}

pub fn ps_int_is_integer(v: i64) callconv(.c) i64 {
    _ = v;
    return 1;
}

// float.is_integer answers false for inf and nan; past 2^53 every double
// is integral by construction, and below it the truncation decides.
pub fn ps_float_is_integer(x: f64) callconv(.c) i64 {
    if (x != x or x == std.math.inf(f64) or x == -std.math.inf(f64)) {
        return 0;
    }
    if (x >= 9007199254740992.0 or x <= -9007199254740992.0) {
        return 1;
    }
    return if (x == @trunc(x)) 1 else 0;
}

pub fn ps_seq_index_i64(s: *ps.PsSeq, needle: i64) callconv(.c) i64 {
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        if (@as(*const i64, @ptrCast(@alignCast(ps_cell(s, i)))).* == needle) {
            return i;
        }
    }
    ps.ps_raise_code(ps.PS_VALUE);
}

pub fn ps_seq_index_f64(s: *ps.PsSeq, needle: f64) callconv(.c) i64 {
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        if (@as(*const f64, @ptrCast(@alignCast(ps_cell(s, i)))).* == needle) {
            return i;
        }
    }
    ps.ps_raise_code(ps.PS_VALUE);
}

pub fn ps_seq_index_buf(s: *ps.PsSeq, n: i64, p: ?[*]u8) callconv(.c) i64 {
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        const cell: *const ps.PsBuf = @ptrCast(@alignCast(ps_cell(s, i)));
        if (cell.len == n and (n == 0 or ps.memcmp(cell.data, p, @intCast(n)) == 0)) {
            return i;
        }
    }
    ps.ps_raise_code(ps.PS_VALUE);
}

pub fn ps_seq_count_i64(s: *ps.PsSeq, needle: i64) callconv(.c) i64 {
    var hits: i64 = 0;
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        if (@as(*const i64, @ptrCast(@alignCast(ps_cell(s, i)))).* == needle) {
            hits += 1;
        }
    }
    return hits;
}

pub fn ps_seq_count_f64(s: *ps.PsSeq, needle: f64) callconv(.c) i64 {
    var hits: i64 = 0;
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        if (@as(*const f64, @ptrCast(@alignCast(ps_cell(s, i)))).* == needle) {
            hits += 1;
        }
    }
    return hits;
}

pub fn ps_seq_count_buf(s: *ps.PsSeq, n: i64, p: ?[*]u8) callconv(.c) i64 {
    var hits: i64 = 0;
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        const cell: *const ps.PsBuf = @ptrCast(@alignCast(ps_cell(s, i)));
        if (cell.len == n and (n == 0 or ps.memcmp(cell.data, p, @intCast(n)) == 0)) {
            hits += 1;
        }
    }
    return hits;
}

fn ps_seq_drop(s: *ps.PsSeq, i: i64) void {
    _ = memmove(ps_cell(s, i), ps_cell(s, i + 1), @as(usize, @intCast(s.len - i - 1)) * @as(usize, @intCast(s.elem)));
    s.len -= 1;
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_remove_i64(s: *ps.PsSeq, needle: i64) callconv(.c) void {
    ps_seq_drop(s, ps_seq_index_i64(s, needle));
}

pub fn ps_seq_remove_f64(s: *ps.PsSeq, needle: f64) callconv(.c) void {
    ps_seq_drop(s, ps_seq_index_f64(s, needle));
}

pub fn ps_seq_remove_buf(s: *ps.PsSeq, n: i64, p: ?[*]u8) callconv(.c) void {
    const i = ps_seq_index_buf(s, n, p);
    const old = @as(*const ps.PsBuf, @ptrCast(@alignCast(ps_cell(s, i)))).data;
    ps_seq_drop(s, i);
    ps.ps_rt_str_release(old);
}

// dict core (R1)

pub fn ps_map_del(m: *ps.PsMap, key: ?*anyopaque) callconv(.c) void {
    if (ps_map_delete(m, key) < 0) {
        ps.ps_raise_code(ps.PS_KEY);
    }
}

pub fn ps_dict_first_key(m: *ps.PsMap, out: ?[*]u8) callconv(.c) void {
    // The record is a class cell now: the rc word heads it (slice (a) of
    // the step-3 layout program), so the tag sits at byte 8 and the key
    // at byte 16.
    const cells = out.?;
    if (m.len == 0) {
        _ = ps.memset(cells, 0, 9 + 8);
        return;
    }
    cells[8] = 1;
    ps.ps_map_key_at(m, 0, cells + 16);
}

// The str/bytes arm of getrefcount: the value crosses the boundary as the
// (len, data) pair and the backing's rc word rides 8 bytes ahead of the
// data pointer - the same address arithmetic the runtime's own release
// path uses, so the invariant covers every releasable backing.
pub fn ps_sys_getrefcount_str(len: i64, data: ?[*]const u8) callconv(.c) i64 {
    _ = len;
    if (data == null) {
        return 0;
    }
    const word: *u64 = @ptrCast(@alignCast(@constCast(data.? - 8)));
    return @as(i64, @intCast(ps.rcCount(word.*))) + 1;
}

// sys.getrefcount for the heap-object kinds (issue #2485): the count
// bits of the object's first word, immortals reading all-ones the way
// CPython 3.12+ answers for its immortals.
pub fn ps_sys_getrefcount(obj: ?*anyopaque) callconv(.c) i64 {
    if (obj == null) {
        return 0;
    }
    const word: *u64 = @ptrCast(@alignCast(obj.?));
    // CPython's count includes the reference the argument passing itself
    // holds: a value one variable refers to reads 2 there. The object
    // pointer crosses this boundary borrowed, so the +1 is the argument
    // reference CPython counts and this runtime does not materialize.
    return @as(i64, @intCast(ps.rcCount(word.*))) + 1;
}

pub fn ps_map_clear(m: *ps.PsMap) callconv(.c) void {
    ps_map_reset(m);
}

pub fn ps_map_update(dst: *ps.PsMap, src: *ps.PsMap) callconv(.c) void {
    if (dst.key_kind != src.key_kind or dst.key_size != src.key_size or dst.val_size != src.val_size) {
        ps.ps_raise_cstr(ps.PS_VALUE, "dict update layout mismatch");
    }
    const key: [*]u8 = @ptrCast(ps.malloc(@intCast(src.key_size)).?);
    const val: [*]u8 = @ptrCast(ps.malloc(@intCast(src.val_size)).?);
    var i: i64 = 0;
    while (i < src.len) : (i += 1) {
        ps.ps_map_key_at(src, i, key);
        ps.ps_map_val_at(src, i, val);
        if (src.key_kind == 4 and src.key_size == @sizeOf(?*anyopaque)) {
            // The destination row needs its own reference when update copies
            // an existing tuple-key record; a fresh emitted store transfers
            // the constructor's reference instead.
            const rec = @as(*const ?*anyopaque, @ptrCast(@alignCast(key))).*;
            if (rec != null) {
                ps.ps_obj_retain(rec);
            }
        } else if (src.key_size == @sizeOf(ps.PsBuf)) {
            ps.ps_rt_str_retain(@as(*const ps.PsBuf, @ptrCast(@alignCast(key))).data);
        }
        if (src.val_size == @sizeOf(ps.PsBuf)) {
            ps.ps_rt_str_retain(@as(*const ps.PsBuf, @ptrCast(@alignCast(val))).data);
        }
        if (src.val_kind == 2 and src.val_size == @sizeOf(?*anyopaque)) {
            // Composite-operation counting: the helper itself retains each
            // incoming shell and routes through the owning-object put.
            const shell = @as(*const ?*anyopaque, @ptrCast(@alignCast(val))).*;
            if (shell != null) {
                ps.ps_obj_retain(shell);
            }
            ps.ps_map_put_owning_obj(dst, key, val);
        } else {
            ps.ps_map_put_owning(dst, key, val);
        }
    }
    ps.free(key);
    ps.free(val);
}

pub fn ps_dict_values(m: *ps.PsMap) callconv(.c) ?*ps.PsSeq {
    const vkind: i32 = if (m.val_size == @sizeOf(ps.PsBuf)) 1 else 0;
    const seq = ps.ps_seq_new_k(m.val_size, m.len, vkind).?;
    var i: i64 = 0;
    while (i < m.len) : (i += 1) {
        const cell = ps_cell(seq, i);
        ps.ps_map_val_at(m, i, cell);
        if (m.val_size == @sizeOf(ps.PsBuf)) {
            ps.ps_rt_str_retain(@as(*const ps.PsBuf, @ptrCast(@alignCast(cell))).data);
        }
    }
    return seq;
}

// seq of {key, val} tuple objects: each cell is a pointer to a heap tuple
// (key at offset 0, val at voff, object size csize).
pub fn ps_dict_items(m: *ps.PsMap, voff: i64, csize: i64, koff: i64, rcword: i64) callconv(.c) ?*ps.PsSeq {
    // The rows are counted objects now (slice (d) of the step-3 layout
    // program): born with the tuple class's rc word, owned by the seq
    // through its object cell kind, so the seq teardown ends them exactly
    // like class instances. The packing retains what the row references:
    // str backing as before, object members new - the map's own reference
    // is independent of the row's.
    const seq = ps.ps_seq_new_k(@sizeOf(?*anyopaque), m.len, 2).?;
    var i: i64 = 0;
    while (i < m.len) : (i += 1) {
        const tup: [*]u8 = @ptrCast(ps.malloc(@intCast(csize)).?);
        @as(*u64, @ptrCast(@alignCast(tup))).* = @intCast(rcword);
        ps.ps_map_key_at(m, i, tup + @as(usize, @intCast(koff)));
        ps.ps_map_val_at(m, i, tup + @as(usize, @intCast(voff)));
        if (m.key_size == @sizeOf(ps.PsBuf)) {
            ps.ps_rt_str_retain(@as(*const ps.PsBuf, @ptrCast(@alignCast(tup + @as(usize, @intCast(koff))))).data);
        }
        if (m.val_size == @sizeOf(ps.PsBuf)) {
            ps.ps_rt_str_retain(@as(*const ps.PsBuf, @ptrCast(@alignCast(tup + @as(usize, @intCast(voff))))).data);
        }
        if (m.key_kind == 2 and m.key_size == @sizeOf(?*anyopaque)) {
            ps.ps_obj_retain(@as(*const ?*anyopaque, @ptrCast(@alignCast(tup + @as(usize, @intCast(koff))))).*);
        }
        if (m.val_kind == 2 and m.val_size == @sizeOf(?*anyopaque)) {
            ps.ps_obj_retain(@as(*const ?*anyopaque, @ptrCast(@alignCast(tup + @as(usize, @intCast(voff))))).*);
        }
        @as(*?*anyopaque, @ptrCast(@alignCast(ps_cell(seq, i)))).* = tup;
    }
    return seq;
}

// str tier-2 (R3): the shared predicates walk code points (S3).

inline fn ps_isspace_ascii(c: u8) bool {
    return c == ' ' or c == '\t' or c == '\n' or c == '\r' or c == 0x0b or c == 0x0c;
}

inline fn ps_ws(c: u8) bool {
    return c == ' ' or c == '\t' or c == '\n' or c == '\r' or c == 0x0b or c == 0x0c or c == 0x1c or
        c == 0x1d or c == 0x1e or c == 0x1f or c == 0x85 or c == 0xa0;
}

inline fn ps_isdig(c: u8) bool {
    return c >= '0' and c <= '9';
}
inline fn ps_islo(c: u8) bool {
    return (c >= 'a' and c <= 'z') or (c >= 0xe0 and c <= 0xfe and c != 0xf7);
}
inline fn ps_isup(c: u8) bool {
    return (c >= 'A' and c <= 'Z') or (c >= 0xc0 and c <= 0xde and c != 0xd7);
}
inline fn ps_isalpha2(c: u8) bool {
    return ps_islo(c) or ps_isup(c);
}
inline fn ps_isalnum2(c: u8) bool {
    return ps_isalpha2(c) or ps_isdig(c);
}

// Decode one code point at the cursor, returning the width in width_out.
inline fn ps_pred_decode(p: ?[*]const u8, i: i64, n: i64, width_out: *c_int) u32 {
    const c: u8 = p.?[@intCast(i)];
    const w: c_int = ps_utf8_len(c);
    var cp: u32 = c;
    if (w > 1 and i + w <= n) {
        cp = c & (@as(u32, 0xFF) >> @intCast(w + 1));
        var k: c_int = 1;
        while (k < w) : (k += 1) {
            cp = (cp << 6) | @as(u32, p.?[@intCast(i + k)] & 0x3F);
        }
    }
    width_out.* = w;
    return cp;
}

fn ps_pred_walk(n: i64, p: ?[*]const u8, step: *const fn (u32) callconv(.c) i64) i64 {
    var i: i64 = 0;
    while (i < n) {
        const c: u8 = p.?[@intCast(i)];
        const w: c_int = ps_utf8_len(c);
        var cp: u32 = c;
        if (w > 1 and i + w <= n) {
            cp = c & (@as(u32, 0xFF) >> @intCast(w + 1));
            var k: c_int = 1;
            while (k < w) : (k += 1) {
                cp = (cp << 6) | @as(u32, p.?[@intCast(i + k)] & 0x3F);
            }
        }
        const verdict = step(cp);
        if (verdict < 0) {
            return -1;
        }
        if (verdict == 0) {
            return 0;
        }
        i += w;
    }
    return 1;
}

fn ps_cp_upper(cp: u32) c_int {
    if (cp < 0x80) {
        return @intFromBool(ps_isup(@intCast(cp)));
    }
    return ps_unicode_in_upper(cp);
}

fn ps_cp_lower(cp: u32) c_int {
    if (cp < 0x80) {
        return @intFromBool(ps_islo(@intCast(cp)));
    }
    return ps_unicode_in_lower(cp);
}

// Titlecase is the Lt category exactly.
fn ps_cp_title(cp: u32) c_int {
    const cat = ps_unicode_cat_packed(cp);
    return @intFromBool(@as(u8, @truncate(cat >> 8)) == 'L' and @as(u8, @truncate(cat)) == 't');
}

fn ps_pred_digit_step(cp: u32) callconv(.c) i64 {
    if (cp < 0x80) {
        return @intFromBool(ps_isdig(@intCast(cp)));
    }
    return ps_unicode_in_digit(cp);
}

fn ps_pred_decimal_step(cp: u32) callconv(.c) i64 {
    if (cp < 0x80) {
        return @intFromBool(ps_isdig(@intCast(cp)));
    }
    return ps_unicode_in_decimal(cp);
}

fn ps_pred_numeric_step(cp: u32) callconv(.c) i64 {
    if (cp < 0x80) {
        return @intFromBool(ps_isdig(@intCast(cp)));
    }
    return ps_unicode_in_numeric(cp);
}

fn ps_pred_alpha_step(cp: u32) callconv(.c) i64 {
    if (cp < 0x80) {
        return @intFromBool(ps_isalpha2(@intCast(cp)));
    }
    return if ((ps_unicode_cat_packed(cp) >> 8) == 'L') 1 else 0;
}

fn ps_pred_alnum_step(cp: u32) callconv(.c) i64 {
    if (cp < 0x80) {
        return @intFromBool(ps_isalnum2(@intCast(cp)));
    }
    const group: u8 = @truncate(ps_unicode_cat_packed(cp) >> 8);
    return if (group == 'L' or group == 'N') 1 else 0;
}

fn ps_pred_space_step(cp: u32) callconv(.c) i64 {
    if (cp < 0x80) {
        return @intFromBool(cp == ' ' or cp == '\t' or cp == '\n' or cp == '\r' or cp == 0x0b or cp == 0x0c);
    }
    if (cp == 0x85) {
        return 1;
    }
    return if ((ps_unicode_cat_packed(cp) >> 8) == 'Z') 1 else 0;
}

// The shared body of the six predicates: empty is False, every code point
// must satisfy the family, and at least one must be cased where the
// predicate demands it.
fn ps_pred_run(n: i64, p: ?[*]const u8, step: *const fn (u32) callconv(.c) i64, need_cased: bool) i64 {
    if (n == 0) {
        return 0;
    }
    const result = ps_pred_walk(n, p, step);
    if (result <= 0) {
        return if (result < 0) @intFromBool(need_cased) else 0;
    }
    if (need_cased) {
        var i: i64 = 0;
        while (i < n) {
            var w: c_int = 0;
            const cp = ps_pred_decode(p, i, n, &w);
            if (cp < 0x80) {
                if (ps_islo(@intCast(cp)) or ps_isup(@intCast(cp))) {
                    return 1;
                }
            } else if (ps_str_cased(cp) != 0) {
                return 1;
            }
            i += w;
        }
        return 0;
    }
    return 1;
}

pub fn ps_str_isdigit(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_pred_run(n, p, ps_pred_digit_step, false);
}

pub fn ps_str_isdecimal(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_pred_run(n, p, ps_pred_decimal_step, false);
}

pub fn ps_str_isnumeric(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_pred_run(n, p, ps_pred_numeric_step, false);
}

// Printable is the complement of the other and separator categories, with
// U+0020 the one exception. The empty string is printable.
fn ps_pred_printable_step(cp: u32) callconv(.c) i64 {
    if (cp < 0x80) {
        return if (cp >= 0x20 and cp < 0x7F) 1 else 0;
    }
    const cat = ps_unicode_cat_packed(cp);
    if (cat == 0) {
        return 0;
    }
    const group: u8 = @truncate(cat >> 8);
    return if (group == 'C' or group == 'Z') 0 else 1;
}

pub fn ps_str_isprintable(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    if (n == 0) {
        return 1;
    }
    const result = ps_pred_walk(n, p, ps_pred_printable_step);
    return if (result > 0) 1 else 0;
}

// Titlecase is a positional question: an uppercase or titlecase letter
// must start a word, a lowercase letter must continue one, and at least
// one cased code point must appear at all.
pub fn ps_str_istitle(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    var previous_is_cased = false;
    var cased = false;
    var i: i64 = 0;
    while (i < n) {
        var w: c_int = 0;
        const cp = ps_pred_decode(p, i, n, &w);
        const up = ps_cp_upper(cp);
        const lo = ps_cp_lower(cp);
        const tl = ps_cp_title(cp);
        if (up != 0 or tl != 0) {
            if (previous_is_cased) {
                return 0;
            }
            previous_is_cased = true;
            cased = true;
        } else if (lo != 0) {
            if (!previous_is_cased) {
                return 0;
            }
            previous_is_cased = true;
            cased = true;
        } else {
            previous_is_cased = false;
        }
        i += w;
    }
    return @intFromBool(cased);
}

pub fn ps_str_isalpha(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_pred_run(n, p, ps_pred_alpha_step, false);
}

pub fn ps_str_isalnum(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_pred_run(n, p, ps_pred_alnum_step, false);
}

pub fn ps_str_isspace(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_pred_run(n, p, ps_pred_space_step, false);
}

pub fn ps_str_isupper(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    var cased = false;
    var i: i64 = 0;
    while (i < n) {
        var w: c_int = 0;
        const cp = ps_pred_decode(p, i, n, &w);
        if (ps_cp_lower(cp) != 0 or ps_cp_title(cp) != 0) {
            return 0;
        }
        if (ps_cp_upper(cp) != 0) {
            cased = true;
        }
        i += w;
    }
    return @intFromBool(cased);
}

pub fn ps_str_islower(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    var cased = false;
    var i: i64 = 0;
    while (i < n) {
        var w: c_int = 0;
        const cp = ps_pred_decode(p, i, n, &w);
        if (ps_cp_upper(cp) != 0 or ps_cp_title(cp) != 0) {
            return 0;
        }
        if (ps_cp_lower(cp) != 0) {
            cased = true;
        }
        i += w;
    }
    return @intFromBool(cased);
}

pub fn ps_str_isascii(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        if (p.?[@intCast(i)] >= 0x80) {
            return 0;
        }
    }
    return 1;
}

// Substring scanning goes through KMP (issue #2341): the scan pointer never
// revisits a byte, so the worst case is linear in the scan length where the
// naive memcmp loop it replaced went quadratic on large repetitive inputs -
// CPython's own adaptive two-way scan exists for the same shape. The needle's
// bytes match inside valid UTF-8 only at code-point boundaries, so the byte
// scan answers the character-indexed surfaces exactly.
fn ps_kmp_build(sn: usize, sp: [*]const u8, table: [*]i64) void {
    table[0] = 0;
    var i: usize = 1;
    while (i < sn) : (i += 1) {
        var l: i64 = table[i - 1];
        while (l > 0 and sp[i] != sp[@intCast(l)]) {
            l = table[@intCast(l - 1)];
        }
        if (sp[i] == sp[@intCast(l)]) {
            l += 1;
        }
        table[i] = l;
    }
}

fn ps_kmp_pass(p: [*]const u8, start: usize, end: usize, sn: usize, sp: [*]const u8, table: [*]const i64, counting: bool, last: bool) i64 {
    var q: usize = 0;
    var i: usize = start;
    var hits: i64 = 0;
    var rightmost: i64 = -1;
    while (i < end) : (i += 1) {
        const c = p[i];
        while (q > 0 and sp[q] != c) {
            q = @intCast(table[q - 1]);
        }
        if (sp[q] == c) {
            q += 1;
        }
        if (q == sn) {
            if (!counting and !last) {
                return @intCast(i + 1 - sn);
            }
            if (counting) {
                // CPython counts non-overlapping occurrences left to right:
                // resetting the match state makes the next hit start no
                // earlier than the byte after this match's end.
                hits += 1;
                q = 0;
            } else {
                // rfind answers the rightmost occurrence, overlapping ones
                // included ("aaa".rfind("aa") is 1): continuing the scan
                // from the longest proper suffix finds them, and a scan in
                // end position order answers the last start position.
                rightmost = @intCast(i + 1 - sn);
                q = @intCast(table[q - 1]);
            }
        }
    }
    if (last) {
        return rightmost;
    }
    return if (counting) hits else -1;
}

inline fn ps_rev_needle(sp: [*]const u8, sn: usize, i: usize) u8 {
    return sp[sn - 1 - i];
}

fn ps_kmp_build_reverse(sn: usize, sp: [*]const u8, table: [*]i64) void {
    table[0] = 0;
    var i: usize = 1;
    while (i < sn) : (i += 1) {
        var l: i64 = table[i - 1];
        while (l > 0 and ps_rev_needle(sp, sn, i) != ps_rev_needle(sp, sn, @intCast(l))) {
            l = table[@intCast(l - 1)];
        }
        if (ps_rev_needle(sp, sn, i) == ps_rev_needle(sp, sn, @intCast(l))) {
            l += 1;
        }
        table[i] = l;
    }
}

fn ps_byte_pass_reverse(p: [*]const u8, start: usize, end: usize, needle: u8) i64 {
    var next: usize = end;
    while (next > start) {
        next -= 1;
        if (p[next] == needle) {
            return @intCast(next);
        }
    }
    return -1;
}

fn ps_kmp_pass_reverse(p: [*]const u8, start: usize, end: usize, sn: usize, sp: [*]const u8, table: [*]const i64) i64 {
    // The rightmost original occurrence is the leftmost occurrence of the
    // reversed needle in the reversed range. Walking that reversed stream
    // lets a hit near the end answer without reading the whole range; the
    // overlap discipline is unchanged ("aaa".rfind("aa") is 1).
    var q: usize = 0;
    var j: usize = 0;
    const len: usize = end - start;
    while (j < len) : (j += 1) {
        const c = p[end - 1 - j];
        while (q > 0 and ps_rev_needle(sp, sn, q) != c) {
            q = @intCast(table[q - 1]);
        }
        if (ps_rev_needle(sp, sn, q) == c) {
            q += 1;
        }
        if (q == sn) {
            return @intCast(end - j - 1);
        }
    }
    return -1;
}

fn ps_naive_pass_reverse(p: [*]const u8, start: usize, end: usize, sn: usize, sp: [*]const u8) i64 {
    // The allocation-failure fallback: the same answers, the old worst-case
    // complexity, but still the right-to-left scan order.
    var next: usize = end - sn + 1;
    while (next > start) {
        next -= 1;
        if (ps.memcmp(p + next, sp, sn) == 0) {
            return @intCast(next);
        }
    }
    return -1;
}

fn ps_naive_pass(p: [*]const u8, start: usize, end: usize, sn: usize, sp: [*]const u8, counting: bool, last: bool) i64 {
    // The allocation-failure fallback: the same answers, the old complexity.
    var i: usize = start;
    var hits: i64 = 0;
    var rightmost: i64 = -1;
    while (i + sn <= end) : (i += 1) {
        if (ps.memcmp(p + i, sp, sn) == 0) {
            if (!counting and !last) {
                return @intCast(i);
            }
            if (counting) {
                hits += 1;
                i += sn - 1;
            } else {
                rightmost = @intCast(i);
            }
        }
    }
    if (last) {
        return rightmost;
    }
    return if (counting) hits else -1;
}

fn ps_sub_pass(p: [*]const u8, start: usize, end: usize, sn: usize, sp: [*]const u8, counting: bool, last: bool) i64 {
    if (sn == 0 or end <= start or end - start < sn) {
        return if (counting) 0 else -1;
    }
    if (last and !counting and sn == 1) {
        return ps_byte_pass_reverse(p, start, end, sp[0]);
    }
    const mem = ps.malloc(sn * @sizeOf(i64));
    if (mem == null) {
        if (last and !counting) {
            return ps_naive_pass_reverse(p, start, end, sn, sp);
        }
        return ps_naive_pass(p, start, end, sn, sp, counting, last);
    }
    const table: [*]i64 = @ptrCast(@alignCast(mem.?));
    if (last and !counting) {
        ps_kmp_build_reverse(sn, sp, table);
        const out = ps_kmp_pass_reverse(p, start, end, sn, sp, table);
        ps.free(mem);
        return out;
    }
    ps_kmp_build(sn, sp, table);
    const out = ps_kmp_pass(p, start, end, sn, sp, table, counting, last);
    ps.free(mem);
    return out;
}

// One linear pass collecting every non-overlapping occurrence's start
// position in scan order, at most cap entries: split/rsplit/replace scan
// their separators repeatedly, and the per-position memcmp loops they
// replaced went quadratic on large repetitive inputs the same way the
// find family did (issue #2341). The positions buffer is the caller's,
// sized floor(n / sn) + 1 at most for a non-overlapping scan.
pub fn ps_scan_positions(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, positions: [*]i64, cap: i64, overlap: bool) callconv(.c) i64 {
    if (sn <= 0 or n < sn or cap <= 0) {
        return 0;
    }
    const usn: usize = @intCast(sn);
    const un: usize = @intCast(n);
    var count: i64 = 0;
    const mem = ps.malloc(usn * @sizeOf(i64));
    if (mem == null) {
        // Allocation failure keeps the answers at the old complexity.
        var i: usize = 0;
        while (i + usn <= un and count < cap) {
            if (ps.memcmp(p.? + i, sp, usn) == 0) {
                positions[@intCast(count)] = @intCast(i);
                count += 1;
                i += if (overlap) 1 else usn;
            } else {
                i += 1;
            }
        }
        return count;
    }
    const table: [*]i64 = @ptrCast(@alignCast(mem.?));
    ps_kmp_build(usn, sp.?, table);
    var q: usize = 0;
    var i: usize = 0;
    while (i < un and count < cap) : (i += 1) {
        const c = p.?[i];
        while (q > 0 and sp.?[q] != c) {
            q = @intCast(table[q - 1]);
        }
        if (sp.?[q] == c) {
            q += 1;
        }
        if (q == usn) {
            positions[@intCast(count)] = @intCast(i + 1 - usn);
            count += 1;
            // split/replace scan non-overlapping (reset); rsplit needs
            // every occurrence first because its non-overlapping scan
            // walks from the right, a different match set than the
            // forward scan's on overlapping needles.
            q = if (overlap) @intCast(table[q - 1]) else 0;
        }
    }
    ps.free(mem);
    return count;
}

pub fn ps_str_count(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    if (sn == 0) {
        return ps_str_nchars(n, p) + 1;
    }
    return ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, true, false);
}

pub fn ps_str_index(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    if (sn == 0) {
        return 0;
    }
    const at = ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, false, false);
    if (at >= 0) {
        return ps_str_nchars(at, p);
    }
    ps.ps_raise_cstr(ps.PS_VALUE, "substring not found");
}

pub fn ps_str_rfind(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    if (sn == 0) {
        return ps_str_nchars(n, p);
    }
    const at = ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, false, true);
    if (at >= 0) {
        return ps_str_nchars(at, p);
    }
    return -1;
}

inline fn ps_slice_start(v_in: i64, len: i64) i64 {
    var v = v_in;
    if (v < 0) {
        v += len;
        if (v < 0) {
            v = 0;
        }
    }
    return v;
}
inline fn ps_slice_end(v_in: i64, len: i64) i64 {
    var v = v_in;
    if (v < 0) {
        v += len;
        if (v < 0) {
            v = 0;
        }
    }
    if (v > len) {
        v = len;
    }
    return v;
}
fn ps_cp_byte_offset(n: i64, p: ?[*]const u8, i: i64) i64 {
    if (i == 0) {
        return 0;
    }
    var at: i64 = 0;
    var cps: i64 = 0;
    while (at < n and cps < i) {
        const c: u8 = p.?[@intCast(at)];
        at += if (c < 0x80) 1 else if (c < 0xE0) 2 else if (c < 0xF0) 3 else 4;
        cps += 1;
    }
    return at;
}
pub fn ps_str_find_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64) callconv(.c) i64 {
    const chars = ps_str_nchars(n, p);
    const start = ps_slice_start(start_in, chars);
    const end = ps_slice_end(end_in, chars);
    if (start > end) {
        return -1;
    }
    if (sn == 0) {
        return start;
    }
    const b0 = ps_cp_byte_offset(n, p, start);
    const b1 = ps_cp_byte_offset(n, p, end);
    const at = ps_sub_pass(p.?, @intCast(b0), @intCast(b1), @intCast(sn), sp.?, false, false);
    if (at >= 0) {
        return ps_str_nchars(at, p);
    }
    return -1;
}
pub fn ps_str_rfind_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64) callconv(.c) i64 {
    const chars = ps_str_nchars(n, p);
    const start = ps_slice_start(start_in, chars);
    const end = ps_slice_end(end_in, chars);
    if (start > end) {
        return -1;
    }
    const b0 = ps_cp_byte_offset(n, p, start);
    const b1 = ps_cp_byte_offset(n, p, end);
    if (sn == 0) {
        return end;
    }
    if (b1 - b0 < sn) {
        return -1;
    }
    const at = ps_sub_pass(p.?, @intCast(b0), @intCast(b1), @intCast(sn), sp.?, false, true);
    if (at >= 0) {
        return ps_str_nchars(at, p);
    }
    return -1;
}
pub fn ps_str_count_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64) callconv(.c) i64 {
    const chars = ps_str_nchars(n, p);
    const start = ps_slice_start(start_in, chars);
    const end = ps_slice_end(end_in, chars);
    if (start > end) {
        return 0;
    }
    if (sn == 0) {
        return end - start + 1;
    }
    const b0 = ps_cp_byte_offset(n, p, start);
    const b1 = ps_cp_byte_offset(n, p, end);
    return ps_sub_pass(p.?, @intCast(b0), @intCast(b1), @intCast(sn), sp.?, true, false);
}
fn ps_affix_in_bytes(p: ?[*]const u8, b0: i64, b1: i64, sn: i64, sp: ?[*]const u8, prefix: bool) i32 {
    if (sn == 0) {
        return 1;
    }
    if (b1 - b0 < sn) {
        return 0;
    }
    const at: i64 = if (prefix) b0 else b1 - sn;
    return if (ps.memcmp(p.? + @as(usize, @intCast(at)), sp, @intCast(sn)) == 0) 1 else 0;
}

fn ps_str_affix_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64, prefix: bool) i32 {
    const chars = ps_str_nchars(n, p);
    const start = ps_slice_start(start_in, chars);
    const end = ps_slice_end(end_in, chars);
    if (start > end) {
        return 0;
    }
    const b0 = ps_cp_byte_offset(n, p, start);
    const b1 = ps_cp_byte_offset(n, p, end);
    return ps_affix_in_bytes(p, b0, b1, sn, sp, prefix);
}

pub fn ps_str_startswith_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i32 {
    return ps_str_affix_range(n, p, sn, sp, start, end, true);
}

pub fn ps_str_endswith_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i32 {
    return ps_str_affix_range(n, p, sn, sp, start, end, false);
}

fn ps_buf_affix_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64, prefix: bool) i32 {
    const start = ps_slice_start(start_in, n);
    const end = ps_slice_end(end_in, n);
    if (start > end) {
        return 0;
    }
    return ps_affix_in_bytes(p, start, end, sn, sp, prefix);
}

pub fn ps_buf_startswith_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i32 {
    return ps_buf_affix_range(n, p, sn, sp, start, end, true);
}

pub fn ps_buf_endswith_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i32 {
    return ps_buf_affix_range(n, p, sn, sp, start, end, false);
}

pub fn ps_str_index_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const at = ps_str_find_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "substring not found");
    }
    return at;
}
pub fn ps_str_rindex_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const at = ps_str_rfind_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "substring not found");
    }
    return at;
}
pub fn ps_buf_index_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const at = ps_buf_find_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "subsection not found");
    }
    return at;
}
pub fn ps_buf_rindex_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start: i64, end: i64) callconv(.c) i64 {
    const at = ps_buf_rfind_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "subsection not found");
    }
    return at;
}
pub fn ps_buf_find_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64) callconv(.c) i64 {
    const start = ps_slice_start(start_in, n);
    const end = ps_slice_end(end_in, n);
    if (start > end) {
        return -1;
    }
    if (sn == 0) {
        return start;
    }
    if (end - start < sn) {
        // A window smaller than the needle never matches - the same guard
        // rfind carries, and the only path a null data pointer (an empty
        // bytearray's) can reach this unwrap through.
        return -1;
    }
    return ps_sub_pass(p.?, @intCast(start), @intCast(end), @intCast(sn), sp.?, false, false);
}
pub fn ps_buf_rfind_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64) callconv(.c) i64 {
    const start = ps_slice_start(start_in, n);
    const end = ps_slice_end(end_in, n);
    if (start > end) {
        return -1;
    }
    if (sn == 0) {
        return end;
    }
    if (end - start < sn) {
        return -1;
    }
    return ps_sub_pass(p.?, @intCast(start), @intCast(end), @intCast(sn), sp.?, false, true);
}
pub fn ps_buf_count_range(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64, end_in: i64) callconv(.c) i64 {
    const start = ps_slice_start(start_in, n);
    const end = ps_slice_end(end_in, n);
    if (start > end) {
        return 0;
    }
    if (sn == 0) {
        return end - start + 1;
    }
    if (end - start < sn) {
        return 0;
    }
    return ps_sub_pass(p.?, @intCast(start), @intCast(end), @intCast(sn), sp.?, true, false);
}

// str.replace/bytes.replace with the count argument: at most maxcount
// replacements, the empty needle's insertions included.
pub fn ps_str_replace_count(n: i64, p: ?[*]const u8, on: i64, op: ?[*]const u8, nn: i64, np: ?[*]const u8, maxcount: i64, out: *ps.PsBuf) callconv(.c) void {
    if (maxcount == 0) {
        ps_buf_copy(out, p, n);
        return;
    }
    if (on == 0) {
        const slots: i64 = n + 1;
        const reps: i64 = if (maxcount < 0 or maxcount > slots) slots else maxcount;
        const total: i64 = reps * nn + n;
        const q = ps.ps_str_backing(total) orelse {
            ps.abort();
        };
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
        q[w] = 0;
        out.len = total;
        out.data = q;
        return;
    }
    const bound: i64 = @divTrunc(n, on) + 1;
    const cap: i64 = if (maxcount < 0 or maxcount > bound) bound else maxcount;
    const positions: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap + 1)) * @sizeOf(i64)).?));
    const count = ps_scan_positions(n, p, on, op, positions, cap, false);
    const total: i64 = n + count * (nn - on);
    if (total < 0) {
        ps.ps_raise_code(ps.PS_OVERFLOW);
    }
    const q = ps.ps_str_backing(total) orelse {
        ps.abort();
    };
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
    ps.free(positions);
    q[w] = 0;
    out.len = total;
    out.data = q;
}

// strip/lstrip/rstrip with a chars argument: the argument is a SET of
// code points, not a substring.
fn ps_chars_has_cp(cn: i64, cp: ?[*]const u8, want: u32) bool {
    var i: i64 = 0;
    while (i < cn) {
        const c: u8 = cp.?[@intCast(i)];
        if (c < 0x80) {
            if (@as(u32, c) == want) {
                return true;
            }
            i += 1;
            continue;
        }
        const w: i64 = if (c < 0xE0) 2 else if (c < 0xF0) 3 else 4;
        var u: u32 = @as(u32, c) & (@as(u32, 0xFF) >> @intCast(w + 1));
        var k: i64 = 1;
        while (k < w) : (k += 1) {
            u = (u << 6) | @as(u32, cp.?[@intCast(i + k)] & 0x3F);
        }
        if (u == want) {
            return true;
        }
        i += w;
    }
    return false;
}

pub fn ps_str_strip_chars(n: i64, p: ?[*]const u8, cn: i64, cp: ?[*]const u8, which: i64, out: *ps.PsBuf) callconv(.c) void {
    var i: i64 = 0;
    var j: i64 = n;
    if (which != 2) {
        while (i < j) {
            const c: u8 = p.?[@intCast(i)];
            const w: i64 = if (c < 0x80) 1 else if (c < 0xE0) 2 else if (c < 0xF0) 3 else 4;
            var u: u32 = c;
            if (w > 1) {
                u = @as(u32, c) & (@as(u32, 0xFF) >> @intCast(w + 1));
                var k: i64 = 1;
                while (k < w) : (k += 1) {
                    u = (u << 6) | @as(u32, p.?[@intCast(i + k)] & 0x3F);
                }
            }
            if (!ps_chars_has_cp(cn, cp, u)) {
                break;
            }
            i += w;
        }
    }
    if (which != 1) {
        while (j > i) {
            var lead: i64 = j - 1;
            while (lead > i and (p.?[@intCast(lead)] & 0xC0) == 0x80) {
                lead -= 1;
            }
            const c: u8 = p.?[@intCast(lead)];
            const w: i64 = if (c < 0x80) 1 else if (c < 0xE0) 2 else if (c < 0xF0) 3 else 4;
            var u: u32 = c;
            if (w > 1) {
                u = @as(u32, c) & (@as(u32, 0xFF) >> @intCast(w + 1));
                var k: i64 = 1;
                while (k < w) : (k += 1) {
                    u = (u << 6) | @as(u32, p.?[@intCast(lead + k)] & 0x3F);
                }
            }
            if (!ps_chars_has_cp(cn, cp, u)) {
                break;
            }
            j = lead;
        }
    }
    ps_buf_copy(out, p.? + @as(usize, @intCast(i)), j - i);
}

pub fn ps_buf_strip_chars(n: i64, p: ?[*]const u8, cn: i64, cp: ?[*]const u8, which: i64, out: *ps.PsBuf) callconv(.c) void {
    var i: i64 = 0;
    var j: i64 = n;
    if (which != 2) {
        while (i < j and memchr(cp, p.?[@intCast(i)], @intCast(cn)) != null) {
            i += 1;
        }
    }
    if (which != 1) {
        while (j > i and memchr(cp, p.?[@intCast(j - 1)], @intCast(cn)) != null) {
            j -= 1;
        }
    }
    ps_buf_copy(out, p.? + @as(usize, @intCast(i)), j - i);
}

// bytes forms of the search helpers (#1424): one index is one byte.
pub fn ps_buf_find_from(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, start_in: i64) callconv(.c) i64 {
    var start = start_in;
    if (start < 0) {
        start += n;
        if (start < 0) {
            start = 0;
        }
    }
    if (start > n) {
        return -1;
    }
    if (sn == 0) {
        return start;
    }
    if (sn > n - start) {
        return -1;
    }
    return ps_sub_pass(p.?, @intCast(start), @intCast(n), @intCast(sn), sp.?, false, false);
}

pub fn ps_buf_index(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    const at = ps_buf_find_from(n, p, sn, sp, 0);
    if (at < 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "subsection not found");
    }
    return at;
}

pub fn ps_buf_rfind(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    if (sn == 0) {
        return n;
    }
    return ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, false, true);
}

pub fn ps_buf_rindex(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    const at = ps_buf_rfind(n, p, sn, sp);
    if (at < 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "subsection not found");
    }
    return at;
}

pub fn ps_str_rindex(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    if (sn == 0) {
        return ps_str_nchars(n, p);
    }
    const at = ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, false, true);
    if (at >= 0) {
        return ps_str_nchars(at, p);
    }
    ps.ps_raise_cstr(ps.PS_VALUE, "substring not found");
}

pub fn ps_buf_count(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8) callconv(.c) i64 {
    if (sn == 0) {
        return n + 1;
    }
    return ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, true, false);
}

// The bytes predicates are ASCII-only per CPython: a high byte is simply
// not alpha/alnum/space/cased, and empty is False.
fn ps_buf_pred(n: i64, p: ?[*]const u8, kind: c_int) i64 {
    if (n == 0) {
        return 0;
    }
    var cased = false;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const c: u8 = p.?[@intCast(i)];
        var ok: c_int = 0;
        switch (kind) {
            0 => ok = @intFromBool((c >= 'a' and c <= 'z') or (c >= 'A' and c <= 'Z')),
            1 => ok = @intFromBool((c >= 'a' and c <= 'z') or (c >= 'A' and c <= 'Z') or (c >= '0' and c <= '9')),
            2 => ok = @intFromBool(c == ' ' or c == '\t' or c == '\n' or c == '\r' or c == 0x0b or c == 0x0c),
            5 => ok = @intFromBool(c >= '0' and c <= '9'),
            3 => ok = if (c >= 'a' and c <= 'z') 0 else if (c >= 'A' and c <= 'Z') 1 else 2,
            else => ok = if (c >= 'A' and c <= 'Z') 0 else if (c >= 'a' and c <= 'z') 1 else 2,
        }
        if (kind < 3 or kind == 5) {
            if (ok == 0) {
                return 0;
            }
        } else if (ok == 0) {
            return 0;
        } else if (ok == 1) {
            cased = true;
        }
    }
    if (kind >= 3 and kind != 5 and !cased) {
        return 0;
    }
    return 1;
}

pub fn ps_buf_isdigit(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_buf_pred(n, p, 5);
}

pub fn ps_buf_isalpha(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_buf_pred(n, p, 0);
}

pub fn ps_buf_isalnum(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_buf_pred(n, p, 1);
}

pub fn ps_buf_isspace(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_buf_pred(n, p, 2);
}

pub fn ps_buf_isupper(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_buf_pred(n, p, 3);
}

pub fn ps_buf_islower(n: i64, p: ?[*]const u8) callconv(.c) i64 {
    return ps_buf_pred(n, p, 4);
}

pub fn ps_buf_upper(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void {
    const q = ps.ps_str_backing(n) orelse {
        ps.abort();
    };
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const c: u8 = p.?[@intCast(i)];
        q[@intCast(i)] = if (c >= 'a' and c <= 'z') c - 32 else c;
    }
    q[@intCast(n)] = 0;
    out.len = n;
    out.data = q;
}

pub fn ps_buf_lower(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void {
    const q = ps.ps_str_backing(n) orelse {
        ps.abort();
    };
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const c: u8 = p.?[@intCast(i)];
        q[@intCast(i)] = if (c >= 'A' and c <= 'Z') c + 32 else c;
    }
    q[@intCast(n)] = 0;
    out.len = n;
    out.data = q;
}

// word scanner: fills lo/hi with word bounds. ascii restricts whitespace
// to the six ASCII bytes (bytes.split).
pub fn ps_scan_words(n: i64, p: ?[*]const u8, lo: [*]i64, hi: [*]i64, ascii: bool) callconv(.c) i64 {
    var i: i64 = 0;
    var count: i64 = 0;
    while (i < n) {
        const c: u8 = p.?[@intCast(i)];
        const space = if (ascii) ps_isspace_ascii(c) else ps_ws(c);
        if (space) {
            i += 1;
            continue;
        }
        var j: i64 = i + 1;
        while (j < n) {
            const d: u8 = p.?[@intCast(j)];
            const gap = if (ascii) ps_isspace_ascii(d) else ps_ws(d);
            if (gap) {
                break;
            }
            j += 1;
        }
        lo[@intCast(count)] = i;
        hi[@intCast(count)] = j;
        count += 1;
        i = j;
    }
    return count;
}

// generic split driver. mode 0 = separator (str/bytes same), 1 = str
// whitespace, 2 = bytes whitespace. right = rsplit. maxsplit < 0 unlimited.
pub fn ps_str_split_m(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, mode: i64, maxsplit: i64, right: i64) callconv(.c) ?*ps.PsSeq {
    if (mode == 0 and sn == 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "empty separator");
    }
    const seq = ps.ps_seq_new_k(@sizeOf(ps.PsBuf), 0, 1).?;
    if (mode == 0) {
        if (right == 0) {
            const bound: i64 = @divTrunc(n, sn) + 1;
            const cap: i64 = if (maxsplit < 0 or maxsplit > bound) bound else maxsplit;
            const positions: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap + 1)) * @sizeOf(i64)).?));
            const count = ps_scan_positions(n, p, sn, sp, positions, cap, false);
            var prev: i64 = 0;
            var k: i64 = 0;
            while (k < count) : (k += 1) {
                const pos = positions[@intCast(k)];
                ps_push_view(seq, p.? + @as(usize, @intCast(prev)), pos - prev);
                prev = pos + sn;
            }
            ps_push_view(seq, p.? + @as(usize, @intCast(prev)), n - prev);
            ps.free(positions);
            return seq;
        }
        // rsplit scans non-overlapping from the RIGHT, which is a
        // different match set than the forward scan on overlapping
        // needles: "aaa".rsplit("aa") splits at position 1 where split
        // takes 0. The one linear pass collects every overlapping
        // occurrence, and the right-greedy filter below reproduces the
        // backward scan exactly.
        const cap: i64 = n + 2;
        const cuts: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
        const kept: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
        const raw = ps_scan_positions(n, p, sn, sp, cuts, cap, true);
        // The right-greedy filter: walking the occurrences right to left,
        // keep a position when it ends at or before the previously kept
        // start. kept fills in descending order, exactly the backward
        // scan's own discovery order.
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
            ps_push_view(seq, p, kept[@intCast(k - 1)]);
            var j: i64 = k - 1;
            while (j >= 0) : (j -= 1) {
                const start = kept[@intCast(j)] + sn;
                const end: i64 = if (j > 0) kept[@intCast(j - 1)] else n;
                ps_push_view(seq, p.? + @as(usize, @intCast(start)), end - start);
            }
        } else {
            ps_push_view(seq, p, n);
        }
        ps.free(kept);
        return seq;
    }
    // whitespace modes
    const cap: i64 = @divTrunc(n, 2) + 2;
    const lo: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
    const hi: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(cap)) * @sizeOf(i64)).?));
    const count = ps_scan_words(n, p, lo, hi, mode == 2);
    if (maxsplit < 0 or count <= maxsplit or maxsplit == 0) {
        if (maxsplit == 0 and right == 0 and n > 0) {
            // str.split(None, 0): only leading whitespace is stripped
            var s: i64 = 0;
            while (s < n) {
                const c: u8 = p.?[@intCast(s)];
                const space = if (mode == 2) ps_isspace_ascii(c) else ps_ws(c);
                if (!space) {
                    break;
                }
                s += 1;
            }
            ps_push_view(seq, p.? + @as(usize, @intCast(s)), n - s);
        } else if (maxsplit == 0 and right != 0) {
            // rsplit(None, 0): only trailing whitespace is stripped
            var e: i64 = n;
            while (e > 0) {
                const c: u8 = p.?[@intCast(e - 1)];
                const space = if (mode == 2) ps_isspace_ascii(c) else ps_ws(c);
                if (!space) {
                    break;
                }
                e -= 1;
            }
            ps_push_view(seq, p, e);
        } else {
            var w: i64 = 0;
            while (w < count) : (w += 1) {
                ps_push_view(seq, p.? + @as(usize, @intCast(lo[@intCast(w)])), hi[@intCast(w)] - lo[@intCast(w)]);
            }
        }
    } else if (right == 0) {
        // split: first maxsplit words, then the rest verbatim minus
        // surrounding whitespace.
        var w: i64 = 0;
        while (w < maxsplit) : (w += 1) {
            ps_push_view(seq, p.? + @as(usize, @intCast(lo[@intCast(w)])), hi[@intCast(w)] - lo[@intCast(w)]);
        }
        var s: i64 = hi[@intCast(maxsplit - 1)];
        var e: i64 = n;
        while (s < e and ps_ws(p.?[@intCast(s)])) {
            s += 1;
        }
        while (e > s and ps_ws(p.?[@intCast(e - 1)])) {
            e -= 1;
        }
        ps_push_view(seq, p.? + @as(usize, @intCast(s)), e - s);
    } else {
        // rsplit: head verbatim minus surrounding ws + last maxsplit words
        var e: i64 = lo[@intCast(count - maxsplit)];
        var s: i64 = 0;
        while (e > s and ps_ws(p.?[@intCast(e - 1)])) {
            e -= 1;
        }
        while (s < e and ps_ws(p.?[@intCast(s)])) {
            s += 1;
        }
        ps_push_view(seq, p.? + @as(usize, @intCast(s)), e - s);
        var w: i64 = count - maxsplit;
        while (w < count) : (w += 1) {
            ps_push_view(seq, p.? + @as(usize, @intCast(lo[@intCast(w)])), hi[@intCast(w)] - lo[@intCast(w)]);
        }
    }
    ps.free(lo);
    ps.free(hi);
    return seq;
}

// splitlines: \n \r \r\n \v \f \x1c-\x1e \x85; keepends flag.
pub fn ps_str_splitlines(n: i64, p: ?[*]const u8, keepends: i64) callconv(.c) ?*ps.PsSeq {
    const seq = ps.ps_seq_new_k(@sizeOf(ps.PsBuf), 0, 1).?;
    var i: i64 = 0;
    var start: i64 = 0;
    while (i < n) {
        const c: u8 = p.?[@intCast(i)];
        const isbreak = c == '\n' or c == '\r' or c == 0x0b or c == 0x0c or (c >= 0x1c and c <= 0x1e) or c == 0x85;
        if (!isbreak) {
            i += 1;
            continue;
        }
        const end = i;
        if (c == '\r' and i + 1 < n and p.?[@intCast(i + 1)] == '\n') {
            i += 2;
        } else {
            i += 1;
        }
        if (keepends != 0) {
            ps_push_view(seq, p.? + @as(usize, @intCast(start)), i - start);
        } else {
            ps_push_view(seq, p.? + @as(usize, @intCast(start)), end - start);
        }
        start = i;
    }
    if (start < n) {
        ps_push_view(seq, p.? + @as(usize, @intCast(start)), n - start);
    }
    return seq;
}

pub fn ps_str_zfill(n: i64, p: ?[*]const u8, width: i64, out: *ps.PsBuf) callconv(.c) void {
    const chars = ps_str_nchars(n, p);
    if (width <= chars) {
        ps_buf_copy(out, p, n);
        return;
    }
    const pad: i64 = width - chars;
    const q = ps.ps_str_backing(n + pad).?;
    var s: i64 = 0;
    if (n > 0 and (p.?[0] == '+' or p.?[0] == '-')) {
        q[0] = p.?[0];
        s = 1;
    }
    _ = ps.memset(q + @as(usize, @intCast(s)), '0', @intCast(pad));
    _ = ps.memcpy(q + @as(usize, @intCast(s + pad)), p.? + @as(usize, @intCast(s)), @intCast(n - s));
    out.len = n + pad;
    out.data = q;
}

// pad side: 0 = ljust, 1 = rjust, 2 = center. Width counts code points;
// the fill copies byte-wise so a multi-byte fill extends the buffer.
pub fn ps_str_justify(n: i64, p: ?[*]const u8, width: i64, fn_in: i64, fc_in: ?[*]const u8, side: i64, out: *ps.PsBuf) callconv(.c) void {
    const chars = ps_str_nchars(n, p);
    if (width <= chars) {
        ps_buf_copy(out, p, n);
        return;
    }
    const pad: i64 = width - chars;
    const left: i64 = if (side == 0) 0 else if (side == 1) pad else @divTrunc(pad, 2) + (pad & width & 1);
    var fnv = fn_in;
    var fc = fc_in;
    if (fnv <= 0) {
        fnv = 1;
        fc = " ";
    }
    const padb: i64 = pad * fnv;
    const leftb: i64 = left * fnv;
    const q = ps.ps_str_backing(n + padb).?;
    var i: i64 = 0;
    while (i < leftb) : (i += 1) {
        q[@intCast(i)] = fc.?[@intCast(@mod(i, fnv))];
    }
    _ = ps.memcpy(q + @as(usize, @intCast(leftb)), p, @intCast(n));
    i = leftb + n;
    while (i < n + padb) : (i += 1) {
        q[@intCast(i)] = fc.?[@intCast(@mod(i - leftb - n, fnv))];
    }
    out.len = n + padb;
    out.data = q;
}

pub fn ps_str_removeprefix(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void {
    if (sn <= n and ps.memcmp(p, sp, @intCast(sn)) == 0) {
        ps_buf_copy(out, p.? + @as(usize, @intCast(sn)), n - sn);
        return;
    }
    ps_buf_copy(out, p, n);
}

pub fn ps_str_removesuffix(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void {
    if (sn <= n and sn > 0 and ps.memcmp(p.? + @as(usize, @intCast(n - sn)), sp, @intCast(sn)) == 0) {
        ps_buf_copy(out, p, n - sn);
        return;
    }
    ps_buf_copy(out, p, n);
}

// expandtabs: the tab stops count code points, the bytes copy verbatim.
pub fn ps_str_expandtabs(n: i64, p: ?[*]const u8, tabsize: i64, out: *ps.PsBuf) callconv(.c) void {
    var i: i64 = 0;
    var col: i64 = 0;
    var total: i64 = 0;
    while (i < n) {
        const c: u8 = p.?[@intCast(i)];
        if (c == '\t') {
            const add: i64 = if (tabsize > 0) tabsize - @mod(col, tabsize) else 0;
            total += add;
            col += add;
            i += 1;
        } else {
            const w2: i64 = ps_utf8_len(c);
            total += w2;
            col += if (c == '\n' or c == '\r') -col else 1;
            i += w2;
        }
    }
    const q = ps.ps_str_backing(total) orelse {
        ps.abort();
    };
    var w: usize = 0;
    i = 0;
    col = 0;
    while (i < n) {
        const c: u8 = p.?[@intCast(i)];
        if (c == '\t') {
            const add: i64 = if (tabsize > 0) tabsize - @mod(col, tabsize) else 0;
            _ = ps.memset(q + w, ' ', @intCast(add));
            w += @intCast(add);
            col += add;
            i += 1;
        } else {
            const w2: i64 = ps_utf8_len(c);
            _ = ps.memcpy(q + w, p.? + @as(usize, @intCast(i)), @intCast(w2));
            w += @intCast(w2);
            col = if (c == '\n' or c == '\r') 0 else col + 1;
            i += w2;
        }
    }
    out.len = total;
    out.data = q;
}

// partition: writes three PsBufs into out (16 bytes each, contiguous).
// right = rpartition. Empty sep raises ValueError.
pub fn ps_str_partition(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, right: i64, out_: ?[*]ps.PsBuf) callconv(.c) void {
    // The three bufs are the fields of the synthetic tuple_3 record, whose
    // rc word heads the allocation (slice (a) of the step-3 layout
    // program): the contiguous buf triple starts one word in.
    const out: ?[*]ps.PsBuf = @ptrFromInt(@intFromPtr(out_.?) + 8);
    var at: i64 = -1;
    if (sn == 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "empty separator");
    }
    at = ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, false, right != 0);
    const outs = out.?;
    if (at < 0) {
        if (right == 0) {
            ps_buf_copy(&outs[0], p, n);
            ps_buf_copy(&outs[1], "", 0);
            ps_buf_copy(&outs[2], "", 0);
        } else {
            ps_buf_copy(&outs[0], "", 0);
            ps_buf_copy(&outs[1], "", 0);
            ps_buf_copy(&outs[2], p, n);
        }
        return;
    }
    ps_buf_copy(&outs[0], p, at);
    ps_buf_copy(&outs[1], sp, sn);
    ps_buf_copy(&outs[2], p.? + @as(usize, @intCast(at + sn)), n - at - sn);
}

pub fn ps_buf_partition(n: i64, p: ?[*]const u8, sn: i64, sp: ?[*]const u8, right: i64, out_: ?[*]ps.PsBuf) callconv(.c) void {
    // Same rc-first shift as ps_str_partition.
    const out: ?[*]ps.PsBuf = @ptrFromInt(@intFromPtr(out_.?) + 8);
    var at: i64 = -1;
    if (sn == 0) {
        ps.ps_raise_cstr(ps.PS_VALUE, "empty separator");
    }
    at = ps_sub_pass(p.?, 0, @intCast(n), @intCast(sn), sp.?, false, right != 0);
    const outs = out.?;
    if (at < 0) {
        if (right == 0) {
            ps_buf_copy(&outs[0], p, n);
            ps_buf_copy(&outs[1], "", 0);
            ps_buf_copy(&outs[2], "", 0);
        } else {
            ps_buf_copy(&outs[0], "", 0);
            ps_buf_copy(&outs[1], "", 0);
            ps_buf_copy(&outs[2], p, n);
        }
        return;
    }
    ps_buf_copy(&outs[0], p, at);
    ps_buf_copy(&outs[1], sp, sn);
    ps_buf_copy(&outs[2], p.? + @as(usize, @intCast(at + sn)), n - at - sn);
}

// bytes.strip family (#1424): the six ASCII whitespace bytes only.
// which: 0 both, 1 left, 2 right.
pub fn ps_buf_strip(n: i64, p: ?[*]const u8, which: i64, out: *ps.PsBuf) callconv(.c) void {
    var i: i64 = 0;
    var j: i64 = n;
    while (which != 2 and i < j and ps_isspace_ascii(p.?[@intCast(i)])) {
        i += 1;
    }
    while (which != 1 and j > i and ps_isspace_ascii(p.?[@intCast(j - 1)])) {
        j -= 1;
    }
    if (i == 0 and j == n) {
        ps_buf_copy(out, p, n);
        return;
    }
    ps_buf_copy(out, p.? + @as(usize, @intCast(i)), j - i);
}

// bytes.splitlines (#1424): \n \r \r\n only.
pub fn ps_buf_splitlines(n: i64, p: ?[*]const u8, keepends: i64) callconv(.c) ?*ps.PsSeq {
    const seq = ps_seq_new(@sizeOf(ps.PsBuf), 0).?;
    var i: i64 = 0;
    var start: i64 = 0;
    while (i < n) {
        const c: u8 = p.?[@intCast(i)];
        const isbreak = c == '\n' or c == '\r';
        if (!isbreak) {
            i += 1;
            continue;
        }
        const end = i;
        if (c == '\r' and i + 1 < n and p.?[@intCast(i + 1)] == '\n') {
            i += 2;
        } else {
            i += 1;
        }
        if (keepends != 0) {
            ps_push_view(seq, p.? + @as(usize, @intCast(start)), i - start);
        } else {
            ps_push_view(seq, p.? + @as(usize, @intCast(start)), end - start);
        }
        start = i;
    }
    if (start < n) {
        ps_push_view(seq, p.? + @as(usize, @intCast(start)), n - start);
    }
    return seq;
}

// bytes.zfill (#1424): the width counts bytes.
pub fn ps_buf_zfill(n: i64, p: ?[*]const u8, width: i64, out: *ps.PsBuf) callconv(.c) void {
    if (width <= n) {
        ps_buf_copy(out, p, n);
        return;
    }
    const pad: i64 = width - n;
    var s: i64 = 0;
    const q = ps.ps_str_backing(n + pad).?;
    if (n > 0 and (p.?[0] == '+' or p.?[0] == '-')) {
        q[0] = p.?[0];
        s = 1;
    }
    _ = ps.memset(q + @as(usize, @intCast(s)), '0', @intCast(pad));
    _ = ps.memcpy(q + @as(usize, @intCast(s + pad)), p.? + @as(usize, @intCast(s)), @intCast(n - s));
    out.len = n + pad;
    out.data = q;
}

// bytes.ljust / rjust / center (#1424): the width counts bytes.
pub fn ps_buf_justify(n: i64, p: ?[*]const u8, width: i64, fn_in: i64, fc_in: ?[*]const u8, side: i64, out: *ps.PsBuf) callconv(.c) void {
    if (width <= n) {
        ps_buf_copy(out, p, n);
        return;
    }
    const pad: i64 = width - n;
    const left: i64 = if (side == 0) 0 else if (side == 1) pad else @divTrunc(pad, 2) + (pad & width & 1);
    var fnv = fn_in;
    var fc = fc_in;
    if (fnv <= 0) {
        fnv = 1;
        fc = " ";
    }
    const padb: i64 = pad * fnv;
    const leftb: i64 = left * fnv;
    const q = ps.ps_str_backing(n + padb).?;
    _ = ps.memcpy(q, fc, @intCast(leftb));
    _ = ps.memcpy(q + @as(usize, @intCast(leftb)), p, @intCast(n));
    _ = ps.memset(q + @as(usize, @intCast(leftb + n)), fc.?[0], @intCast(padb - leftb));
    out.len = n + padb;
    out.data = q;
}

// R4/R5: repr of a bytes value (b'...' with escapes) and float(str).
pub fn ps_repr_bytes(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void {
    const q = ps.ps_str_backing(n * 4 + 3).?;
    var w: usize = 0;
    var quote: u8 = '\'';
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        if (p.?[@intCast(i)] == '"' and memchr(p, '\'', @intCast(n)) == null) {
            quote = '"';
        }
    }
    q[w] = 'b';
    w += 1;
    q[w] = quote;
    w += 1;
    i = 0;
    const hex = "0123456789abcdef";
    while (i < n) : (i += 1) {
        const c: u8 = p.?[@intCast(i)];
        if (c == quote or c == '\\') {
            q[w] = '\\';
            w += 1;
            q[w] = c;
            w += 1;
        } else if (c == '\n') {
            q[w] = '\\';
            q[w + 1] = 'n';
            w += 2;
        } else if (c == '\r') {
            q[w] = '\\';
            q[w + 1] = 'r';
            w += 2;
        } else if (c == '\t') {
            q[w] = '\\';
            q[w + 1] = 't';
            w += 2;
        } else if (c >= 0x20 and c < 0x7f) {
            q[w] = c;
            w += 1;
        } else {
            q[w] = '\\';
            q[w + 1] = 'x';
            q[w + 2] = hex[c >> 4];
            q[w + 3] = hex[c & 15];
            w += 4;
        }
    }
    q[w] = quote;
    w += 1;
    out.len = @intCast(w);
    out.data = q;
}

// strict float(str): [ws] sign (digits [.digits] | inf | nan) [e sign
// digits] [ws]; underscores and trailing junk raise ValueError.
pub fn ps_float_from_str(n: i64, p: ?[*]const u8) callconv(.c) f64 {
    var i: i64 = 0;
    var e: i64 = n;
    var sign: i64 = 1;
    var any = false;
    var anyfrac = false;
    var anyexp = false;
    var val: f64 = 0.0;
    var frac: f64 = 0.0;
    var scale: f64 = 0.1;
    var exp: i64 = 0;
    var expsign: i64 = 1;
    while (i < e and ps_ws(p.?[@intCast(i)])) {
        i += 1;
    }
    while (e > i and ps_ws(p.?[@intCast(e - 1)])) {
        e -= 1;
    }
    if (i < e and (p.?[@intCast(i)] == '+' or p.?[@intCast(i)] == '-')) {
        if (p.?[@intCast(i)] == '-') {
            sign = -1;
        }
        i += 1;
    }
    if (i + 3 <= e and (p.?[@intCast(i)] == 'i' or p.?[@intCast(i)] == 'I')) {
        if ((p.?[@intCast(i + 1)] == 'n' or p.?[@intCast(i + 1)] == 'N') and (p.?[@intCast(i + 2)] == 'f' or p.?[@intCast(i + 2)] == 'F')) {
            i += 3;
            if (i + 5 <= e and (p.?[@intCast(i)] == 'i' or p.?[@intCast(i)] == 'I')) {
                i += 5;
            }
            if (i != e) {
                ps.ps_raise_code(ps.PS_VALUE);
            }
            return if (sign > 0) std.math.inf(f64) else -std.math.inf(f64);
        }
    }
    if (i + 3 <= e and (p.?[@intCast(i)] == 'n' or p.?[@intCast(i)] == 'N') and (p.?[@intCast(i + 1)] == 'a' or p.?[@intCast(i + 1)] == 'A') and
        (p.?[@intCast(i + 2)] == 'n' or p.?[@intCast(i + 2)] == 'N'))
    {
        i += 3;
        if (i != e) {
            ps.ps_raise_code(ps.PS_VALUE);
        }
        return std.math.nan(f64);
    }
    while (i < e and ps_isdig(p.?[@intCast(i)])) {
        val = val * 10.0 + @as(f64, @floatFromInt(p.?[@intCast(i)] - '0'));
        i += 1;
        any = true;
    }
    if (i < e and p.?[@intCast(i)] == '.') {
        i += 1;
        while (i < e and ps_isdig(p.?[@intCast(i)])) {
            frac += scale * @as(f64, @floatFromInt(p.?[@intCast(i)] - '0'));
            scale /= 10.0;
            i += 1;
            anyfrac = true;
        }
    }
    if (!any and !anyfrac) {
        ps.ps_raise_code(ps.PS_VALUE);
    }
    val += frac;
    if (i < e and (p.?[@intCast(i)] == 'e' or p.?[@intCast(i)] == 'E')) {
        i += 1;
        if (i < e and (p.?[@intCast(i)] == '+' or p.?[@intCast(i)] == '-')) {
            if (p.?[@intCast(i)] == '-') {
                expsign = -1;
            }
            i += 1;
        }
        while (i < e and ps_isdig(p.?[@intCast(i)])) {
            exp = exp * 10 + (p.?[@intCast(i)] - '0');
            i += 1;
            anyexp = true;
        }
        if (!anyexp) {
            ps.ps_raise_code(ps.PS_VALUE);
        }
    }
    if (i != e) {
        ps.ps_raise_code(ps.PS_VALUE);
    }
    if (exp != 0) {
        var mult: f64 = 1.0;
        var k: i64 = 0;
        while (k < exp and k < 400) : (k += 1) {
            mult *= 10.0;
        }
        if (expsign < 0) {
            val /= mult;
        } else {
            val *= mult;
        }
    }
    return if (sign > 0) val else -val;
}

// by-kind list.insert/pop wrappers (generic _c_pieces arg marshaling)
pub fn ps_seq_insert_i64(s: *ps.PsSeq, i: i64, v: i64) callconv(.c) void {
    ps_seq_insert(s, i, &v);
}
pub fn ps_seq_insert_f64(s: *ps.PsSeq, i: i64, v: f64) callconv(.c) void {
    ps_seq_insert(s, i, &v);
}
pub fn ps_seq_insert_buf(s: *ps.PsSeq, i: i64, n: i64, p: ?[*]u8) callconv(.c) void {
    var b: ps.PsBuf = undefined;
    b.len = n;
    b.data = p;
    ps.ps_rt_str_retain(p);
    ps_seq_insert(s, i, &b);
}

fn ps_pop_index(s: *ps.PsSeq, i_in: i64) i64 {
    var i = i_in;
    if (i < 0) {
        i += s.len;
    }
    if (i < 0 or i >= s.len) {
        ps.ps_raise_code(ps.PS_INDEX);
    }
    return i;
}

pub fn ps_seq_pop_i64(s: *ps.PsSeq, i_in: i64) callconv(.c) i64 {
    const i = ps_pop_index(s, i_in);
    const v = @as(*const i64, @ptrCast(@alignCast(ps_cell(s, i)))).*;
    ps_seq_drop(s, i);
    return v;
}

pub fn ps_seq_pop_f64(s: *ps.PsSeq, i_in: i64) callconv(.c) f64 {
    const i = ps_pop_index(s, i_in);
    const v = @as(*const f64, @ptrCast(@alignCast(ps_cell(s, i)))).*;
    ps_seq_drop(s, i);
    return v;
}

pub fn ps_seq_pop_buf(s: *ps.PsSeq, i_in: i64, out: *ps.PsBuf) callconv(.c) void {
    const i = ps_pop_index(s, i_in);
    out.* = @as(*const ps.PsBuf, @ptrCast(@alignCast(ps_cell(s, i)))).*;
    ps_seq_drop(s, i);
}

pub fn ps_seq_del(s: *ps.PsSeq, i: i64) callconv(.c) void {
    ps_seq_drop(s, ps_pop_index(s, i));
}

// Object-member variants count inside the composite: insert gains the
// container's reference, remove ends it, pop transfers it untouched.
pub fn ps_seq_insert_obj(s: *ps.PsSeq, i: i64, shell: ?*anyopaque) callconv(.c) void {
    if (shell != null) {
        ps.ps_obj_retain(shell);
    }
    ps_seq_insert(s, i, @ptrCast(&shell));
}

pub fn ps_seq_pop_obj(s: *ps.PsSeq, i_in: i64) callconv(.c) ?*anyopaque {
    const i = ps_pop_index(s, i_in);
    const v = @as(*const ?*anyopaque, @ptrCast(@alignCast(ps_cell(s, i)))).*;
    ps_seq_drop(s, i);
    return v;
}

pub fn ps_seq_del_str(s: *ps.PsSeq, i_in: i64) callconv(.c) void {
    const i = ps_pop_index(s, i_in);
    const old = @as(*const ps.PsBuf, @ptrCast(@alignCast(ps_cell(s, i)))).data;
    ps_seq_drop(s, i);
    ps.ps_rt_str_release(old);
}

pub fn ps_seq_del_obj(s: *ps.PsSeq, i_in: i64) callconv(.c) void {
    const i = ps_pop_index(s, i_in);
    const old = @as(*const ?*anyopaque, @ptrCast(@alignCast(ps_cell(s, i)))).*;
    ps_seq_drop(s, i);
    ps_obj_release(old);
}

pub fn ps_seq_clear_i64(s: *ps.PsSeq) callconv(.c) void {
    s.len = 0;
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_clear_f64(s: *ps.PsSeq) callconv(.c) void {
    s.len = 0;
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_clear_buf(s: *ps.PsSeq) callconv(.c) void {
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        ps.ps_rt_str_release(@as(*const ps.PsBuf, @ptrCast(@alignCast(ps_cell(s, i)))).data);
    }
    s.len = 0;
    ps_seq_index_invalidate(s);
}

pub fn ps_seq_clear_obj(s: *ps.PsSeq) callconv(.c) void {
    var i: i64 = 0;
    while (i < s.len) : (i += 1) {
        ps_obj_release(@as(*const ?*anyopaque, @ptrCast(@alignCast(ps_cell(s, i)))).*);
    }
    s.len = 0;
    ps_seq_index_invalidate(s);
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
    @export(&ps_seq_concat, .{ .name = "ps_seq_concat", .visibility = .hidden });
    @export(&ps_scan_positions, .{ .name = "ps_scan_positions", .visibility = .hidden });
    @export(&ps_scan_words, .{ .name = "ps_scan_words", .visibility = .hidden });
    @export(&ps_seq_repeat, .{ .name = "ps_seq_repeat", .visibility = .hidden });
    @export(&ps_seq_extend, .{ .name = "ps_seq_extend", .visibility = .hidden });
    @export(&ps_seq_insert, .{ .name = "ps_seq_insert", .visibility = .hidden });
    @export(&ps_seq_reverse, .{ .name = "ps_seq_reverse", .visibility = .hidden });
    @export(&ps_seq_sort_i64, .{ .name = "ps_seq_sort_i64", .visibility = .hidden });
    @export(&ps_seq_sort_f64, .{ .name = "ps_seq_sort_f64", .visibility = .hidden });
    @export(&ps_seq_sort_buf, .{ .name = "ps_seq_sort_buf", .visibility = .hidden });
    @export(&ps_int_bit_count, .{ .name = "ps_int_bit_count", .visibility = .hidden });
    @export(&ps_int_bit_length, .{ .name = "ps_int_bit_length", .visibility = .hidden });
    @export(&ps_buf_hex, .{ .name = "ps_buf_hex", .visibility = .hidden });
    @export(&ps_buf_hex_sep, .{ .name = "ps_buf_hex_sep", .visibility = .hidden });
    @export(&ps_float_hex, .{ .name = "ps_float_hex", .visibility = .hidden });
    @export(&ps_float_ratio, .{ .name = "ps_float_ratio", .visibility = .hidden });
    @export(&ps_int_ratio, .{ .name = "ps_int_ratio", .visibility = .hidden });
    @export(&ps_int_to_bytes, .{ .name = "ps_int_to_bytes", .visibility = .hidden });
    @export(&ps_int_frombytes, .{ .name = "ps_int_frombytes", .visibility = .hidden });
    @export(&ps_zip_strict_verify, .{ .name = "ps_zip_strict_verify", .visibility = .hidden });
    @export(&ps_int_is_integer, .{ .name = "ps_int_is_integer", .visibility = .hidden });
    @export(&ps_float_is_integer, .{ .name = "ps_float_is_integer", .visibility = .hidden });
    @export(&ps_seq_index_i64, .{ .name = "ps_seq_index_i64", .visibility = .hidden });
    @export(&ps_seq_index_f64, .{ .name = "ps_seq_index_f64", .visibility = .hidden });
    @export(&ps_seq_index_buf, .{ .name = "ps_seq_index_buf", .visibility = .hidden });
    @export(&ps_seq_count_i64, .{ .name = "ps_seq_count_i64", .visibility = .hidden });
    @export(&ps_seq_count_f64, .{ .name = "ps_seq_count_f64", .visibility = .hidden });
    @export(&ps_seq_count_buf, .{ .name = "ps_seq_count_buf", .visibility = .hidden });
    @export(&ps_seq_remove_i64, .{ .name = "ps_seq_remove_i64", .visibility = .hidden });
    @export(&ps_seq_remove_f64, .{ .name = "ps_seq_remove_f64", .visibility = .hidden });
    @export(&ps_seq_remove_buf, .{ .name = "ps_seq_remove_buf", .visibility = .hidden });
    @export(&ps_map_del, .{ .name = "ps_map_del", .visibility = .hidden });
    @export(&ps_dict_first_key, .{ .name = "ps_dict_first_key", .visibility = .hidden });
    @export(&ps_map_clear, .{ .name = "ps_map_clear", .visibility = .hidden });
    @export(&ps_sys_getrefcount, .{ .name = "ps_sys_getrefcount", .visibility = .hidden });
    @export(&ps_sys_getrefcount_str, .{ .name = "ps_sys_getrefcount_str", .visibility = .hidden });
    @export(&ps_map_update, .{ .name = "ps_map_update", .visibility = .hidden });
    @export(&ps_dict_values, .{ .name = "ps_dict_values", .visibility = .hidden });
    @export(&ps_dict_items, .{ .name = "ps_dict_items", .visibility = .hidden });
    @export(&ps_str_isdigit, .{ .name = "ps_str_isdigit", .visibility = .hidden });
    @export(&ps_str_isdecimal, .{ .name = "ps_str_isdecimal", .visibility = .hidden });
    @export(&ps_str_isnumeric, .{ .name = "ps_str_isnumeric", .visibility = .hidden });
    @export(&ps_str_isprintable, .{ .name = "ps_str_isprintable", .visibility = .hidden });
    @export(&ps_str_istitle, .{ .name = "ps_str_istitle", .visibility = .hidden });
    @export(&ps_str_isalpha, .{ .name = "ps_str_isalpha", .visibility = .hidden });
    @export(&ps_str_isalnum, .{ .name = "ps_str_isalnum", .visibility = .hidden });
    @export(&ps_str_isspace, .{ .name = "ps_str_isspace", .visibility = .hidden });
    @export(&ps_str_isupper, .{ .name = "ps_str_isupper", .visibility = .hidden });
    @export(&ps_str_islower, .{ .name = "ps_str_islower", .visibility = .hidden });
    @export(&ps_str_isascii, .{ .name = "ps_str_isascii", .visibility = .hidden });
    @export(&ps_str_count, .{ .name = "ps_str_count", .visibility = .hidden });
    @export(&ps_str_index, .{ .name = "ps_str_index", .visibility = .hidden });
    @export(&ps_str_rfind, .{ .name = "ps_str_rfind", .visibility = .hidden });
    @export(&ps_str_startswith_range, .{ .name = "ps_str_startswith_range", .visibility = .hidden });
    @export(&ps_str_endswith_range, .{ .name = "ps_str_endswith_range", .visibility = .hidden });
    @export(&ps_buf_startswith_range, .{ .name = "ps_buf_startswith_range", .visibility = .hidden });
    @export(&ps_buf_endswith_range, .{ .name = "ps_buf_endswith_range", .visibility = .hidden });
    @export(&ps_str_find_range, .{ .name = "ps_str_find_range", .visibility = .hidden });
    @export(&ps_str_rfind_range, .{ .name = "ps_str_rfind_range", .visibility = .hidden });
    @export(&ps_str_count_range, .{ .name = "ps_str_count_range", .visibility = .hidden });
    @export(&ps_str_index_range, .{ .name = "ps_str_index_range", .visibility = .hidden });
    @export(&ps_str_rindex_range, .{ .name = "ps_str_rindex_range", .visibility = .hidden });
    @export(&ps_buf_index_range, .{ .name = "ps_buf_index_range", .visibility = .hidden });
    @export(&ps_buf_rindex_range, .{ .name = "ps_buf_rindex_range", .visibility = .hidden });
    @export(&ps_buf_find_range, .{ .name = "ps_buf_find_range", .visibility = .hidden });
    @export(&ps_buf_rfind_range, .{ .name = "ps_buf_rfind_range", .visibility = .hidden });
    @export(&ps_buf_count_range, .{ .name = "ps_buf_count_range", .visibility = .hidden });
    @export(&ps_str_replace_count, .{ .name = "ps_str_replace_count", .visibility = .hidden });
    @export(&ps_str_strip_chars, .{ .name = "ps_str_strip_chars", .visibility = .hidden });
    @export(&ps_buf_strip_chars, .{ .name = "ps_buf_strip_chars", .visibility = .hidden });
    @export(&ps_buf_find_from, .{ .name = "ps_buf_find_from", .visibility = .hidden });
    @export(&ps_buf_index, .{ .name = "ps_buf_index", .visibility = .hidden });
    @export(&ps_buf_rfind, .{ .name = "ps_buf_rfind", .visibility = .hidden });
    @export(&ps_buf_rindex, .{ .name = "ps_buf_rindex", .visibility = .hidden });
    @export(&ps_str_rindex, .{ .name = "ps_str_rindex", .visibility = .hidden });
    @export(&ps_buf_count, .{ .name = "ps_buf_count", .visibility = .hidden });
    @export(&ps_buf_isdigit, .{ .name = "ps_buf_isdigit", .visibility = .hidden });
    @export(&ps_buf_isalpha, .{ .name = "ps_buf_isalpha", .visibility = .hidden });
    @export(&ps_buf_isalnum, .{ .name = "ps_buf_isalnum", .visibility = .hidden });
    @export(&ps_buf_isspace, .{ .name = "ps_buf_isspace", .visibility = .hidden });
    @export(&ps_buf_isupper, .{ .name = "ps_buf_isupper", .visibility = .hidden });
    @export(&ps_buf_islower, .{ .name = "ps_buf_islower", .visibility = .hidden });
    @export(&ps_buf_upper, .{ .name = "ps_buf_upper", .visibility = .hidden });
    @export(&ps_buf_lower, .{ .name = "ps_buf_lower", .visibility = .hidden });
    @export(&ps_str_split_m, .{ .name = "ps_str_split_m", .visibility = .hidden });
    @export(&ps_str_splitlines, .{ .name = "ps_str_splitlines", .visibility = .hidden });
    @export(&ps_str_zfill, .{ .name = "ps_str_zfill", .visibility = .hidden });
    @export(&ps_str_justify, .{ .name = "ps_str_justify", .visibility = .hidden });
    @export(&ps_str_removeprefix, .{ .name = "ps_str_removeprefix", .visibility = .hidden });
    @export(&ps_str_removesuffix, .{ .name = "ps_str_removesuffix", .visibility = .hidden });
    @export(&ps_str_expandtabs, .{ .name = "ps_str_expandtabs", .visibility = .hidden });
    @export(&ps_str_partition, .{ .name = "ps_str_partition", .visibility = .hidden });
    @export(&ps_buf_partition, .{ .name = "ps_buf_partition", .visibility = .hidden });
    @export(&ps_buf_strip, .{ .name = "ps_buf_strip", .visibility = .hidden });
    @export(&ps_buf_splitlines, .{ .name = "ps_buf_splitlines", .visibility = .hidden });
    @export(&ps_buf_zfill, .{ .name = "ps_buf_zfill", .visibility = .hidden });
    @export(&ps_buf_justify, .{ .name = "ps_buf_justify", .visibility = .hidden });
    @export(&ps_repr_bytes, .{ .name = "ps_repr_bytes", .visibility = .hidden });
    @export(&ps_float_from_str, .{ .name = "ps_float_from_str", .visibility = .hidden });
    @export(&ps_seq_insert_i64, .{ .name = "ps_seq_insert_i64", .visibility = .hidden });
    @export(&ps_seq_insert_f64, .{ .name = "ps_seq_insert_f64", .visibility = .hidden });
    @export(&ps_seq_insert_buf, .{ .name = "ps_seq_insert_buf", .visibility = .hidden });
    @export(&ps_seq_pop_i64, .{ .name = "ps_seq_pop_i64", .visibility = .hidden });
    @export(&ps_seq_pop_f64, .{ .name = "ps_seq_pop_f64", .visibility = .hidden });
    @export(&ps_seq_pop_buf, .{ .name = "ps_seq_pop_buf", .visibility = .hidden });
    @export(&ps_seq_del, .{ .name = "ps_seq_del", .visibility = .hidden });
    @export(&ps_seq_insert_obj, .{ .name = "ps_seq_insert_obj", .visibility = .hidden });
    @export(&ps_seq_pop_obj, .{ .name = "ps_seq_pop_obj", .visibility = .hidden });
    @export(&ps_seq_del_str, .{ .name = "ps_seq_del_str", .visibility = .hidden });
    @export(&ps_seq_del_obj, .{ .name = "ps_seq_del_obj", .visibility = .hidden });
    @export(&ps_seq_clear_i64, .{ .name = "ps_seq_clear_i64", .visibility = .hidden });
    @export(&ps_seq_clear_f64, .{ .name = "ps_seq_clear_f64", .visibility = .hidden });
    @export(&ps_seq_clear_buf, .{ .name = "ps_seq_clear_buf", .visibility = .hidden });
    @export(&ps_seq_clear_obj, .{ .name = "ps_seq_clear_obj", .visibility = .hidden });
}
