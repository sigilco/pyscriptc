// The exception machinery - the zig port of the ps_rt.c exception core:
// the builtin hierarchy tables, the user-class registry, the report and
// delivery paths, the raise family and the PEP 654 group machinery.
// Line-for-line faithful: same messages, same walk orders, same MRO turn
// in the one diamond. What does not port:
//
// - ps_try_call/ps_exc_catch and the jump-slot free list stay in C
//   (ps_try.c). jmp_buf sizing is libc-private per platform and correct
//   codegen across the longjmp boundary needs the returns_twice attribute
//   LLVM only honors from the C declaration; the buffer is opaque to every
//   consumer, so ps_deliver longjmps through it without ever sizing it.
// - ReleaseSafe adds bounds and overflow checks the C never had.

const ps = @import("ziginc.zig");

// wasi has no getpid, and zig's default panic printing pulls it in through
// std.debug's thread reporting: every safety check in every unit would make
// the wasm object unresolvable. no_panic traps instead, which is the right
// posture for corruption inside a runtime primitive on any target; native
// targets keep the full diagnostic handler.
pub const panic = if (@import("builtin").os.tag == .wasi) @import("std").debug.no_panic else @import("std").debug.FullPanic(@import("std").debug.defaultPanic);
const std = @import("std");
const builtin = @import("builtin");

extern fn ps_repr_str(n: i64, p: ?[*]const u8, out: *ps.PsBuf) void;
extern fn ps_grow_add(g: *ps.PsGrow, p: ?*const anyopaque, n: i64) void;
extern fn ps_grow_finish_str(g: *ps.PsGrow, out: *ps.PsBuf) void;

extern fn ps_buf_copy(out: *ps.PsBuf, p: ?*const anyopaque, n: i64) void;
extern fn ps_seq_new(elem: i64, n: i64) ?*ps.PsSeq;
extern fn ps_seq_get(s: ?*ps.PsSeq, i: i64, out: ?*anyopaque) void;
extern fn ps_seq_set(s: ?*ps.PsSeq, i: i64, src: ?*anyopaque) void;
extern fn ps_thread_join_nondaemon() void;
extern fn exit(status: c_int) noreturn;
extern fn strcmp(a: [*:0]const u8, b: [*:0]const u8) c_int;
extern fn strerror(errnum: c_int) [*:0]u8;
extern fn fprintf(stream: ?*anyopaque, fmt: [*:0]const u8, ...) c_int;
extern fn fwrite(ptr: ?*const anyopaque, size: usize, nmemb: usize, stream: ?*anyopaque) usize;
extern fn fputc(c: c_int, stream: ?*anyopaque) c_int;
extern var stderr: ?*anyopaque;
extern var __stderrp: ?*anyopaque;
extern fn __acrt_iob_func(idx: c_int) ?*anyopaque;

// stderr is not a real global on two of the three desktop ABIs: Darwin's
// stdio spells it __stderrp and mingw's is __acrt_iob_func(2) behind a
// macro no extern declaration can see. Only glibc and wasi-libc export the
// bare name. The comptime fold keeps exactly one extern referenced per
// target, so the dead spellings never reach the linker.
inline fn stderrPtr() ?*anyopaque {
    const tag = @import("builtin").os.tag;
    if (tag == .windows) return __acrt_iob_func(2);
    if (tag.isDarwin()) return __stderrp;
    return stderr;
}

extern fn ps_try_top_buf() ?*anyopaque;
extern fn ps_exc_catch(fnptr: *const fn (?*anyopaque) callconv(.c) i32, env: ?*anyopaque, status: *i32, out: *?*ps.PsExc) c_int;

// The unwind crossing: siglongjmp on POSIX, plain longjmp on windows - the
// savemask-0 form makes them the same thing there, exactly as ps_compat.h
// specifies. wasm is neither: libc longjmp does not exist as a plain symbol
// there at all. clang compiles the C units with the sjlj lowering, which
// rewrites every setjmp/longjmp call into the __wasm_setjmp/__wasm_longjmp
// protocol rt_wasm.c implements; a zig extern cannot ride that rewriting, so
// the wasm arm calls rt_wasm.c's entry directly - it stores the value into
// the frame buffer and throws the __c_longjmp tag the lowering catches.
extern fn siglongjmp(env: ?*anyopaque, val: c_int) noreturn;
extern fn longjmp(env: ?*anyopaque, val: c_int) noreturn;
extern fn __wasm_longjmp(env: ?*anyopaque, val: c_int) noreturn;

inline fn ps_unwind(buf: ?*anyopaque, val: c_int) noreturn {
    if (comptime builtin.cpu.arch.isWasm()) {
        __wasm_longjmp(buf, val);
    } else if (comptime builtin.os.tag == .windows) {
        longjmp(buf, val);
    } else {
        siglongjmp(buf, val);
    }
}

