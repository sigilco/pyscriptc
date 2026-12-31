/* Shared layout for the runtime linked beside emitted LLVM.

%ps.str is { i64, ptr, i64, i32 }: byte length, data pointer, code-point count,
flags (bit 0 ASCII). Until the str model lands (epic #472) the count is filled
with the byte count and the flag stays 0. PsBuf must stay 16 bytes. PsSeq keeps
len, elem, and data in that order; cap is appended so existing stores still line
up.
*/

#ifndef PYSCRIPTC_PS_RT_H
#define PYSCRIPTC_PS_RT_H

#include <stdint.h>
#include "ps_compat.h"

/* Builtin exception codes. The full hierarchy lives here (E2 M2): a parent
   always has a smaller code than its children, so ps_exc_isa walks the parent
   table towards zero. User classes register at PS_USER_BASE and up through
   ps_exc_register. The short legacy names below the table are the codes the
   runtime C files already raise under; they are aliases, not extra codes. */
enum {
    PS_BASEEXCEPTION = 1,
    PS_BASEEXCEPTIONGROUP = 2,
    PS_EXCEPTIONGROUP = 3,
    PS_GENERATOREXIT = 4,
    PS_KEYBOARDINTERRUPT = 5,
    PS_SYSTEMEXIT = 6,
    PS_EXCEPTION = 7,
    PS_ARITHMETICERROR = 8,
    PS_FLOATINGPOINTERROR = 9,
    PS_OVERFLOWERROR = 10,
    PS_ZERODIVISIONERROR = 11,
    PS_ASSERTIONERROR = 12,
    PS_ATTRIBUTEERROR = 13,
    PS_BUFFERERROR = 14,
    PS_EOFERROR = 15,
    PS_IMPORTERROR = 16,
    PS_MODULENOTFOUNDERROR = 17,
    PS_LOOKUPERROR = 18,
    PS_INDEXERROR = 19,
    PS_KEYERROR = 20,
    PS_MEMORYERROR = 21,
    PS_NAMEERROR = 22,
    PS_UNBOUNDLOCALERROR = 23,
    PS_OSERROR = 24,
    PS_BLOCKINGIOERROR = 25,
    PS_CHILDPROCESSERROR = 26,
    PS_CONNECTIONERROR = 27,
    PS_BROKENPIPEERROR = 28,
    PS_CONNECTIONABORTEDERROR = 29,
    PS_CONNECTIONREFUSEDERROR = 30,
    PS_CONNECTIONRESETERROR = 31,
    PS_FILEEXISTSERROR = 32,
    PS_FILENOTFOUNDERROR = 33,
    PS_INTERRUPTEDERROR = 34,
    PS_ISADIRECTORYERROR = 35,
    PS_NOTADIRECTORYERROR = 36,
    PS_PERMISSIONERROR = 37,
    PS_PROCESSLOOKUPERROR = 38,
    PS_TIMEOUTERROR = 39,
    PS_REFERENCEERROR = 40,
    PS_RUNTIMEERROR = 41,
    PS_NOTIMPLEMENTEDERROR = 42,
    PS_RECURSIONERROR = 43,
    PS_STOPASYNCITERATION = 44,
    PS_STOPITERATION = 45,
    PS_SYNTAXERROR = 46,
    PS_INDENTATIONERROR = 47,
    PS_TABERROR = 48,
    PS_SYSTEMERROR = 49,
    PS_TYPEERROR = 50,
    PS_VALUEERROR = 51,
    PS_UNICODEERROR = 52,
    PS_UNICODEDECODEERROR = 53,
    PS_UNICODEENCODEERROR = 54,
    PS_UNICODETRANSLATEERROR = 55,
    PS_WARNING = 56,
    PS_BYTESWARNING = 57,
    PS_DEPRECATIONWARNING = 58,
    PS_ENCODINGWARNING = 59,
    PS_FUTUREWARNING = 60,
    PS_IMPORTWARNING = 61,
    PS_PENDINGDEPRECATIONWARNING = 62,
    PS_RESOURCEWARNING = 63,
    PS_RUNTIMEWARNING = 64,
    PS_SYNTAXWARNING = 65,
    PS_UNICODEWARNING = 66,
    PS_USERWARNING = 67,
    PS_USER_BASE = 256
};

/* Legacy short names kept for the existing raise sites in the runtime files.
   Aliases only: they must keep resolving to the same class as the full name. */
enum {
    PS_VALUE = PS_VALUEERROR,
    PS_INDEX = PS_INDEXERROR,
    PS_KEY = PS_KEYERROR,
    PS_OVERFLOW = PS_OVERFLOWERROR,
    PS_ZERO_DIV = PS_ZERODIVISIONERROR,
    PS_RUNTIME = PS_RUNTIMEERROR,
    PS_STOP = PS_STOPITERATION,
    PS_FILE_NOT_FOUND = PS_FILENOTFOUNDERROR,
    PS_TYPE = PS_TYPEERROR,
    PS_ATTR = PS_ATTRIBUTEERROR,
    PS_UNICODEDECODE = PS_UNICODEDECODEERROR,
    PS_UNICODEENCODE = PS_UNICODEENCODEERROR
};

/* Reserved codes for the coroutine exceptions and the queue exceptions.
They sit at the top of the i32 code space so PS_USER_BASE (and every user
exception number) stays put. User class codes count up from PS_USER_BASE and
can never reach this range. Mirrored in builtins.RESERVED_EXCEPTIONS. */
enum {
    PS_RESERVED_BASE = 0x7FFFFFF0,
    PS_GENERATOR_EXIT = 0x7FFFFFF0,
    PS_STOP_ASYNC = 0x7FFFFFF1,
    PS_CANCELLED = 0x7FFFFFF2,
    PS_TIMEOUT = 0x7FFFFFF3,
    PS_QUEUE_EMPTY = 0x7FFFFFF4,
    PS_QUEUE_FULL = 0x7FFFFFF5,
    PS_CONCURRENT_CANCELLED = 0x7FFFFFF6
};

/* longjmp payload once an exception is pending; the class code lives on the
PsExc record, not on the wire. */
enum { PS_RAISED = -1 };

enum {
    PS_JSON_INT = 1,
    PS_JSON_BOOL = 2,
    PS_JSON_STR = 3,
    PS_JSON_LIST = 4,
    PS_JSON_DICT = 5,
    PS_JSON_FLOAT = 6,
    PS_JSON_OPT = 7,
    PS_JSON_DYN = 8
};

/* The str payload crosses the ABI as { i64, ptr, i64, i32 } (byte length,
   data, code-point count, flags) since IR version 2. Every runtime builder
   writes the 16-byte PsBuf prefix through the out pointer; the emitter
   zero-fills the count and flags before the call, so the fields are
   conservative (wrong, not garbage) until the str model lands (epic
   #472). PsBuf must stay 16 bytes: it is the bytes carrier and the prefix
   of the str payload. */
typedef struct PsBuf {
    int64_t len;
    char *data;
} PsBuf;

/* The tagged dynamic value (issue #1226): the sum of the lowered shapes.
   The tag names the arm; the payload sits at a fixed offset, so reading an
   arm is a load, never a switch. The arms are the ones the JSON codec
   produces and the ones a program can build: None, bool, int, float, str,
   list and dict. A user class is not an arm, so `isinstance(v, SomeClass)`
   on a dynamic value stays fenced. */
enum {
    PS_DYN_NONE = 0,
    PS_DYN_BOOL = 1,
    PS_DYN_INT = 2,
    PS_DYN_FLOAT = 3,
    PS_DYN_STR = 4,
    PS_DYN_LIST = 5,
    PS_DYN_DICT = 6
};

/* The dynamic value's cell. The tag and the pad keep the payload 8-aligned;
   the int, bool and float payloads share the `i` word (the float rides its
   IEEE bits), the str payload is the 16-byte PsBuf prefix, and the list and
   dict payloads are the heap pointers the runtime already owns. The cell is
   a heap object: the runtime has no refcounts and no GC, so it lives until
   the process dies like every other sequence and map. */
typedef struct PsDyn {
    uint64_t rc; /* the refcount word; see PsSeq */
    int32_t tag;
    int32_t pad;
    int64_t i;
    PsBuf b;
    void *p;
} PsDyn;

/* The closed tagged union cell. Its tag is the union arm index assigned by
   the compiler; unlike PsDyn it carries no global dynamic-shape tag, so one
   union's arm zero cannot be mistaken for another union's arm zero. The
   payload words mirror PsDyn because the same three shapes cover the lowered
   types: scalar word, buffer prefix, or rc-first object pointer. */