const PS_BASEEXCEPTION: i32 = 1;
const PS_BASEEXCEPTIONGROUP: i32 = 2;
const PS_EXCEPTIONGROUP: i32 = 3;
const PS_GENERATOREXIT: i32 = 4;
const PS_SYSTEMEXIT: i32 = 6;
const PS_EXCEPTION: i32 = 7;
const PS_ARITHMETICERROR: i32 = 8;
const PS_ATTRIBUTEERROR: i32 = 13;
const PS_IMPORTERROR: i32 = 16;
const PS_LOOKUPERROR: i32 = 18;
const PS_INDEXERROR: i32 = 19;
const PS_KEYERROR: i32 = 20;
const PS_NAMEERROR: i32 = 22;
const PS_OSERROR: i32 = 24;
const PS_RUNTIMEERROR: i32 = 41;
const PS_SYNTAXERROR: i32 = 46;
const PS_INDENTATIONERROR: i32 = 47;
const PS_VALUEERROR: i32 = 51;
const PS_UNICODEERROR: i32 = 52;
const PS_WARNING: i32 = 56;
const PS_KEY: i32 = PS_KEYERROR;
const PS_RUNTIME: i32 = PS_RUNTIMEERROR;
const PS_ZERO_DIV: i32 = 11;
const PS_USER_BASE: i32 = 256;
const PS_USER_EXC_MAX: i32 = 1024;
const PS_RESERVED_BASE: i32 = 0x7FFFFFF0;
const PS_GENERATOR_EXIT: i32 = 0x7FFFFFF0;
const PS_STOP_ASYNC: i32 = 0x7FFFFFF1;
const PS_CANCELLED: i32 = 0x7FFFFFF2;
const PS_TIMEOUT: i32 = 0x7FFFFFF3;
const PS_QUEUE_EMPTY: i32 = 0x7FFFFFF4;
const PS_QUEUE_FULL: i32 = 0x7FFFFFF5;
const PS_CONCURRENT_CANCELLED: i32 = 0x7FFFFFF6;
const PS_RAISED: i32 = -1;
const PS_EXC_FLAG_PREQUOTED: i32 = 1;
const PS_EXC_FLAG_EXIT_STATUS: i32 = 2;
const PS_EXC_FLAG_EXIT_MSG: i32 = 4;
const PS_EXC_FLAG_SHARED: i32 = 8;
// The OSError subclass codes the errno mapping returns.
const PS_FILENOTFOUNDERROR: i32 = 33;
const PS_FILEEXISTSERROR: i32 = 32;
const PS_ISADIRECTORYERROR: i32 = 35;
const PS_NOTADIRECTORYERROR: i32 = 36;
const PS_PERMISSIONERROR: i32 = 37;
const PS_INTERRUPTEDERROR: i32 = 34;
const PS_BROKENPIPEERROR: i32 = 28;
const PS_CONNECTIONREFUSEDERROR: i32 = 30;
const PS_CONNECTIONRESETERROR: i32 = 31;
const PS_CONNECTIONABORTEDERROR: i32 = 29;
const PS_TIMEOUTERROR: i32 = 39;
const PS_PROCESSLOOKUPERROR: i32 = 38;
const PS_CHILDPROCESSERROR: i32 = 26;


const PsUserExc = extern struct {
    code: i32,
    parent: i32,
    name: ?[*:0]const u8,
    payload_size: i32,
};

var ps_user_exc: [PS_USER_EXC_MAX]PsUserExc = undefined;
var ps_user_exc_n: i32 = 0;
var ps_user_exc_init = false;

// Parent chain for the builtin codes: a parent always has a smaller code
// than its children, so the walk towards zero ends at the root.
const ps_exc_parent_head = [_]i32{
    0, // unused index 0: the root's parent
    0, // BaseException: the root
    PS_BASEEXCEPTION, // BaseExceptionGroup
    PS_BASEEXCEPTIONGROUP, // ExceptionGroup
    PS_BASEEXCEPTION, // GeneratorExit
    PS_BASEEXCEPTION, // KeyboardInterrupt
    PS_BASEEXCEPTION, // SystemExit
    PS_BASEEXCEPTION, // Exception
    PS_EXCEPTION, // ArithmeticError
    PS_ARITHMETICERROR, // FloatingPointError
    PS_ARITHMETICERROR, // OverflowError
    PS_ARITHMETICERROR, // ZeroDivisionError
    PS_EXCEPTION, // AssertionError
    PS_EXCEPTION, // AttributeError
    PS_EXCEPTION, // BufferError
    PS_EXCEPTION, // EOFError
    PS_EXCEPTION, // ImportError
    PS_IMPORTERROR, // ModuleNotFoundError
    PS_EXCEPTION, // LookupError
    PS_LOOKUPERROR, // IndexError
    PS_LOOKUPERROR, // KeyError
    PS_EXCEPTION, // MemoryError
    PS_EXCEPTION, // NameError
    PS_NAMEERROR, // UnboundLocalError
    PS_EXCEPTION, // OSError
    PS_OSERROR, // BlockingIOError
    PS_OSERROR, // ChildProcessError
    PS_OSERROR, // ConnectionError
    27, // BrokenPipeError (PS_CONNECTIONERROR)
    27, // ConnectionAbortedError
    27, // ConnectionRefusedError
    27, // ConnectionResetError
    PS_OSERROR, // FileExistsError
    PS_OSERROR, // FileNotFoundError
    PS_OSERROR, // InterruptedError
    PS_OSERROR, // IsADirectoryError
    PS_OSERROR, // NotADirectoryError
    PS_OSERROR, // PermissionError
    PS_OSERROR, // ProcessLookupError
    PS_OSERROR, // TimeoutError
    PS_EXCEPTION, // ReferenceError
    PS_EXCEPTION, // RuntimeError
    PS_RUNTIMEERROR, // NotImplementedError
    PS_RUNTIMEERROR, // RecursionError
    PS_EXCEPTION, // StopAsyncIteration
    PS_EXCEPTION, // StopIteration
    PS_EXCEPTION, // SyntaxError
    PS_SYNTAXERROR, // IndentationError
    PS_INDENTATIONERROR, // TabError
    PS_EXCEPTION, // SystemError
    PS_EXCEPTION, // TypeError
    PS_EXCEPTION, // ValueError
    PS_VALUEERROR, // UnicodeError
    PS_UNICODEERROR, // UnicodeDecodeError
    PS_UNICODEERROR, // UnicodeEncodeError
    PS_UNICODEERROR, // UnicodeTranslateError
    PS_EXCEPTION, // Warning
    PS_WARNING, // BytesWarning
    PS_WARNING, // DeprecationWarning
    PS_WARNING, // EncodingWarning
    PS_WARNING, // FutureWarning
    PS_WARNING, // ImportWarning
    PS_WARNING, // PendingDeprecationWarning
    PS_WARNING, // ResourceWarning
    PS_WARNING, // RuntimeWarning
    PS_WARNING, // SyntaxWarning
    PS_WARNING, // UnicodeWarning
    PS_WARNING, // UserWarning
};
const ps_exc_parent = ps_exc_parent_head ++ @as([256 - 68]i32, @splat(0));