typedef struct PsUnion {
    uint64_t rc;
    int32_t tag;
    int32_t shape;
    int64_t i;
    PsBuf b;
    void *p;
} PsUnion;

PsUnion *ps_union_new_none(int64_t tag);
PsUnion *ps_union_new_bool(int64_t tag, int64_t b);
PsUnion *ps_union_new_int(int64_t tag, int64_t i);
PsUnion *ps_union_new_float(int64_t tag, double f);
PsUnion *ps_union_new_str(int64_t tag, int64_t len, char *data);
PsUnion *ps_union_new_bytes(int64_t tag, int64_t len, char *data);
PsUnion *ps_union_new_ptr(int64_t tag, void *obj);
int ps_union_is(const PsUnion *v, int64_t tag);
int ps_obj_layout_is(const void *obj, int64_t layout);
int ps_union_obj_layout_is(const PsUnion *v, int64_t layout);
int ps_union_scalar_is(const PsUnion *v, int64_t scalar);
int ps_union_bool(const PsUnion *v);
int64_t ps_union_int(const PsUnion *v);
double ps_union_float(const PsUnion *v);
void *ps_union_ptr(const PsUnion *v);
void ps_union_get_buf(const PsUnion *v, PsBuf *out);

/* The constructors marshal like every other runtime call: an int rides
   i64, a float its double bits, a str the (len, ptr) pair, a list or a
   dict its heap pointer. */
void ps_html_unescape(int64_t len, const char *data, PsBuf *out);

PsDyn *ps_dyn_new_none(void);
PsDyn *ps_dyn_new_bool(int64_t b);
PsDyn *ps_dyn_new_int(int64_t i);
PsDyn *ps_dyn_new_float(double f);
PsDyn *ps_dyn_new_str(int64_t len, char *data);
PsDyn *ps_dyn_new_list(void *seq);
PsDyn *ps_dyn_new_dict(void *map);
/* The type test: 1 when the cell holds the named arm. `PS_DYN_INT` also
   matches a bool cell, because CPython's bool is a subclass of int. */
int ps_dyn_is(const PsDyn *v, int32_t kind);
/* The arm projections. Each reads the payload of a cell whose arm the test
   already proved. */
int64_t ps_dyn_int(const PsDyn *v);
double ps_dyn_float(const PsDyn *v);
int64_t ps_dyn_bool(const PsDyn *v);
PsBuf ps_dyn_str(const PsDyn *v);
void *ps_dyn_list(const PsDyn *v);
void *ps_dyn_dict(const PsDyn *v);
/* The narrowed read of the str arm (issue #1280): the cell carries the
   16-byte PsBuf prefix, the compiler's `str` value wants the four-field
   header (byte length, data pointer, code-point count, flags), so the
   projection fills the count and the flag from the bytes. */
void ps_dyn_get_str(const PsDyn *v, int64_t *nbytes, char **data, int64_t *nchars, int32_t *flags);
int ps_dyn_eq(const PsDyn *a, const PsDyn *b);
/* The truthiness of a dynamic value, CPython's rule per arm. */
int64_t ps_dyn_len(const PsDyn *v);
int ps_dyn_truth(const PsDyn *v);
/* The map cell helpers: a dynamic value crosses a map slot as a pointer to
   its cell, so the slot copy is a pointer copy. */
void ps_dyn_store(void *slot, const PsDyn *v);
void ps_dyn_load(void *out, const PsDyn *v);
/* The repr of a dynamic value: CPython's repr of the arm (the str arm in
   quotes, the dict arm as a str-keyed map, the list arm as a sequence). */
void ps_dyn_repr(const PsDyn *v, PsBuf *out);
/* The `str()` form print lowers to: the str arm's text, every other arm's
   repr (str of a container is its repr in CPython). */
void ps_dyn_str_form(const PsDyn *v, PsBuf *out);


typedef struct PsSeq {
    /* The refcount word (arc-port-design.md section 1): count in bits
       0-31, layout id in bits 32-61, frozen at 62, program-lifetime at
       63. First member of every heap object. Stage 1 writes it and
       nothing reads it back; stage 2's insertion pass consumes it. */
    uint64_t rc;
    int64_t len;
    int64_t elem;
    void *data;
    int64_t cap;
    /* The membership index (#382). A set is a sequence whose `in` test was
       a linear scan, so `s.add` was O(n) and a build of n members was
       O(n^2). The index is built on demand once the sequence is long
       enough to pay for it, and it is dropped by any mutation that moves
       the cells around. The slots hold the cell position plus one; the
       hashes cache the hash of every indexed cell, so a lookup does not
       re-hash a string. */
    int32_t *idx_slots;
    int32_t idx_mask;
    int64_t idx_count; /* slots in use */
    int64_t *idx_hashes;
    int32_t idx_kind; /* 1 int, 2 str; 0 when there is no index */
    /* Stage 3's teardown tag: what one cell carries, so the teardown walk
       knows whether members need releasing and how. 0 inline scalar (no
       member memory), 1 a str/bytes PsBuf cell (release the backing), 2
       an object pointer (release the object recursively). The compiler
       sets it from the static element type at construction; the zero
       default is the leak-safe direction - a missing tag leaks members
       rather than releasing memory it misreads. */
    int32_t cell_kind;
} PsSeq;

typedef struct PsMap {
    uint64_t rc; /* the refcount word; see PsSeq */
    int64_t len; /* live keys */
    int64_t cap; /* dense rows the keys and vals arrays hold */
    int32_t key_kind;
    int32_t val_kind; /* 0 no-walk, 1 buf cells, 2 object shells - the teardown
                         walk key, set at construction from the static val type;
                         untagged legacy construction leaves 0, the leak-safe
                         default. */
    int64_t key_size;
    int64_t val_size;
    void *keys;
    void *vals;
    /* The open-addressing index (#382). The dense arrays above stay the
       source of truth for the iteration order (divergence 6: dict and set
       iteration is insertion order), and a row is never moved: a delete
       leaves the row in place and marks it dead, so the survivors keep
       their order and the delete stays O(1) amortized.

       slots is the probe table: a slot holds the dense row plus one, zero
       is an empty slot and -1 is a tombstone left by a delete. The table is
       a power of two with two slots per dense row, so it is never more than
       half full and a probe always ends on an empty slot.

       hashes caches the hash of every dense row (PS_DEAD_HASH marks a dead
       row), so a rebuild never re-hashes a string and a lookup compares the
       cached hash before the key bytes.

       order holds the live rows in insertion order. A delete leaves a hole
       in it, so it is rebuilt on demand; an insert appends to it. */
    int32_t *slots;
    int32_t slot_mask;
    int64_t slot_count;
    int64_t tombs; /* tombstones in the probe table */
    int64_t *hashes;
    int32_t *order; /* live rows in insertion order */
    int64_t order_len;
    int32_t order_dirty;
    /* Per dense row: the row's position in order[] while the cache is in
       sync. Only read when order_dirty is clear, so a stale entry on a
       dead row is never consulted. */
    int32_t *orderpos;
    int64_t rows; /* dense rows written so far; len is the live subset */
} PsMap;

typedef struct PsType {
    int32_t kind;
    int32_t child;
} PsType;

/* The typed-parse model table (issue #1666): one record per dataclass
   field, emitted by the compiler next to the model's json.loads call. The
   layout is the LLVM `{ ptr, i64, i32, i32, i64, i32, i32 }` constant the
   emitter writes: field name and length, the scalar PS_JSON kind, the
   byte offset inside the class struct, the default value's bits for the
   numeric kinds, and whether the default applies. */
typedef struct PsJsonField {
    const char *name;
    int64_t len;
    int32_t kind;
    int32_t off;
    int64_t defbits;
    int32_t hasdef; /* 0: required, 1: defbits is the value, 2: the None default */
    int32_t isopt; /* the slot is a pointer to the { tag, payload } opt cell */
    /* kind bit 4 (0x10) marks a list-of-scalar field: the slot carries the
       PsSeq pointer and the elements parse with the scalar kind in the low
       bits. hasdef 3 is the empty-container default of a
       field(default_factory=list) member. kind bit 5 (0x20) marks a nested
       model field: defbits is the child model descriptor pointer (the
       PsJsonModel below) and the slot carries the child struct pointer.
       kind bit 6 (0x40) marks a list-of-model field and bit 7 (0x80) a
       discriminated-union field: defbits is the union descriptor and the
       slot carries the tagged union cell pointer. */
} PsJsonField;

/* The nested-model descriptor a model field's defbits points at: the child
   table, its field count and the child struct's byte size, all compile-time
   constants the emitter writes next to the tables. The layout is the LLVM
   `{ ptr, i32, i32, i64 }` constant. */