// Class names for the builtin codes, indexed by code. Index 0 is unused.
const ps_exc_names_head = [_]?[*:0]const u8{
    null,
    "BaseException",
    "BaseExceptionGroup",
    "ExceptionGroup",
    "GeneratorExit",
    "KeyboardInterrupt",
    "SystemExit",
    "Exception",
    "ArithmeticError",
    "FloatingPointError",
    "OverflowError",
    "ZeroDivisionError",
    "AssertionError",
    "AttributeError",
    "BufferError",
    "EOFError",
    "ImportError",
    "ModuleNotFoundError",
    "LookupError",
    "IndexError",
    "KeyError",
    "MemoryError",
    "NameError",
    "UnboundLocalError",
    "OSError",
    "BlockingIOError",
    "ChildProcessError",
    "ConnectionError",
    "BrokenPipeError",
    "ConnectionAbortedError",
    "ConnectionRefusedError",
    "ConnectionResetError",
    "FileExistsError",
    "FileNotFoundError",
    "InterruptedError",
    "IsADirectoryError",
    "NotADirectoryError",
    "PermissionError",
    "ProcessLookupError",
    "TimeoutError",
    "ReferenceError",
    "RuntimeError",
    "NotImplementedError",
    "RecursionError",
    "StopAsyncIteration",
    "StopIteration",
    "SyntaxError",
    "IndentationError",
    "TabError",
    "SystemError",
    "TypeError",
    "ValueError",
    "UnicodeError",
    "UnicodeDecodeError",
    "UnicodeEncodeError",
    "UnicodeTranslateError",
    "Warning",
    "BytesWarning",
    "DeprecationWarning",
    "EncodingWarning",
    "FutureWarning",
    "ImportWarning",
    "PendingDeprecationWarning",
    "ResourceWarning",
    "RuntimeWarning",
    "SyntaxWarning",
    "UnicodeWarning",
    "UserWarning",
};
const ps_exc_names = ps_exc_names_head ++ @as([256 - 68]?[*:0]const u8, @splat(null));

fn psExcName(code: i32) [*:0]const u8 {
    if (code > 0 and code < PS_USER_BASE) {
        if (ps_exc_names[@intCast(code)]) |name| {
            return name;
        }
    }
    switch (code) {
        PS_GENERATOR_EXIT => return "GeneratorExit",
        PS_STOP_ASYNC => return "StopAsyncIteration",
        PS_CANCELLED => return "CancelledError",
        PS_TIMEOUT => return "TimeoutError",
        PS_QUEUE_EMPTY => return "Empty",
        PS_QUEUE_FULL => return "Full",
        PS_CONCURRENT_CANCELLED => return "CancelledError",
        else => {},
    }
    if (code >= PS_USER_BASE) {
        const index: i32 = code - PS_USER_BASE;
        if (index < ps_user_exc_n and ps_user_exc[@intCast(index)].name != null) {
            return ps_user_exc[@intCast(index)].name.?;
        }
    }
    return "RuntimeError";
}

pub fn ps_exc_new(code: i32) callconv(.c) *ps.PsExc {
    const e: *ps.PsExc = @ptrCast(@alignCast(ps.calloc(1, @sizeOf(ps.PsExc)).?));
    e.code = code;
    const name = psExcName(code);
    e.name.data = @ptrCast(@constCast(name));
    e.name.len = @intCast(ps.strlen(name));
    const msg = ps.calloc(256, 1) orelse ps.abort();
    e.message.data = @ptrCast(msg);
    if (code >= PS_USER_BASE) {
        const index: i32 = code - PS_USER_BASE;
        if (index < ps_user_exc_n and ps_user_exc[@intCast(index)].payload_size > 0) {
            const payload = ps.calloc(1, @intCast(ps_user_exc[@intCast(index)].payload_size)) orelse ps.abort();
            e.payload = payload;
        }
    }
    return e;
}

// CPython prints a str message as its repr: quoted, with the escapes.
pub fn ps_report_quoted(g: *ps.PsGrow, msg: *const ps.PsBuf) callconv(.c) void {
    var quoted: ps.PsBuf = undefined;
    ps_repr_str(msg.len, msg.data, &quoted);
    ps_grow_add(g, quoted.data, quoted.len);
    ps.ps_rt_str_release(quoted.data);
}

fn psExcQuoted(msg: *const ps.PsBuf) ps.PsBuf {
    var g: ps.PsGrow = undefined;
    var out: ps.PsBuf = undefined;
    ps.ps_grow_init(&g);
    ps_report_quoted(&g, msg);
    ps_grow_finish_str(&g, &out);
    return out;
}

pub fn ps_repr_quoted(n: i64, p: ?[*]const u8, out: *ps.PsBuf) callconv(.c) void {
    var g: ps.PsGrow = undefined;
    var msg: ps.PsBuf = undefined;
    msg.len = n;
    msg.data = @ptrCast(@constCast(p));
    ps.ps_grow_init(&g);
    ps_report_quoted(&g, &msg);
    ps_grow_finish_str(&g, out);
}

fn psReportOne(e: ?*ps.PsExc) void {
    if (e == null) {
        _ = fprintf(stderrPtr(), "RuntimeError\n");
        return;
    }
    const rec = e.?;
    if (rec.message.len > 0) {
        if (ps_exc_isa(rec.code, PS_KEY) != 0 and (rec.flags & PS_EXC_FLAG_PREQUOTED) == 0) {
            // CPython prints a KeyError message as its repr: quoted.
            const quoted = psExcQuoted(&rec.message);
            _ = fprintf(stderrPtr(), "%s: %s\n", psExcName(rec.code), quoted.data);
            ps.ps_rt_str_release(quoted.data);
        } else {
            _ = fprintf(stderrPtr(), "%s: %s\n", psExcName(rec.code), rec.message.data);
        }
    } else {
        _ = fprintf(stderrPtr(), "%s\n", psExcName(rec.code));
    }
}

pub fn ps_report_current(prefix: ?[*:0]const u8) callconv(.c) void {
    const e = ps.ps_current;
    if (prefix != null and prefix.?[0] != 0) {
        _ = fprintf(stderrPtr(), "%s\n", prefix);
    }
    if (e != null and e.?.cause != null) {
        psReportOne(e.?.cause);
        _ = fprintf(stderrPtr(), "The above exception was the direct cause of the following exception.\n");
    }
    psReportOne(e);
}

// The last-resort handler's SystemExit rule (#603): an int value is the
// process status, a str value is written to stderr and the process exits
// 1, and no value exits 0.
fn psExitSystemExit() noreturn {
    const e = ps.ps_current;
    if (e != null and (e.?.flags & PS_EXC_FLAG_EXIT_STATUS) != 0) {
        ps_thread_join_nondaemon();
        exit(@intCast(e.?.exit_status));
    }
    if (e != null and (e.?.flags & PS_EXC_FLAG_EXIT_MSG) != 0) {
        if (e.?.message.len > 0) {
            _ = fwrite(e.?.message.data, 1, @intCast(e.?.message.len), stderrPtr());
        }
        _ = fputc('\n', stderrPtr());
        ps_thread_join_nondaemon();
        exit(1);
    }
    ps_thread_join_nondaemon();
    exit(0);
}

// Deliver ps.ps_current: unwind to the innermost handler, or report and exit.
pub fn ps_deliver() callconv(.c) noreturn {
    const buf = ps_try_top_buf();
    if (buf == null) {
        if (ps.ps_current != null and ps_exc_isa(ps.ps_current.?.code, PS_SYSTEMEXIT) != 0) {
            psExitSystemExit();
        }
        ps_report_current(null);
        ps_thread_join_nondaemon();
        exit(1);
    }
    ps_unwind(buf, PS_RAISED);
}

pub fn ps_exc_current() callconv(.c) ?*ps.PsExc {
    return ps.ps_current;
}

// End the thread's current exception: the handler that caught it completed,
// so the record is dead. The free recipe is the binding lane's
// (psBindDrop): the message buffer and the record itself. The payload and
// the args sequence stay behind - their ownership is the exception spike's
// later stage, and leaking them is the safe direction. The threadlocal
// clears first, so nothing downstream can observe the freed record through
// ps_exc_current.
fn ps_exc_release_current() callconv(.c) void {
    const e = ps.ps_current;
    if (e == null) {
        return;
    }
    ps.ps_current = null;
    if ((e.?.flags & PS_EXC_FLAG_SHARED) != 0) {
        return;
    }
    ps.free(e.?.message.data);
    ps.free(e);
}

pub fn ps_exc_restore(e: ?*ps.PsExc) callconv(.c) void {
    ps.ps_current = e;
}

pub fn ps_exc_make(code_in: i32, n_in: i64, data: ?[*]const u8) callconv(.c) *ps.PsExc {
    var code = code_in;
    var n = n_in;
    if (code == 0) {
        code = PS_RUNTIME;
    }
    if (n < 0) {
        n = 0;
    }
    var take: usize = @intCast(n);
    if (take > 255) {
        take = 255;
    }
    const e = ps_exc_new(code);
    if (take > 0 and data != null) {
        _ = ps.memcpy(e.message.data, data, take);
    }
    e.message.data.?[take] = 0;
    e.message.len = @intCast(take);
    // `raise SystemExit("bye") from cause` takes this path: a value was
    // given, so the uncaught handler prints it and exits 1.
    if (data != null and ps_exc_isa(e.code, PS_SYSTEMEXIT) != 0) {
        e.flags |= PS_EXC_FLAG_EXIT_MSG;
    }
    return e;
}

pub fn ps_exc_set_cause(e: ?*ps.PsExc, cause: ?*ps.PsExc) callconv(.c) void {
    if (e != null) {
        e.?.cause = cause;
    }
}

// ExceptionGroup: the payload is a copy of the sub-exception list - a flat
// array of PsExc* with the count in the first slot.
pub fn ps_exc_make_group(code: i32, mn: i64, mdata: ?[*]const u8, excs: ?*ps.PsSeq) callconv(.c) *ps.PsExc {
    const n: i64 = if (excs != null) excs.?.len else 0;
    if (n == 0) {
        const msg = "second argument (exceptions) must be a non-empty sequence";
        ps_raise_msg(ps.PS_VALUE, @intCast(msg.len), msg);
    }
    const e = ps_exc_make(code, mn, mdata);
    const slots: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(n + 1)) * @sizeOf(i64)) orelse ps.abort()));
    slots[0] = n;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        var cell: ?*anyopaque = null;
        ps_seq_get(excs, i, @ptrCast(&cell));
        slots[@intCast(i + 1)] = ps.ptrAsSlot(cell);
    }
    e.payload = slots;
    return e;
}

fn psExcStarGroupCode(items: [*]*ps.PsExc, n: i64) i32 {
    var base: i32 = 0;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        if (ps_exc_isa(items[@intCast(i)].code, PS_EXCEPTION) == 0) {
            base = 1;
        }
    }
    return if (base != 0) PS_BASEEXCEPTIONGROUP else PS_EXCEPTIONGROUP;
}

fn psExcGroupCopy(orig: *ps.PsExc, items: [*]*ps.PsExc, n: i64) *ps.PsExc {
    const code = psExcStarGroupCode(items, n);
    const copy = ps_exc_make(code, orig.message.len, orig.message.data);
    const slots: [*]i64 = @ptrCast(@alignCast(ps.malloc(@as(usize, @intCast(n + 1)) * @sizeOf(i64)) orelse ps.abort()));
    slots[0] = n;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        slots[@intCast(i + 1)] = ps.ptrAsSlot(items[@intCast(i)]);
    }
    copy.payload = slots;
    return copy;
}

fn psExcStarMatchAny(code: i32, codes: [*]const i32, ncodes: i64) bool {
    var i: i64 = 0;
    while (i < ncodes) : (i += 1) {
        if (ps_exc_isa(code, codes[@intCast(i)]) != 0) {
            return true;
        }
    }
    return false;
}