typedef struct PsJsonModel {
    const PsJsonField *fields;
    int32_t nfields;
    int32_t pad;
    int64_t size;
} PsJsonModel;

/* The discriminated-union descriptor a union field's defbits points at
   (issue #1677 slice 2): the discriminator key and one record per arm -
   the arm's literal tag text and its model descriptor. The layouts are the
   LLVM constants the emitter writes next to the tables: an arm is
   `{ ptr, i64, ptr }` and the union `{ ptr, i64, i32, ptr }`. */
typedef struct PsJsonUnionArm {
    const char *lit;
    int64_t litlen;
    const PsJsonModel *model;
} PsJsonUnionArm;

typedef struct PsJsonUnion {
    const char *dkey;
    int64_t dkeylen;
    int32_t narms;
    const PsJsonUnionArm *arms;
} PsJsonUnion;

void ps_json_dumps_model(const PsJsonModel *model, char *obj, int32_t flags, PsBuf *out);

/* Parse a json object directly into a freshly allocated class struct
   (issue #1666): no dynval tree and no intermediate map is built; each
   key dispatches against the compile-time field table and the value
   parses type-directed into the struct slot. `size` is the class struct's
   byte size, `out` receives the object pointer. Extra keys are skipped
   with a generic value walk; a missing required field fails the parse. */
void ps_json_loads_model(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size, void *out);
void ps_json_loads_model_list(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size, void *out);
void ps_json_loads_model_list_bytes(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size,
                                    void *out);
void ps_json_dumps_model_list(const PsJsonModel *model, char *seqptr, int32_t flags, PsBuf *out);
void ps_json_loads_model_bytes(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size, void *out);

/* The JSON codec over a dynamic value (issue #1267): the parser assigns the
   arm instead of checking one, and the writer walks the tagged tree. The
   loads entry writes the cell pointer through `out`; the dumps entry writes
   the JSON text through `out`. */
void ps_json_loads_dyn(int64_t n, char *p, void *out);
void ps_json_dumps_dyn(const PsDyn *v, PsBuf *out);
void ps_json_dumps_dyn_opts(const PsDyn *v, int32_t flags, PsBuf *out);
/* The repr of a `dict[str, object]`: the map's values are the tagged cells
   the map holds, so the walk is the dynamic one. */
void ps_dyn_map_repr(const PsMap *m, PsBuf *out);
void *ps_dyn_copy_seq(void *seq, int64_t elemkind, int64_t stride);
void *ps_dyn_copy_map(void *map, int64_t valkind, int64_t val_stride);
/* The repr of a `list[object]`: the same walk over the sequence's cells. */
void ps_dyn_seq_repr(const PsSeq *s, PsBuf *out);

/* The open-file handle is private to ps_io.c. tempfile.NamedTemporaryFile
   lives in ps_osmore.c and wraps an mkstemp fd in one of these. */
typedef struct PsIO PsIO;
PsIO *ps_io_take_fd(int fd, const char *path, int64_t mode, int64_t keep);
PsIO *ps_temp_named(int64_t mode, int64_t keep);
PsIO *ps_io_bytes(int64_t n, const char *s);
PsIO *ps_io_open(int64_t n, const char *path, int64_t mode);
PsIO *ps_io_open_enc(int64_t n, const char *path, int64_t mode, int64_t enc, int64_t err);

/* ps_perm.c: the compile-time permission policy (issue #1686 layer 1). Each
   check is a no-op when its dimension carries no rule, so a policy-free
   artifact runs the checks at the cost of one parsed-flag read. */
void ps_perm_check_read(int64_t n, const char *path);
void ps_perm_check_write(int64_t n, const char *path);
void ps_perm_check_net(int64_t n, const char *host, int64_t port);
void ps_perm_check_exec(void);
int64_t ps_perm_manifest_present(void);
/* The std streams as handle values (sys.stdout/sys.stderr/sys.stdin): the
   wrapper is fresh per read, writes land on the one shared FILE. */
PsIO *ps_io_stdout(void);
PsIO *ps_io_stderr(void);
PsIO *ps_io_stdin(void);
void ps_io_read(PsIO *io, PsBuf *out);
/* `read(n)`: at most n items from the current position (code points on a
   text handle, bytes on a binary one), short at EOF. */
void ps_io_read_n(PsIO *io, int64_t n, PsBuf *out);
int64_t ps_io_write(PsIO *io, int64_t n, const char *s);
/* tempfile.mkstemp: the (fd, path) pair the lowering unpacks into the
   synthetic (int, str) tuple. The fd rides the int slot; the path rides
   the 16-byte PsBuf prefix a str field stores. */
void ps_temp_mkstemp(int64_t *fd, PsBuf *path);

/* ps_path.c: abspath normalization, shared with the tempfile tempdir pick. */
void ps_path_abs(int64_t n, const char *s, PsBuf *out);

typedef struct PsArg {
    int32_t kind;
    int32_t pad;
    int64_t i;
    double f;
    PsBuf b;
} PsArg;

typedef struct PsGrow {
    char *data;
    int64_t len;
    int64_t cap;
} PsGrow;

/* Raised exception. name and message are borrowed storage: name points at the
static class-name table, message at a 256-byte owned buffer like the old
ps_msg channel. cause links `raise ... from`; args is built lazily by
ps_exc_args from message (E3 stores real ctor args). exit_status carries the
`raise SystemExit(<int>)` value the uncaught handler exits with.

payload points at the instance record of a user exception class: the raise
site builds the class instance (running the user's `__init__`), so the
custom fields ride the exception (issue #448, divergence 9). The runtime
never dereferences it: the emitter knows the class layout statically and
reads the fields by offset. It is NULL for every builtin exception. */
typedef struct PsExc {
    int32_t code;
    int32_t flags;
    PsBuf name;
    PsBuf message;
    struct PsExc *cause;
    PsSeq *args;
    void *payload;
    int64_t exit_status;
} PsExc;

/* The message is already a repr (a KeyError's missing key, say), so the
report must not quote it a second time. */
#define PS_EXC_FLAG_PREQUOTED 1
/* `raise SystemExit(3)`: exit_status is the process status. */
#define PS_EXC_FLAG_EXIT_STATUS 2
/* `raise SystemExit("bye")`: message is printed to stderr, exit 1. */
#define PS_EXC_FLAG_EXIT_MSG 4
/* The record is owned by a container such as a concurrent future as well as
   by the thread that currently raised it. Handler cleanup clears the thread
   state but must not free the shared record. */
#define PS_EXC_FLAG_SHARED 8

extern char ps_empty_backing[16];
/* The byte answers through the backing array so the empty string is an
   immortal object the counting pair no-ops on. */
#define ps_empty_byte (ps_empty_backing[8])
void ps_rt_str_retain(char *data);
void ps_rt_str_release(char *data);

__attribute__((noreturn)) void ps_raise_cstr(int32_t code, const char *msg);
PsExc *ps_exc_make_cstr(int32_t code, const char *msg);
__attribute__((noreturn)) void ps_raise_os_path(int err, int64_t n, const char *path);
__attribute__((noreturn)) void ps_raise_os_path2(int err, int64_t an, const char *a, int64_t bn, const char *b);
__attribute__((noreturn)) void ps_raise_os_connect(int err, int64_t n, const char *host, int64_t port);
__attribute__((noreturn)) void ps_raise_code(int32_t code);
__attribute__((noreturn)) void ps_raise_zdi(int32_t variant);
__attribute__((noreturn)) void ps_reraise(void);
__attribute__((noreturn)) void ps_raise_exc(PsExc *e);
__attribute__((noreturn)) void ps_raise_system_exit(int32_t code, int64_t status);
__attribute__((noreturn)) void ps_raise_msg(int32_t code, int64_t n, const char *data);
void ps_report_current(const char *prefix);
PsExc *ps_exc_current(void);
void ps_exc_release_current(void);
void ps_exc_restore(PsExc *e);
PsExc *ps_exc_make(int32_t code, int64_t n, const char *data);
PsExc *ps_exc_make_group(int32_t code, int64_t mn, const char *mdata, PsSeq *excs);
PsSeq *ps_exc_group_items(PsExc *e);
void ps_exc_star_split(PsExc *e, const int32_t *codes, int64_t ncodes, PsExc **matched, PsExc **remainder);
/* Attach the user exception class's instance record. `raise C(args)` runs
   the user `__init__` over a fresh class instance and the emitter hands the
   record here before ps_raise_exc (issue #448, divergence 9). */
void ps_exc_set_payload(PsExc *e, void *payload);
/* The class instance a user exception carries (issue #448). NULL for every
   builtin exception. */