fn psExcStarSplitRec(e: *ps.PsExc, codes: [*]const i32, ncodes: i64, remainder: *?*ps.PsExc) ?*ps.PsExc {
    if (ps_exc_isa(e.code, PS_BASEEXCEPTIONGROUP) == 0) {
        if (psExcStarMatchAny(e.code, codes, ncodes)) {
            remainder.* = null;
            return e;
        }
        remainder.* = e;
        return null;
    }
    const slots: ?[*]i64 = @ptrCast(@alignCast(e.payload));
    const n: i64 = if (slots != null) slots.?[0] else 0;
    const cap: usize = @intCast(if (n > 0) n else 1);
    const mitems: [*]*ps.PsExc = @ptrCast(@alignCast(ps.malloc(cap * @sizeOf(*ps.PsExc)) orelse ps.abort()));
    const ritems: [*]*ps.PsExc = @ptrCast(@alignCast(ps.malloc(cap * @sizeOf(*ps.PsExc)) orelse ps.abort()));
    var nm: i64 = 0;
    var nr: i64 = 0;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        var child_rem: ?*ps.PsExc = null;
        const child: *ps.PsExc = ps.slotAsPtr(*ps.PsExc, slots.?[@intCast(i + 1)]);
        if (psExcStarSplitRec(child, codes, ncodes, &child_rem)) |child_match| {
            mitems[@intCast(nm)] = child_match;
            nm += 1;
        }
        if (child_rem != null) {
            ritems[@intCast(nr)] = child_rem.?;
            nr += 1;
        }
    }
    var matched: ?*ps.PsExc = null;
    if (nm > 0) {
        matched = psExcGroupCopy(e, mitems, nm);
    }
    remainder.* = null;
    if (nr > 0) {
        remainder.* = psExcGroupCopy(e, ritems, nr);
    }
    ps.free(@ptrCast(mitems));
    ps.free(@ptrCast(ritems));
    return matched;
}

pub fn ps_exc_star_split(e: ?*ps.PsExc, codes: ?[*]const i32, ncodes: i64, matched: *?*ps.PsExc, remainder: *?*ps.PsExc) callconv(.c) void {
    matched.* = null;
    remainder.* = null;
    if (e == null) {
        return;
    }
    var rem: ?*ps.PsExc = null;
    var m = psExcStarSplitRec(e.?, codes.?, ncodes, &rem);
    if (m != null and ps_exc_isa(m.?.code, PS_BASEEXCEPTIONGROUP) == 0) {
        // A bare exception matched whole: the binding wraps it in a fresh
        // one-item group with an empty message.
        var wrap_items: [1]*ps.PsExc = .{m.?};
        const wcode = psExcStarGroupCode(&wrap_items, 1);
        const wrap = ps_exc_make(wcode, 0, null);
        const slots: [*]i64 = @ptrCast(@alignCast(ps.malloc(2 * @sizeOf(i64)) orelse ps.abort()));
        slots[0] = 1;
        slots[1] = ps.ptrAsSlot(m.?);
        wrap.payload = slots;
        m = wrap;
    }
    matched.* = m;
    remainder.* = rem;
}

// `.exceptions` on a group reads the copied payload back as a fresh list
// of the same records. A non-group receiver raises AttributeError.
pub fn ps_exc_group_items(e: ?*ps.PsExc) callconv(.c) ?*ps.PsSeq {
    if (e == null or e.?.payload == null or ps_exc_isa(e.?.code, PS_BASEEXCEPTIONGROUP) == 0) {
        const ename: [*:0]const u8 = if (e != null) @ptrCast(e.?.name.data.?) else "Exception";
        var msg: [128]u8 = undefined;
        const len = ps.snprintf(&msg, 128, "'%s' object has no attribute 'exceptions'", ename);
        ps_raise_msg(PS_ATTRIBUTEERROR, len, &msg);
    }
    const slots: [*]i64 = @ptrCast(@alignCast(e.?.payload.?));
    const n = slots[0];
    const s = ps_seq_new(@sizeOf(?*anyopaque), n).?;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const base: [*]?*anyopaque = @ptrCast(@alignCast(s.data.?));
        base[@intCast(i)] = ps.slotAsPtr(*anyopaque, slots[@intCast(i + 1)]);
    }
    return s;
}

pub fn ps_exc_set_payload(e: ?*ps.PsExc, payload: ?*anyopaque) callconv(.c) void {
    if (e != null) {
        e.?.payload = payload;
    }
}

pub fn ps_exc_payload(e: ?*ps.PsExc) callconv(.c) ?*anyopaque {
    return if (e != null) e.?.payload else null;
}

pub fn ps_raise_exc(e_in: ?*ps.PsExc) callconv(.c) noreturn {
    var e = e_in;
    if (e == null) {
        e = ps_exc_new(PS_RUNTIME);
    }
    ps.ps_current = e;
    ps_deliver();
}

extern var ps_empty_backing: [16]u8;

inline fn psEmptyByte() [*]u8 {
    return @ptrCast(&ps_empty_backing[8]);
}

pub fn ps_exc_str(e: ?*ps.PsExc, out: *ps.PsBuf) callconv(.c) void {
    if (e == null) {
        out.len = 0;
        out.data = psEmptyByte();
        return;
    }
    const rec = e.?;
    if (ps_exc_isa(rec.code, PS_KEY) != 0 and rec.message.len > 0 and (rec.flags & PS_EXC_FLAG_PREQUOTED) == 0) {
        const quoted = psExcQuoted(&rec.message);
        out.* = quoted;
        return;
    }
    if (ps_exc_isa(rec.code, PS_BASEEXCEPTIONGROUP) != 0 and rec.payload != null) {
        // str(eg) is "msg (N sub-exceptions)", singular for exactly one.
        const slots: [*]i64 = @ptrCast(@alignCast(rec.payload.?));
        const n = slots[0];
        var num: [24]u8 = undefined;
        _ = ps.snprintf(&num, 24, "%lld", @as(c_longlong, n));
        const need: usize = @as(usize, @intCast(rec.message.len)) + ps.strlen(@ptrCast(&num)) + 32;
        const buf = ps.ps_str_backing(@intCast(need)) orelse ps.abort();
        const len = ps.snprintf(buf, need, "%s (%lld sub-exception%s)", rec.message.data, @as(c_longlong, n), if (n == 1) @as([*:0]const u8, "") else "s");
        out.data = buf;
        out.len = len;
        return;
    }
    ps_buf_copy(out, rec.message.data, rec.message.len);
}

pub fn ps_exc_class(e: ?*ps.PsExc, out: *ps.PsBuf) callconv(.c) void {
    if (e == null) {
        out.len = 0;
        out.data = psEmptyByte();
        return;
    }
    ps_buf_copy(out, e.?.name.data, e.?.name.len);
}

// CPython repr: Name('message') or Name() when raised without one.
pub fn ps_exc_repr(e: ?*ps.PsExc, out: *ps.PsBuf) callconv(.c) void {
    if (e == null) {
        out.len = 0;
        out.data = psEmptyByte();
        return;
    }
    const rec = e.?;
    const quoted: i64 = if (rec.message.len > 0) rec.message.len + 2 else 0;
    const n: i64 = rec.name.len + 2 + quoted;
    const q = ps.ps_str_backing(n) orelse ps.abort();
    var at: usize = 0;
    _ = ps.memcpy(q + at, rec.name.data, @intCast(rec.name.len));
    at += @intCast(rec.name.len);
    q[at] = '(';
    at += 1;
    if (quoted > 0) {
        q[at] = '\'';
        at += 1;
        _ = ps.memcpy(q + at, rec.message.data, @intCast(rec.message.len));
        at += @intCast(rec.message.len);
        q[at] = '\'';
        at += 1;
    }
    q[at] = ')';
    at += 1;
    q[at] = 0;
    out.len = @intCast(at);
    out.data = q;
}

pub fn ps_exc_isa_value(e: ?*ps.PsExc, wanted: i32) callconv(.c) i32 {
    return if (e != null) ps_exc_isa(e.?.code, wanted) else 0;
}

pub fn ps_exc_args(e: ?*ps.PsExc) callconv(.c) ?*ps.PsSeq {
    const has: i64 = if (e != null and e.?.message.len > 0) 1 else 0;
    const s = ps_seq_new(@sizeOf(ps.PsBuf), has) orelse ps.abort();
    if (has != 0) {
        var arg: ps.PsBuf = undefined;
        ps_buf_copy(&arg, e.?.message.data, e.?.message.len);
        ps_seq_set(s, 0, &arg);
    }
    return s;
}

pub fn ps_raise(code_in: i32) callconv(.c) noreturn {
    var code = code_in;
    if (code == 0) {
        code = PS_RUNTIME;
    }
    ps.ps_current = ps_exc_new(code);
    ps_deliver();
}

pub fn ps_raise_code(code_in: i32) callconv(.c) noreturn {
    var code = code_in;
    if (code == 0) {
        code = PS_RUNTIME;
    }
    ps.ps_current = ps_exc_new(code);
    ps_deliver();
}

pub fn ps_reraise() callconv(.c) noreturn {
    if (ps.ps_current == null) {
        ps.ps_current = ps_exc_new(PS_RUNTIME);
    }
    ps_deliver();
}

pub fn ps_exc_code() callconv(.c) i32 {
    return if (ps.ps_current != null) ps.ps_current.?.code else 0;
}

pub fn ps_exc_isa(raised: i32, wanted: i32) callconv(.c) i32 {
    var code = raised;
    // The chain is short, but a malformed table must not spin: the walk is
    // bounded by the code space.
    var guard: i32 = PS_USER_BASE + PS_USER_EXC_MAX + 1;
    while (code > 0 and guard > 0) {
        guard -= 1;
        if (code == wanted) {
            return 1;
        }
        // The reserved range sits above PS_USER_BASE, so this walk checks
        // it first.
        if (code >= PS_RESERVED_BASE) {
            if (code == PS_GENERATOR_EXIT) {
                code = PS_GENERATOREXIT;
            } else if (code == PS_CANCELLED) {
                code = PS_BASEEXCEPTION;
            } else {
                code = PS_EXCEPTION;
            }
            continue;
        }
        if (code >= PS_USER_BASE) {
            const index: i32 = code - PS_USER_BASE;
            if (index >= ps_user_exc_n) {
                return 0;
            }
            code = ps_user_exc[@intCast(index)].parent;
            continue;
        }
        if (code == PS_BASEEXCEPTIONGROUP and raised == PS_EXCEPTIONGROUP) {
            // ExceptionGroup is the one diamond in the builtin hierarchy:
            // its MRO runs ExceptionGroup, BaseExceptionGroup, Exception,
            // BaseException, so the walk takes the MRO turn here.
            code = PS_EXCEPTION;
            continue;
        }
        code = ps_exc_parent[@intCast(code)];
    }
    return 0;
}

// The synthetic exception layouts of stdmore.py's CLASS_FIELDS (#1896).
fn psExcSyntheticPayloadSize(name: [*:0]const u8) i32 {
    if (strcmp(name, "HTTPError") == 0) {
        return 64;
    }
    return 0;
}

pub fn ps_exc_register(code: i32, parent: i32, name: ?[*:0]const u8) callconv(.c) void {
    if (code < PS_USER_BASE or name == null) {
        return;
    }
    const index: i32 = code - PS_USER_BASE;
    if (index >= PS_USER_EXC_MAX) {
        return;
    }
    if (index >= ps_user_exc_n) {
        ps_user_exc_n = index + 1;
    }
    ps_user_exc[@intCast(index)].code = code;
    ps_user_exc[@intCast(index)].parent = parent;
    ps_user_exc[@intCast(index)].name = name;
    ps_user_exc[@intCast(index)].payload_size = psExcSyntheticPayloadSize(name.?);
}