void *ps_exc_payload(PsExc *e);
/* Run `fn(env)` and catch the exception it raises: 0 returned (its status
   lands in `*status`), 1 raised (the record lands in `*out`). The event loop
   drives a child coroutine through this, so its failure travels to the
   awaiting parent instead of unwinding through the loop's C frame. */
int32_t ps_exc_catch(int32_t (*fn)(void *), void *env, int32_t *status, PsExc **out);

/* `--emit binding` seam: an exception raised inside an exported function has
   no handler between the call and the ctypes frame that entered the shared
   library, so the generated shim runs every exported call under
   `ps_bind_guard`. The guard catches the raise at the C ABI edge, parks the
   record on the thread, and the loader module turns it into a Python
   exception with the getters below.

   The store is per thread, like the rest of the exception state. The host
   picks a record up right after the call that parked it; `ps_bind_guard`
   drops any record still unpicked at the start of the next guarded call, so
   a direct call to the unguarded symbol cannot surface a stale error later.
   Name and message stay valid until the next guard or `ps_bind_clear`. */
int32_t ps_bind_guard(int32_t (*fn)(void *), void *env);
/* The introspection triple is part of the library export surface (#2368):
   inside a `-fvisibility=hidden` archive build they keep default visibility
   so the consumer can read a parked exception after a guarded export
   returned its zero value. */
__attribute__((visibility("default"))) int32_t ps_bind_pending(void);
__attribute__((visibility("default"))) const char *ps_bind_name(void);
__attribute__((visibility("default"))) const char *ps_bind_message(void);
__attribute__((visibility("default"))) void ps_bind_clear(void);

int32_t ps_exc_code_by_name(const char *name);
void ps_exc_set_cause(PsExc *e, PsExc *cause);
void ps_exc_str(PsExc *e, PsBuf *out);
void ps_exc_repr(PsExc *e, PsBuf *out);
void ps_exc_class(PsExc *e, PsBuf *out);
int32_t ps_exc_isa_value(PsExc *e, int32_t wanted);
PsSeq *ps_exc_args(PsExc *e);
int32_t ps_exc_code(void);
int32_t ps_exc_isa(int32_t raised, int32_t wanted);
void ps_exc_register(int32_t code, int32_t parent, const char *name);
void *ps_alloc(int64_t n);
void ps_free(void *p);
void *ps_arena(int64_t n);

PsSeq *ps_seq_new(int64_t elem, int64_t n);
int64_t ps_seq_len(PsSeq *s);
void ps_seq_cell_retain(PsSeq *s, void *cell);
PsSeq *ps_seq_new_k(int64_t elem, int64_t n, int32_t cell_kind);
/* The bytearray constructors (issue #2477): an elem-1 sequence carrying
   PS_LAYOUT_BYTEARRAY - the stable header the mutation aliasing discipline
   requires, the byte content packed. ps_ba_copy_of copies always (the
   immutable source must never observe the mutation); ps_ba_from_ints
   narrows int64 cells with CPython's range check. */