pub fn ps_exc_code_by_name(name: ?[*:0]const u8) callconv(.c) i32 {
    var i: i32 = 0;
    while (i < ps_user_exc_n) : (i += 1) {
        if (ps_user_exc[@intCast(i)].name != null and strcmp(ps_user_exc[@intCast(i)].name.?, name.?) == 0) {
            return ps_user_exc[@intCast(i)].code;
        }
    }
    return 0;
}

// errno names the OSError subclass CPython raises for it, exactly as the
// exception hierarchy table does.
fn psOsErrorCode(err: c_int) i32 {
    const E = std.c.E;
    const errno: E = @enumFromInt(err);
    return switch (errno) {
        .NOENT => PS_FILENOTFOUNDERROR,
        .EXIST => PS_FILEEXISTSERROR,
        .ISDIR => PS_ISADIRECTORYERROR,
        .NOTDIR => PS_NOTADIRECTORYERROR,
        .ACCES, .PERM => PS_PERMISSIONERROR,
        .INTR => PS_INTERRUPTEDERROR,
        .PIPE => PS_BROKENPIPEERROR,
        .CONNREFUSED => PS_CONNECTIONREFUSEDERROR,
        .CONNRESET => PS_CONNECTIONRESETERROR,
        .CONNABORTED => PS_CONNECTIONABORTEDERROR,
        .TIMEDOUT => PS_TIMEOUTERROR,
        .SRCH => PS_PROCESSLOOKUPERROR,
        .CHILD => PS_CHILDPROCESSERROR,
        else => PS_OSERROR,
    };
}

// The OSError raise of a failed syscall: `[Errno N] strerror` plus
// `: 'path'` when the operation named a file.
pub fn ps_raise_os_path(err: c_int, n: i64, path: ?[*]const u8) callconv(.c) noreturn {
    var msg: [240]u8 = undefined;
    if (path != null) {
        _ = ps.snprintf(&msg, 240, "[Errno %d] %s: '%.*s'", err, strerror(err), @as(c_int, @intCast(n)), path);
    } else {
        _ = ps.snprintf(&msg, 240, "[Errno %d] %s", err, strerror(err));
    }
    ps_raise_cstr(psOsErrorCode(err), @ptrCast(&msg));
}

pub fn ps_raise_os_connect(err: c_int, n: i64, host: ?[*]const u8, port: i64) callconv(.c) noreturn {
    var msg: [240]u8 = undefined;
    _ = ps.snprintf(&msg, 240, "[Errno %d] Connect call failed ('%.*s', %d)", err, @as(c_int, @intCast(n)), host, @as(c_int, @intCast(port)));
    ps_raise_cstr(psOsErrorCode(err), @ptrCast(&msg));
}

pub fn ps_raise_os_path2(err: c_int, an: i64, a: ?[*]const u8, bn: i64, b: ?[*]const u8) callconv(.c) noreturn {
    var msg: [240]u8 = undefined;
    _ = ps.snprintf(&msg, 240, "[Errno %d] %s: '%.*s' -> '%.*s'", err, strerror(err), @as(c_int, @intCast(an)), a, @as(c_int, @intCast(bn)), b);
    ps_raise_cstr(psOsErrorCode(err), @ptrCast(&msg));
}

// The construction half of ps_raise_cstr, exposed so a raise site that
// knows exception fields can fill the payload before delivering (#1896).
pub fn ps_exc_make_cstr(code_in: i32, msg: ?[*:0]const u8) callconv(.c) *ps.PsExc {
    const code = if (code_in == 0) PS_RUNTIME else code_in;
    const e = ps_exc_new(code);
    _ = ps.snprintf(e.message.data, 256, "%s", msg);
    e.message.len = @intCast(ps.strlen(@ptrCast(e.message.data.?)));
    return e;
}

pub fn ps_raise_cstr(code: i32, msg: ?[*:0]const u8) callconv(.c) noreturn {
    ps.ps_current = ps_exc_make_cstr(code, msg);
    ps_deliver();
}

// --emit binding: the record a raise left at the C ABI edge, waiting for
// the host to translate it. Per thread, like ps.ps_current and the jump stack.
threadlocal var ps_bind_parked: ?*ps.PsExc = null;

fn psBindDrop() void {
    const e = ps_bind_parked;
    if (e == null) {
        return;
    }
    ps_bind_parked = null;
    ps.free(e.?.message.data);
    ps.free(e);
}

pub fn ps_bind_guard(fnptr: *const fn (?*anyopaque) callconv(.c) i32, env: ?*anyopaque) callconv(.c) i32 {
    var status: i32 = 0;
    var e: ?*ps.PsExc = null;
    // A record the host never picked up belongs to a call that ran outside
    // the generated wrapper; it must not fail this one.
    psBindDrop();
    if (ps_exc_catch(fnptr, env, &status, &e) != 0) {
        ps_bind_parked = e;
        // The frame that handled the raise is gone with the call, so the
        // thread is not inside an exception any more.
        ps.ps_current = null;
        return 1;
    }
    return 0;
}

pub fn ps_bind_pending() callconv(.c) i32 {
    return @intFromBool(ps_bind_parked != null);
}

pub fn ps_bind_name() callconv(.c) ?[*]u8 {
    return if (ps_bind_parked != null) ps_bind_parked.?.name.data else null;
}

pub fn ps_bind_message() callconv(.c) ?[*]u8 {
    return if (ps_bind_parked != null) ps_bind_parked.?.message.data else null;
}

pub fn ps_bind_clear() callconv(.c) void {
    psBindDrop();
}

pub fn ps_raise_msg(code_in: i32, n_in: i64, data: ?[*]const u8) callconv(.c) noreturn {
    var n = n_in;
    if (n < 0) {
        n = 0;
    }
    var take: usize = @intCast(n);
    if (take > 255) {
        take = 255;
    }
    const e = ps_exc_new(if (code_in == 0) PS_RUNTIME else code_in);
    if (take > 0 and data != null) {
        _ = ps.memcpy(e.message.data, data, take);
    }
    e.message.data.?[take] = 0;
    e.message.len = @intCast(take);
    if (ps_exc_isa(e.code, PS_SYSTEMEXIT) != 0) {
        e.flags |= PS_EXC_FLAG_EXIT_MSG;
    }
    ps.ps_current = e;
    ps_deliver();
}