PsSeq *ps_ba_zero(int64_t n);
PsSeq *ps_ba_copy_of(int64_t len, const void *data);
PsSeq *ps_ba_from_ints(PsSeq *src);
PsSeq *ps_ba_copy_ba(PsSeq *src);
int64_t ps_ba_get(PsSeq *s, int64_t i);
int64_t ps_ba_alloc(PsSeq *s);
void ps_ba_append(PsSeq *s, int64_t v);
void ps_ba_set(PsSeq *s, int64_t i, int64_t v);
void ps_ba_extend_buf(PsSeq *dst, int64_t len, const void *data);
void ps_bytes_of_ba(PsSeq *seq, PsBuf *out);
int64_t ps_ba_pop(PsSeq *s, int64_t i);
void ps_ba_clear(PsSeq *s);
int32_t ps_ba_eq_bytes(PsSeq *a, int64_t bn, char *bp);
int32_t ps_bytes_eq_ba(int64_t bn, char *bp, PsSeq *a);
int32_t ps_ba_eq(PsSeq *a, PsSeq *b);
PsSeq *ps_ba_concat_bytes(PsSeq *s, int64_t bn, const char *bp);
void ps_ba_insert(PsSeq *s, int64_t i, int64_t v);
void ps_ba_remove(PsSeq *s, int64_t v);
void ps_ba_splice_bytes(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t bn, const char *bp);
int32_t ps_ba_contains_bytes(PsSeq *s, int64_t sn, const char *sp);
int32_t ps_ba_contains_ba(PsSeq *s, PsSeq *needle);
int32_t ps_ba_contains_int(PsSeq *s, int64_t v);
void ps_ba_hex(PsSeq *s, PsBuf *out);
void ps_ba_hex_sep(PsSeq *s, int64_t sn, const char *sp, int64_t step, int64_t sep_is_str, PsBuf *out);
PsSeq *ps_ba_copy(PsSeq *s);
PsSeq *ps_ba_upper(PsSeq *s);
PsSeq *ps_ba_lower(PsSeq *s);
PsSeq *ps_ba_strip(PsSeq *s);
PsSeq *ps_ba_lstrip(PsSeq *s);
PsSeq *ps_ba_rstrip(PsSeq *s);
PsSeq *ps_ba_strip_chars(PsSeq *s, int64_t cn, const char *cp);
PsSeq *ps_ba_lstrip_chars(PsSeq *s, int64_t cn, const char *cp);
PsSeq *ps_ba_rstrip_chars(PsSeq *s, int64_t cn, const char *cp);
int32_t ps_ba_startswith(PsSeq *s, int64_t pn, const char *pp);
int32_t ps_ba_endswith(PsSeq *s, int64_t pn, const char *pp);
int32_t ps_ba_startswith_ba(PsSeq *s, PsSeq *prefix);
int32_t ps_ba_endswith_ba(PsSeq *s, PsSeq *suffix);
void ps_ba_decode(PsSeq *s, PsBuf *out);
void ps_ba_decode_latin1(PsSeq *s, PsBuf *out);
void ps_ba_decode_ascii(PsSeq *s, PsBuf *out);
int64_t ps_ba_find_range(PsSeq *s, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_ba_find_range_ba(PsSeq *s, PsSeq *needle, int64_t start, int64_t end);
int64_t ps_ba_rfind_range(PsSeq *s, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_ba_rfind_range_ba(PsSeq *s, PsSeq *needle, int64_t start, int64_t end);
int64_t ps_ba_index_range(PsSeq *s, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_ba_index_range_ba(PsSeq *s, PsSeq *needle, int64_t start, int64_t end);
int64_t ps_ba_rindex_range(PsSeq *s, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_ba_rindex_range_ba(PsSeq *s, PsSeq *needle, int64_t start, int64_t end);
int64_t ps_ba_count_range(PsSeq *s, int64_t sn, const char *sp, int64_t start, int64_t end);
PsSeq *ps_ba_split(PsSeq *s, int64_t sn, const char *sp, int64_t maxsplit);
PsSeq *ps_ba_split_ba(PsSeq *s, PsSeq *needle, int64_t maxsplit);
PsSeq *ps_ba_rsplit(PsSeq *s, int64_t sn, const char *sp, int64_t maxsplit);
PsSeq *ps_ba_rsplit_ba(PsSeq *s, PsSeq *needle, int64_t maxsplit);
PsSeq *ps_ba_split_ws(PsSeq *s, int64_t maxsplit);
PsSeq *ps_ba_rsplit_ws(PsSeq *s, int64_t maxsplit);
PsSeq *ps_ba_replace(PsSeq *s, int64_t on, const char *op, int64_t nn, const char *np, int64_t maxcount);
PsSeq *ps_ba_replace_oldba(PsSeq *s, PsSeq *old, int64_t nn, const char *np, int64_t maxcount);
PsSeq *ps_ba_replace_newba(PsSeq *s, int64_t on, const char *op, PsSeq *repl, int64_t maxcount);
PsSeq *ps_ba_replace_ba_ba(PsSeq *s, PsSeq *old, PsSeq *repl, int64_t maxcount);
int64_t ps_ba_count_range_ba(PsSeq *s, PsSeq *needle, int64_t start, int64_t end);
void ps_obj_release(void *obj);
void ps_obj_release_rebind(void *obj, void *next);
void ps_layout_register(int32_t layout, int32_t count, const int64_t *offsets, const int32_t *kinds);
void ps_seq_release_objects(PsSeq *s);
void ps_seq_release_objects_rebind(PsSeq *s, PsSeq *next);
void ps_obj_retain(void *obj);

/* The iterator shell (the layout spike's retype): the iter state {seq, idx}
   as a first-class runtime object instead of a compiler-synthetic class
   instance. The shell retains the sequence it walks, so an iterator keeps
   its source alive exactly like CPython's iterator objects do; the cursor
   is plain scalar state. Construction transfers nothing - the caller keeps
   its own reference to the source - and the release ends the shell's own
   retain. */
typedef struct PsIter {
    uint64_t rc;
    void *seq;
    int64_t idx;
} PsIter;

PsIter *ps_iter_new(void *seq);
void *ps_iter_seq(PsIter *it);
int64_t ps_iter_idx(PsIter *it);
void ps_iter_set_idx(PsIter *it, int64_t idx);
void ps_iter_release_objects(PsIter *it);
void ps_iter_release_objects_rebind(PsIter *it, PsIter *next);
void ps_seq_retain(PsSeq *s);
void ps_shell_retain_if_neq(void *old, void *value);
void ps_seq_release_strs(PsSeq *s);
void ps_seq_release_strs_rebind(PsSeq *s, PsSeq *next);
void ps_seq_release_scalars(PsSeq *s);
void ps_seq_release_scalars_rebind(PsSeq *s, PsSeq *next);
void ps_seq_get(PsSeq *s, int64_t i, void *out);
void ps_seq_index_error(void);
void ps_seq_set(PsSeq *s, int64_t i, void *src);
void ps_seq_set_str(PsSeq *s, int64_t i, void *src);
void ps_seq_push(PsSeq *s, const void *src);
/* The membership index of a sequence used as a set: a mutation that moves
   cells around drops the index, and the next containment test rebuilds
   it. */
void ps_seq_index_invalidate(PsSeq *s);
void ps_seq_index_reserve(PsSeq *s, int64_t cap);
int32_t ps_seq_has_i64(PsSeq *s, int64_t needle);
int32_t ps_seq_has_f64(PsSeq *s, double needle);
int32_t ps_seq_has_buf(PsSeq *s, int64_t n, char *p);

PsMap *ps_map_new(int32_t key_kind, int64_t key_size, int64_t val_size, int64_t cap);
PsMap *ps_map_new_k(int32_t key_kind, int64_t key_size, int64_t val_size, int64_t cap, int32_t val_kind);
void ps_map_put(PsMap *m, void *key, void *val);
void ps_map_put_owning(PsMap *m, void *key, void *val);
int32_t ps_map_has(PsMap *m, void *key);
void ps_map_get(PsMap *m, void *key, void *out);
int64_t ps_map_len(PsMap *m);
void ps_codec_decode(int64_t n, const char *p, int enc, int err, PsBuf *out);
void ps_map_key_at(PsMap *m, int64_t i, void *out);
PsSeq *ps_dict_keys(PsMap *m);
void ps_map_val_at(PsMap *m, int64_t i, void *out);
/* The delete and the reset live beside the index they touch; ps_map_del and
   ps_map_clear in ps_more.c are the wrappers that raise on a missing key. */
int64_t ps_map_delete(PsMap *m, void *key);
void ps_map_reset(PsMap *m);

/* The tuple dict key (issue #1368). A map with `key_kind` 4 stores a tuple
   as its key: the key cell holds one pointer to a tuple-key record, and the
   record names each field's kind and carries the field payloads in a flat
   buffer. The compiler packs the fields (it knows each field's static
   type); the runtime hashes and compares the record field-wise, the way
   CPython hashes and compares a tuple.

   `ps_tuple_key_new` allocates the rc-first record for `n` fields of the
   given kinds, `ps_tuple_key_data` hands the compiler the payload buffer
   and `ps_tuple_key_offset` the offset of one field in it. Map operations
   consume the freshly packed record: stores transfer it into the row or end
   it on overwrite, while lookup, membership and delete probes end it after
   the probe, including the raising paths. The hash and the equality are the
   map's key functions for this kind. */
void *ps_tuple_key_new(int64_t n, int32_t *kinds);
void ps_tuple_key_release(void *key);
void *ps_tuple_key_data(void *key);
int64_t ps_tuple_key_offset(void *key, int64_t i);
int64_t ps_tuple_key_hash(void *key);
int32_t ps_tuple_key_eq(void *a, void *b);
/* The repr of a tuple key: CPython's tuple repr, `(a, None)`. The KeyError
   message of a missing tuple key is this repr. */
void ps_tuple_key_repr(void *key, PsBuf *out);

void ps_buf_view(PsBuf *out, const char *p, int64_t n);
void ps_buf_copy(PsBuf *out, const char *p, int64_t n);

/* The str payload header helpers (IR version 2, epic #472). The payload is
   { i64 nbytes, char *data, i64 nchars, int32_t flags }; the first two
   fields are the PsBuf prefix every runtime builder already writes. These
   helpers are the constructors the str model phases call once the count
   becomes the code-point count; today ps_str_counts is the only consumer,
   and it reports the ASCII-ness of a Latin-1 buffer (which is the same
   question UTF-8 asks). */
#define PS_STR_FLAG_ASCII 0x1

void ps_str_counts(int64_t n, const char *p, int64_t *nchars, int32_t *flags);
void ps_str_header(int64_t nbytes, const char *p, int64_t *nchars, int32_t *flags, PsBuf *out);
/* The Cased property (Unicode, from the case tables) for the is* family. */
int ps_str_cased(uint32_t cp);
uint16_t ps_unicode_cat_packed(uint32_t cp);
int ps_unicode_in_decimal(uint32_t cp);
int ps_unicode_decimal_cp(uint32_t cp);
int ps_unicode_in_digit(uint32_t cp);
int ps_unicode_in_numeric(uint32_t cp);
int ps_unicode_in_upper(uint32_t cp);
int ps_unicode_in_lower(uint32_t cp);
/* Whether the upper/lower mapping moves this code point (expansions count),
   for the is* family. */
int ps_str_upper_moves(uint32_t cp);
int ps_str_lower_moves(uint32_t cp);
uint32_t ps_str_lower_cp(uint32_t cp);
int64_t ps_str_next_lower_move(uint32_t from);

void ps_grow_init(PsGrow *g);
void ps_grow_add(PsGrow *g, const char *p, int64_t n);
void ps_grow_byte(PsGrow *g, unsigned char c);
void ps_grow_finish(PsGrow *g, PsBuf *out);
/* The escaping-string variant of the finish: the bytes become backing-
   object memory (the refcount word at data - 8). Transient uses - memory
   a free() ever reaches - keep ps_grow_finish, whose bytes stay plain
   system memory the system free accepts. */
void ps_grow_finish_str(PsGrow *g, PsBuf *out);
/* The backing-object allocation primitive: n zero-terminated bytes of
   string backing as a heap object, refcount word at the return minus 8. */
char *ps_str_backing(int64_t n);

/* The exit registry's anchoring entry, for the runtime modules that
   allocate their own heap objects (ps_dyn.c). Nothing is freed; the anchor
   keeps the object reachable at exit so LeakSanitizer stays silent. */
void ps_own(void *obj);
void ps_disown(void *obj);

void ps_buf_slice(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step, PsBuf *out
);
/* The bytes forms of the search, predicate, case and partition helpers
   (#1424): byte offsets, ASCII-only case and predicates. */
int64_t ps_buf_find_from(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start);
int64_t ps_buf_rfind(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_buf_rindex(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_buf_index(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_buf_count(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_buf_isdigit(int64_t n, const char *p);
int64_t ps_buf_isalpha(int64_t n, const char *p);
int64_t ps_buf_isalnum(int64_t n, const char *p);
int64_t ps_buf_isspace(int64_t n, const char *p);
int64_t ps_buf_isupper(int64_t n, const char *p);
int64_t ps_buf_islower(int64_t n, const char *p);
void ps_buf_upper(int64_t n, const char *p, PsBuf *out);
void ps_buf_lower(int64_t n, const char *p, PsBuf *out);
void ps_buf_partition(int64_t n, const char *p, int64_t sn, const char *sp, int64_t right, PsBuf *out);
int32_t ps_str_slice_eq(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t othern,
    const char *otherp
);
void ps_str_slice(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step, PsBuf *out
);
PsSeq *ps_seq_slice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step);
PsSeq *ps_str_chars(int64_t n, const char *p);
PsSeq *ps_str_split(int64_t n, const char *p, int64_t sn, const char *sp, int64_t mode);
void ps_str_join(int64_t n, const char *sep, PsSeq *parts, PsBuf *out);
void ps_repr_quoted(int64_t n, const char *p, PsBuf *out);
/* The container reprs behind `print(list/dict/set)`: the element type
   rides as a recursive spec string (`pyscriptc.reprspec.type_spec`)
   since a PsSeq cell carries only a byte size. */
void ps_seq_repr(PsSeq *s, int64_t spec_len, const char *spec, int64_t is_set, PsBuf *out);
void ps_map_repr(PsMap *m, int64_t spec_len, const char *spec, PsBuf *out);
void ps_ascii_encode(int64_t n, const char *p, PsBuf *out);
void ps_ascii_decode(int64_t n, const char *p, PsBuf *out);
void ps_latin1_encode(int64_t n, const char *p, PsBuf *out);
void ps_latin1_decode(int64_t n, const char *p, PsBuf *out);
void ps_utf8_encode(int64_t n, const char *p, PsBuf *out);
void ps_utf8_decode(int64_t n, const char *p, PsBuf *out);
/* The strict-UTF-8 boundary check the OS-facing readers share (S6, #478):
   first_error is the offset of the first bad sequence or -1; require
   raises UnicodeDecodeError naming it, `what` (may be NULL) names the
   source. */
int64_t ps_utf8_first_error(int64_t n, const char *p, const char **why);
void ps_utf8_require(int64_t n, const char *p, const char *what);
void ps_latin1_encode(int64_t n, const char *p, PsBuf *out);
void ps_latin1_decode(int64_t n, const char *p, PsBuf *out);
/* CPython's repr escape rules for a str; defined in ps_unicode.c next to
   the category table its printability test reads. */
void ps_repr_str(int64_t n, const char *p, PsBuf *out);
void ps_i64_str(int64_t v, PsBuf *out);
void ps_f64_str(double v, PsBuf *out);
int64_t ps_bisect_left(PsSeq *s, int64_t key);
int64_t ps_bisect_right(PsSeq *s, int64_t key);
/* int(str), despite the name: the base-10 read over the Unicode whitespace
   strip. int(bytes) is ps_int_from_buf, over the ASCII byte set (#1424). */
int64_t ps_int_from_bytes(int64_t n, const char *s);
int64_t ps_int_from_buf(int64_t n, const char *s);

/* The str primitives the emitter names in the "str" declaration block
   (the IR declarations table carries its own copies; these are for the
   other runtime files and the test harnesses). */
void ps_str_get(int64_t n, char *p, int64_t i, PsBuf *out);
int64_t ps_buf_at(int64_t n, char *p, int64_t i);
void ps_str_strip(int64_t n, char *p, PsBuf *out);
/* The bytes forms (#1424): strip removes the six ASCII whitespace bytes
   only, splitlines breaks on \n \r \r\n only, zfill and justify pad by
   bytes. */
void ps_buf_strip(int64_t n, const char *p, int64_t which, PsBuf *out);
void ps_str_replace_count(int64_t n, const char *p, int64_t on, const char *op, int64_t nn, const char *np, int64_t maxcount, PsBuf *out);
void ps_str_strip_chars(int64_t n, const char *p, int64_t cn, const char *cp, int64_t which, PsBuf *out);
void ps_buf_strip_chars(int64_t n, const char *p, int64_t cn, const char *cp, int64_t which, PsBuf *out);
PsSeq *ps_buf_splitlines(int64_t n, const char *p, int64_t keepends);
void ps_buf_zfill(int64_t n, const char *p, int64_t width, PsBuf *out);
void ps_buf_justify(int64_t n, const char *p, int64_t width, int64_t fn, const char *fc, int64_t side, PsBuf *out);
void ps_str_lstrip(int64_t n, char *p, PsBuf *out);
void ps_str_rstrip(int64_t n, char *p, PsBuf *out);
int32_t ps_str_startswith(int64_t n, char *p, int64_t pn, char *pp);
int32_t ps_str_endswith(int64_t n, char *p, int64_t pn, char *pp);
int32_t ps_str_startswith_range(int64_t n, const char *p, int64_t pn, const char *pp, int64_t start, int64_t end);
int32_t ps_str_endswith_range(int64_t n, const char *p, int64_t pn, const char *pp, int64_t start, int64_t end);
int32_t ps_buf_startswith_range(int64_t n, const char *p, int64_t pn, const char *pp, int64_t start, int64_t end);
int32_t ps_buf_endswith_range(int64_t n, const char *p, int64_t pn, const char *pp, int64_t start, int64_t end);
int64_t ps_str_find(int64_t n, char *p, int64_t pn, char *pp);
/* `s.find(needle, start)`: the start is a code-point index that wraps
   like a subscript (issue #1246). */
int64_t ps_str_find_from(int64_t n, char *p, int64_t pn, char *pp, int64_t start);
int64_t ps_cmp_int_float(int64_t a, double f, int32_t op);
int32_t ps_str_eq(int64_t an, char *ap, int64_t bn, char *bp);
int32_t ps_str_cmp(int64_t an, char *ap, int64_t bn, char *bp);
void ps_str_upper(int64_t n, char *p, PsBuf *out);
void ps_str_lower(int64_t n, char *p, PsBuf *out);
void ps_str_replace(int64_t n, char *p, int64_t on, char *op, int64_t nn, char *np, PsBuf *out);
int64_t ps_str_offset(int64_t n, const char *p, int64_t i);
int64_t ps_str_nchars(int64_t n, const char *p);
/* Memoless twins for scans of memory outside the program backing economy
   (transient grow buffers, parser intermediates): the memoized entries pin
   their keys, which only backing memory may receive. */
int64_t ps_str_offset_raw(int64_t n, const char *p, int64_t i);
int64_t ps_str_nchars_raw(int64_t n, const char *p);
int ps_utf8_len(unsigned char c);

/* ps_more.c: R1-R5 helpers */
PsSeq *ps_seq_concat(PsSeq *a, PsSeq *b);
PsSeq *ps_seq_repeat(PsSeq *s, int64_t n);
void ps_seq_extend(PsSeq *dst, PsSeq *src);
void ps_seq_insert(PsSeq *s, int64_t i, void *src);
void ps_seq_reverse(PsSeq *s);
void ps_seq_sort_i64(PsSeq *s, int64_t desc);
void ps_seq_sort_f64(PsSeq *s, int64_t desc);
void ps_seq_sort_buf(PsSeq *s, int64_t desc);
int64_t ps_int_bit_count(int64_t v);
int64_t ps_int_bit_length(int64_t v);
void ps_buf_hex(int64_t n, const char *p, PsBuf *out);
void ps_buf_hex_sep(int64_t n, const char *p, int64_t sn, const char *sp, int64_t step, int64_t sep_is_str, PsBuf *out);
void ps_float_hex(double x, PsBuf *out);
void ps_float_ratio(double x, int64_t *out);
void ps_int_ratio(int64_t v, int64_t *out);
void ps_int_to_bytes(int64_t value, int64_t length, int64_t blen, const char *bp, int64_t sgn, PsBuf *out);
int64_t ps_int_frombytes(int64_t blen, const char *b, int64_t olen, const char *order, int64_t sgn);
void ps_zip_strict_verify(PsSeq *lens, int64_t flag);
int64_t ps_int_is_integer(int64_t v);
int64_t ps_float_is_integer(double x);
int64_t ps_seq_index_i64(PsSeq *s, int64_t needle);
int64_t ps_seq_index_f64(PsSeq *s, double needle);
int64_t ps_seq_index_buf(PsSeq *s, int64_t n, char *p);
int64_t ps_seq_count_i64(PsSeq *s, int64_t needle);
int64_t ps_seq_count_f64(PsSeq *s, double needle);
int64_t ps_seq_count_buf(PsSeq *s, int64_t n, char *p);
void ps_seq_remove_i64(PsSeq *s, int64_t needle);
void ps_seq_remove_f64(PsSeq *s, double needle);
void ps_seq_remove_buf(PsSeq *s, int64_t n, char *p);
void ps_seq_insert_i64(PsSeq *s, int64_t i, int64_t v);
void ps_seq_insert_f64(PsSeq *s, int64_t i, double v);
void ps_seq_insert_buf(PsSeq *s, int64_t i, int64_t n, char *p);
int64_t ps_seq_pop_i64(PsSeq *s, int64_t i);
double ps_seq_pop_f64(PsSeq *s, int64_t i);
void ps_seq_pop_buf(PsSeq *s, int64_t i, PsBuf *out);
void ps_seq_del(PsSeq *s, int64_t i);
void ps_seq_insert_obj(PsSeq *s, int64_t i, void *shell);
void ps_seq_remove_obj(PsSeq *s, void *shell);
void *ps_seq_pop_obj(PsSeq *s, int64_t i);
void ps_seq_clear_i64(PsSeq *s);
void ps_seq_clear_f64(PsSeq *s);
void ps_seq_clear_buf(PsSeq *s);
void ps_seq_clear_obj(PsSeq *s);
void ps_seq_del_str(PsSeq *s, int64_t i);
void ps_seq_del_obj(PsSeq *s, int64_t i);
void ps_map_put_owning_obj(PsMap *m, void *key, void *val);
void ps_map_release_objects(PsMap *m);
void ps_map_release_objects_rebind(PsMap *m, PsMap *next);
void ps_seq_splice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, PsSeq *items);
void ps_seq_fill_splice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, void *cell, int64_t count);
int64_t ps_stdout_write(int64_t n, const char *s);
int64_t ps_stderr_write(int64_t n, const char *s);
void *ps_stderr_stream(void);
void ps_input_line(PsBuf *out);
void ps_input_prompt(int64_t n, const char *s, PsBuf *out);
/* `sys.stdin.readline()` reads one line (the trailing newline stays, like
   CPython) and returns "" at EOF; the flush helpers push the buffered
   bytes out to the peer. */
void ps_stdin_readline(PsBuf *out);
void ps_stdout_flush(void);
void ps_stderr_flush(void);

/* The stdout stream for the `fwrite` writes that carry embedded NULs. On
   Darwin `stdout` is a macro like `stderr`, so the emitted code goes through
   the runtime for the FILE* too. */
void *ps_stdout_stream(void);
void ps_stream_write(void *stream, const char *data, int64_t len);

/* ps_stream.c: the asyncio stream surface (#1281). One record per
   `asyncio.open_connection(host, port)` call; the reader and the writer
   CPython answers are two handles over the same record, the value of
   each the record pointer. */
void *ps_stream_open(int64_t n, const char *host, int64_t port);
void ps_stream_read(void *stream, int64_t n, PsBuf *out);
void ps_stream_readline(void *stream, PsBuf *out);
void ps_stream_readexactly(void *stream, int64_t n, PsBuf *out);
void ps_stream_write_buf(void *stream, int64_t n, const char *s);
void ps_stream_drain(void *stream);
void ps_stream_close(void *stream);
void ps_stream_wait_closed(void *stream);
int64_t ps_stream_park(void *stream);
void ps_stream_want(void *stream, int64_t mode, int64_t n);

/* ps_stream.c: the asyncio server surface (issue #1281, slice 2). One
   listen record per `asyncio.start_server(cb, host, port)` call; the
   accept is cooperative, so the serve loop parks on the listen
   descriptor between peers. */
void *ps_server_open(int64_t n, const char *host, int64_t port);
void ps_server_set_callback(void *server, void *pair);
void *ps_server_callback(void *server);
int64_t ps_server_park(void *server);
void *ps_server_accepted(void *server);
void ps_server_close(void *server);
int64_t ps_server_is_serving(void *server);
int64_t ps_server_closed(void *server);
void *ps_server_socket(void *server);
int64_t ps_server_port(void *server);
int64_t ps_sock_fd(void *sock);
void *ps_sock_wrap(int64_t fd);
void ps_map_del(PsMap *m, void *key);
void ps_map_del_owning(PsMap *m, void *key);
void ps_map_clear(PsMap *m);
void ps_map_update(PsMap *dst, PsMap *src);
void ps_dict_first_key(PsMap *m, void *out);
PsSeq *ps_dict_values(PsMap *m);
PsSeq *ps_dict_items(PsMap *m, int64_t voff, int64_t esz, int64_t koff, int64_t rcword);
PsSeq *ps_str_split_m(
    int64_t n, const char *p, int64_t sn, const char *sp, int64_t mode, int64_t maxsplit, int64_t right
);
PsSeq *ps_str_splitlines(int64_t n, const char *p, int64_t keepends);
int64_t ps_str_count(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_str_index(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_str_rfind(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_str_find_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_str_rfind_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_str_count_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_buf_find_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_buf_rfind_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_buf_count_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_str_index_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_str_rindex_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_buf_index_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_buf_rindex_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end);
int64_t ps_str_rindex(int64_t n, const char *p, int64_t sn, const char *sp);
int64_t ps_str_isdigit(int64_t n, const char *p);
int64_t ps_str_isdecimal(int64_t n, const char *p);
int64_t ps_str_isnumeric(int64_t n, const char *p);
int64_t ps_str_isprintable(int64_t n, const char *p);
int64_t ps_str_istitle(int64_t n, const char *p);
int64_t ps_str_isidentifier(int64_t n, const char *p);
int64_t ps_str_isalpha(int64_t n, const char *p);
int64_t ps_str_isalnum(int64_t n, const char *p);
int64_t ps_str_isspace(int64_t n, const char *p);
int64_t ps_str_isupper(int64_t n, const char *p);
int64_t ps_str_islower(int64_t n, const char *p);
int64_t ps_str_isascii(int64_t n, const char *p);
void ps_str_title(int64_t n, const char *p, PsBuf *out);
void ps_str_capitalize(int64_t n, const char *p, PsBuf *out);
void ps_str_casefold(int64_t n, const char *p, PsBuf *out);
void ps_str_swapcase(int64_t n, const char *p, PsBuf *out);void ps_str_zfill(int64_t n, const char *p, int64_t width, PsBuf *out);
void ps_str_justify(
    int64_t n, const char *p, int64_t width, int64_t fn, const char *fc, int64_t side, PsBuf *out
);
void ps_str_removeprefix(int64_t n, const char *p, int64_t sn, const char *sp, PsBuf *out);
void ps_str_removesuffix(int64_t n, const char *p, int64_t sn, const char *sp, PsBuf *out);
void ps_str_expandtabs(int64_t n, const char *p, int64_t tabsize, PsBuf *out);
void ps_str_partition(int64_t n, const char *p, int64_t sn, const char *sp, int64_t right, PsBuf *out);
void ps_repr_bytes(int64_t n, const char *p, PsBuf *out);
double ps_float_from_str(int64_t n, const char *p);

/* ps_loop.c: the run-to-completion loop behind asyncio.run/sleep/gather. */
void ps_loop_reset(void);
/* Nonzero when PYSC_ASYNC_VIRTUAL_CLOCK opts into the deterministic test
   clock. Runtime surfaces whose completion is external to the scheduler
   refuse in this mode rather than mixing real and virtual time. */
int32_t ps_loop_test_clock(void);
void ps_loop_run_root(void *frame);
void ps_loop_sleep(void *frame, double delay);
void ps_loop_wait(void *child, void *parent);
void ps_coro_frame_release(void *frame);
void ps_loop_wait_fd(int fd);
void ps_loop_wait_fd_write(int fd);
/* The reverse cross-thread bridge: the loop object is opaque to emitted
   code, workers push rows through a synchronized FIFO, and only the loop
   thread creates tasks or runs callbacks. */
void *ps_loop_handle(void);
int64_t ps_loop_is_closed(void *loop);
void ps_loop_call_threadsafe(void *loop, void *pair);
void ps_loop_submit_coroutine(void *loop, void *frame, void *future);
void *ps_cfuture_new(int64_t size, int64_t retain);
int64_t ps_cfuture_done(void *future);
int64_t ps_cfuture_cancel(void *future);
int64_t ps_cfuture_cancelled(void *future);
void ps_cfuture_result(void *future, double timeout, int64_t size, void *out);
void ps_cfuture_result_wait(void *future, int64_t size, void *out);
int64_t ps_cfuture_exception_wait(void *future, double timeout);
int64_t ps_cfuture_exception_wait_all(void *future);
void *ps_cfuture_exception_value(void *future);
/* `ps_loop_wait_fd(fd)`: park the running task on a descriptor. The loop
   wakes the task when the descriptor is readable, ahead of the timers on
   the same drive. */
/* `await child`: drive the child once under the loop's catch. 0 pending,
   1 done, 2 failed (the child raised; ps_await_raise re-raises it in the
   awaiting parent, whose own try sees it). */
int64_t ps_await_poll(void *child, void *parent);
/* The cancellation delivery read: nonzero once when a cancel is pending for
   the frame (ps_task_cancel stored it), zero otherwise. The coroutine's
   suspension continuations call it at re-entry and raise CancelledError. */
int64_t ps_cancel_take(void *frame);
void ps_await_raise(void *child);

/* ps_loop.c: the task lifetime behind asyncio.create_task. A task wraps a
   coroutine frame and outlives a single step, so a handle to it stays valid
   across a suspension. The handle is the task pointer itself. */
void *ps_task_new(void *frame);
void *ps_task_current(void);
void ps_task_set_current(void *task);
int64_t ps_task_done(void *task);
int64_t ps_task_cancel(void *task);
void ps_loop_task_join_group(void *task, void *group);
int64_t ps_task_cancelled(void *task);
/* `await task`: park the frame until the task completes. 1 when the task is
   already done, so the caller does not park; 2 when the task failed, so the
   caller re-raises it with ps_task_failure. */
int64_t ps_task_await(void *task, void *frame);
/* Re-raise the failure a task handle holds, in the awaiting frame. */
void ps_task_failure(void *task);
/* Read the result the task's coroutine produced. The frame's field 2 is
   `.ps_result`, and `size` is the element size the caller's type carries. */
void ps_task_result(void *task, int64_t size, void *out);

/* wait_for (stage D2): run `task` under a deadline on behalf of `frame`. 1
   when the task is already done; otherwise the deadline row is armed, the
   frame parks, and the resume re-enters with `ps_task_wait_outcome`. */
int64_t ps_task_wait_for(void *task, double delay, void *frame);
/* The wait_for outcome after a resume: 0 the task completed, 1 the deadline
   fired first (the caller raises TimeoutError, the task was cancelled).
   Clears the frame's rows either way. */
int64_t ps_task_wait_outcome(void *task, void *frame);
void ps_gather_arm(void *frame, void *task);
int64_t ps_gather_park(void *frame);
void ps_gather_failure(void *frame);
void ps_gather_drop(void *frame);

/* asyncio.timeout (#1813): the boxed deadline parameter, armed at the
   context entry over the running task; the cancel delivers into the
   body's next suspension and the context converts it at the exit. */
void *ps_timeout_new(double delay);
void *ps_timeout_new_at(double when);
void ps_timeout_enter(void *box);
int64_t ps_timeout_fired(void *box);
void ps_timeout_leave(void *box);

/* ps_async.c: the asyncio primitives (Lock, Event, Semaphore, Queue) and
   `to_thread`. The wait is cooperative: the primitive parks the running
   task and the loop re-queues it when the primitive releases the waiter. */
void *ps_alock_new(void);
int64_t ps_alock_acquire(void *box);
void ps_alock_release(void *box);
int32_t ps_alock_locked(void *box);
void *ps_aevent_new(void);
int64_t ps_aevent_wait(void *box);
void ps_aevent_set(void *box);
void ps_aevent_clear(void *box);
int32_t ps_aevent_is_set(void *box);
void *ps_asem_new(int64_t value);
int64_t ps_asem_acquire(void *box);
void ps_asem_release(void *box);
int64_t ps_asem_value(void *box);
void *ps_aqueue_new(int64_t maxsize, int64_t elem);
int64_t ps_aqueue_put(void *box, void *src);
int64_t ps_aqueue_take(void *box);
void ps_aqueue_taken(void *box, int64_t size, void *out);
int64_t ps_aqueue_qsize(void *box);
int32_t ps_aqueue_empty(void *box);
int32_t ps_aqueue_full(void *box);
void *ps_tg_new(void);
void ps_tg_add(void *box, void *task);
int64_t ps_tg_len(void *box);
void *ps_tg_task(void *box, int64_t index);
void ps_tg_assert_open(void *box);
void ps_tg_close(void *box);
/* `to_thread`: the record owns the result slot; the worker stores the
   callable's result into it and marks the record done. */
void *ps_to_thread_new(int64_t size);
void ps_to_thread_start(void *box, void *pair);
void ps_to_thread_store(void *box, void *src, int64_t size);
int64_t ps_to_thread_poll(void *box);
void ps_to_thread_result(void *box, int64_t size, void *out);
void ps_to_thread_pump(void);
void ps_to_thread_park(void *box);
int32_t ps_threads_pending(void);

/* ps_thread.c: the exit-time join of alive non-daemon threads (#2061).
   Every process-exit path calls this first; it returns once no alive
   non-daemon thread remains, so daemon threads alone never delay exit. */
void ps_thread_join_nondaemon(void);

/* ps_signal.c: the native handler surface (issue #1347). `install` hooks the
   C-level `sigaction` handler, which only records the number; the compiled
   handler runs at the safepoint the poll names, outside the signal context,
   the deferred delivery CPython uses. */
void ps_signal_install(int64_t signum, void *wrapper, void *pair);
void ps_signal_reset(int64_t signum);
void ps_signal_ignore(int64_t signum);
void ps_signal_default(int64_t signum);
void ps_signal_poll(void);
int32_t ps_signal_pending_p(void);

/* ps_aproc.c: the async subprocess (issue #1224). The record owns the
   child; `wait` parks the task until the child exits and the loop's pump
   wakes it. The pipe form (issue #1266): pipe_mask bit 0 pipes stdout,
   bit 1 stderr, and the communicate halves drain both read ends. */
void *ps_aproc_new(PsSeq *args, int64_t pipe_mask);
int64_t ps_aproc_wait(void *box);
int64_t ps_aproc_code_of(void *box);
void ps_aproc_stdout(void *box, PsBuf *out);
void ps_aproc_stderr(void *box, PsBuf *out);
void ps_aproc_pump(void);
int32_t ps_aproc_pending(void);

/* ps_select.c: the closed `selectors` subset (#485), the `DefaultSelector`
   record set over the #177 poller. `register` takes a bare int fd, not a
   `fileobj`: the typed `socket` handle is #229, and until it lands the
   fd-carrying surface is this int form (divergence 29 names it). */
void *ps_select_new(void);
void *ps_select_register(void *sel, int64_t fd, int64_t events);
void *ps_select_unregister(void *sel, int64_t fd);
void *ps_select_modify(void *sel, int64_t fd, int64_t events);
void *ps_select_get_key(void *sel, int64_t fd);
int32_t ps_select_get_key_hit(void *sel, int64_t fd);
int64_t ps_select_key_fd(void *key);
int64_t ps_select_key_events(void *key);
PsSeq *ps_select_select(void *sel, double timeout);
void ps_select_close(void *sel);

/* ps_sock.c: the blocking TCP socket surface (#1270). One record per
   socket.socket(AF_INET, SOCK_STREAM); the descriptor number lives in the
   record, so the value the program holds is the pointer. `accept` answers
   the accepted descriptor; the peer address lands in the record, and the
   lowering reads it back with ps_sock_peer_host and ps_sock_peer_port
   (CPython's (conn, (host, port)) pair). */
void *ps_sock_new(void);
void ps_sock_setsockopt_reuseaddr(void *sock);
void ps_sock_bind(void *sock, int64_t n, const char *host, int64_t port);
void ps_sock_listen(void *sock, int64_t backlog);
void *ps_sock_accept(void *sock);
void ps_sock_getsockname(void *sock);
void ps_sock_peer_host(void *sock, PsBuf *out);
int64_t ps_sock_peer_port(void *sock);
void ps_sock_connect(void *sock, int64_t n, const char *host, int64_t port);
void ps_sock_recv(void *sock, int64_t size, PsBuf *out);
int64_t ps_sock_send(void *sock, int64_t n, const char *s);
void ps_sock_sendall(void *sock, int64_t n, const char *s);
void ps_sock_close(void *sock);
int64_t ps_sock_fileno(void *sock);

/* ps_http_server.c: the http.server substrate (issue #1270, slice 2). One
   server record per HTTPServer((host, port), Handler); one request record
   per accepted request; one response record per handler run. The records
   are opaque pointers at the ABI: the emitted IR never sees the layout.
   The runtime answers the request's method name and the lowering turns it
   into the user's do_GET/do_POST call, so the dispatch stays the ordinary
   class-method lowering. */
void *ps_httpsrv_new(int64_t n, const char *host, int64_t port);
void ps_httpsrv_shutdown(void *box);
void ps_httpsrv_host(void *box, PsBuf *out);
int64_t ps_httpsrv_port(void *box);
void *ps_httpsrv_serve_one(void *box);
void ps_httpsrv_finish(void *box, void *resp_box);
void ps_httpsrv_close(void *box);
int64_t ps_httpsrv_stopped(void *box);
void *ps_httpresp_new(void *req_box);
void ps_httpresp_send_response(void *box, int64_t status);
void ps_httpresp_send_header(void *box, int64_t n, const char *name, int64_t vlen, const char *value);
void ps_httpresp_end_headers(void *box);
int64_t ps_httpresp_wfile_write(void *box, int64_t n, const char *data);
void ps_httpresp_wfile_flush(void *box);
void *ps_httpresp_wfile(void *box);
int64_t ps_httpresp_status(void *box);
void ps_httpreq_method(void *box, PsBuf *out);
void ps_httpreq_path(void *box, PsBuf *out);
void ps_httpreq_body(void *box, PsBuf *out);
void ps_httpreq_header(void *box, int64_t n, const char *name, PsBuf *out);
int32_t ps_httpreq_header_hit(void *box, int64_t n, const char *name);
void *ps_httpreq_headers(void *box);
void *ps_httpreq_rfile(void *box);
void ps_httpreq_rfile_read(void *box, int64_t n, PsBuf *out);

#endif