// `raise SystemExit(<int>)` (#603): the record keeps the value as its
// message and as the status the uncaught handler exits with.
pub fn ps_raise_system_exit(code_in: i32, status: i64) callconv(.c) noreturn {
    const e = ps_exc_new(if (code_in == 0) PS_SYSTEMEXIT else code_in);
    _ = ps.snprintf(e.message.data, 256, "%lld", @as(c_longlong, status));
    e.message.len = @intCast(ps.strlen(@ptrCast(e.message.data.?)));
    e.flags |= PS_EXC_FLAG_EXIT_STATUS;
    e.exit_status = status;
    ps.ps_current = e;
    ps_deliver();
}

// CPython's ZeroDivisionError message names the operation up to 3.13;
// 3.14 unified them all into "division by zero".
pub fn ps_raise_zdi(variant: i32) callconv(.c) noreturn {
    var msg: ?[*:0]const u8 = null;
    switch (variant) {
        1 => msg = "integer division or modulo by zero",
        2 => msg = "integer modulo by zero",
        3 => msg = "float division by zero",
        4 => msg = "float floor division by zero",
        5 => msg = "float modulo",
        6 => msg = "0.0 cannot be raised to a negative power",
        7 => msg = "division by zero",
        8 => msg = "zero to a negative power",
        else => {},
    }
    if (msg != null) {
        ps_raise_cstr(PS_ZERO_DIV, msg);
    }
    ps_raise_code(PS_ZERO_DIV);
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
    @export(&ps_exc_new, .{ .name = "ps_exc_new", .visibility = .hidden });
    @export(&ps_report_quoted, .{ .name = "ps_report_quoted", .visibility = .hidden });
    @export(&ps_repr_quoted, .{ .name = "ps_repr_quoted", .visibility = .hidden });
    @export(&ps_report_current, .{ .name = "ps_report_current", .visibility = .hidden });
    @export(&ps_deliver, .{ .name = "ps_deliver", .visibility = .hidden });
    @export(&ps_exc_current, .{ .name = "ps_exc_current", .visibility = .hidden });
    @export(&ps_exc_release_current, .{ .name = "ps_exc_release_current", .visibility = .hidden });
    @export(&ps_exc_restore, .{ .name = "ps_exc_restore", .visibility = .hidden });
    @export(&ps_exc_make, .{ .name = "ps_exc_make", .visibility = .hidden });
    @export(&ps_exc_set_cause, .{ .name = "ps_exc_set_cause", .visibility = .hidden });
    @export(&ps_exc_make_group, .{ .name = "ps_exc_make_group", .visibility = .hidden });
    @export(&ps_exc_star_split, .{ .name = "ps_exc_star_split", .visibility = .hidden });
    @export(&ps_exc_group_items, .{ .name = "ps_exc_group_items", .visibility = .hidden });
    @export(&ps_exc_set_payload, .{ .name = "ps_exc_set_payload", .visibility = .hidden });
    @export(&ps_exc_payload, .{ .name = "ps_exc_payload", .visibility = .hidden });
    @export(&ps_raise_exc, .{ .name = "ps_raise_exc", .visibility = .hidden });
    @export(&ps_exc_str, .{ .name = "ps_exc_str", .visibility = .hidden });
    @export(&ps_exc_class, .{ .name = "ps_exc_class", .visibility = .hidden });
    @export(&ps_exc_repr, .{ .name = "ps_exc_repr", .visibility = .hidden });
    @export(&ps_exc_isa_value, .{ .name = "ps_exc_isa_value", .visibility = .hidden });
    @export(&ps_exc_args, .{ .name = "ps_exc_args", .visibility = .hidden });
    @export(&ps_raise, .{ .name = "ps_raise", .visibility = .hidden });
    @export(&ps_raise_code, .{ .name = "ps_raise_code", .visibility = .hidden });
    @export(&ps_reraise, .{ .name = "ps_reraise", .visibility = .hidden });
    @export(&ps_exc_code, .{ .name = "ps_exc_code", .visibility = .hidden });
    @export(&ps_exc_isa, .{ .name = "ps_exc_isa", .visibility = .hidden });
    @export(&ps_exc_register, .{ .name = "ps_exc_register", .visibility = .hidden });
    @export(&ps_exc_code_by_name, .{ .name = "ps_exc_code_by_name", .visibility = .hidden });
    @export(&ps_raise_os_path, .{ .name = "ps_raise_os_path", .visibility = .hidden });
    @export(&ps_raise_os_connect, .{ .name = "ps_raise_os_connect", .visibility = .hidden });
    @export(&ps_raise_os_path2, .{ .name = "ps_raise_os_path2", .visibility = .hidden });
    @export(&ps_exc_make_cstr, .{ .name = "ps_exc_make_cstr", .visibility = .hidden });
    @export(&ps_raise_cstr, .{ .name = "ps_raise_cstr", .visibility = .hidden });
    @export(&ps_bind_guard, .{ .name = "ps_bind_guard", .visibility = .hidden });
    // ps_bind_pending is part of the documented embed surface (#2368) - default visibility.
    @export(&ps_bind_pending, .{ .name = "ps_bind_pending" });
    // ps_bind_name is part of the documented embed surface (#2368) - default visibility.
    @export(&ps_bind_name, .{ .name = "ps_bind_name" });
    // ps_bind_message is part of the documented embed surface (#2368) - default visibility.
    @export(&ps_bind_message, .{ .name = "ps_bind_message" });
    // ps_bind_clear is part of the documented embed surface (#2368) - default visibility.
    @export(&ps_bind_clear, .{ .name = "ps_bind_clear" });
    @export(&ps_raise_msg, .{ .name = "ps_raise_msg", .visibility = .hidden });
    @export(&ps_raise_system_exit, .{ .name = "ps_raise_system_exit", .visibility = .hidden });
    @export(&ps_raise_zdi, .{ .name = "ps_raise_zdi", .visibility = .hidden });
}
