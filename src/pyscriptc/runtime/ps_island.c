/* Embedded CPython for the island modules.

Linked only when the LLVM text calls one of these symbols. Py_InitializeEx
runs on the first call, not at process start. Arguments and results stay in
the scalar, str, bytes, and list set the rest of the runtime already uses.
*/

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include "ps_rt.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#if defined(_WIN32)
#include <windows.h>
#elif defined(__APPLE__)
#include <mach-o/dyld.h>
#else
#include <unistd.h>
#endif
#if !defined(_WIN32)
#include <limits.h>
#endif

PsSeq *ps_argv_get(void);

/* Process-wide module slots (ps_osmore.c); the island top level stores the
   once-unboxed shadow values into them (issue #613). */
void ps_global_set_str(int64_t nn, const char *name, int64_t vn, const char *val);
void ps_global_set_i64(int64_t n, const char *name, int64_t value);
void ps_global_set_ptr(int64_t n, const char *name, void *value);

/* The GIL: Py_InitializeEx leaves the calling thread holding it, so every
   other native thread would block forever. SaveThread releases it after the
   one-time init, and each entry point re-enters through PyGILState_Ensure.
   The once-guard stops two threads from racing the init itself (the second
   Py_InitializeEx aborts with "global import state already initialized"). */
static pthread_once_t ps_island_once = PTHREAD_ONCE_INIT;

#ifdef PS_ENGINE_PYPY
extern void rpython_startup_code(void);
extern int pypy_setup_home(char *home, int verbose);
extern void pypy_init_threads(void);
/* PyPy's own thread registration (its embedding docs, "Threading"): a
   thread PyPy did not create must call `pypy_thread_attach` before it
   runs Python code, so the GC tracks it. The function is `void` (the
   header declares `int`, which is wrong but harmless: the caller reads
   no value). */
extern void pypy_thread_attach(void);
#endif

/* Issue #668: the two engines do not expose the same import surface.
   `PyImport_AddModuleObject` (CPython 3.3+) takes the module name as a
   `PyObject*`; PyPy's cpyext exposes only the older
   `PyImport_AddModule(const char*)`. The helper keeps the call site
   engine-agnostic: under PyPy it encodes the name as UTF-8 and calls the
   byte-name entry, under CPython it calls the object entry unchanged (the
   CPython build keeps its exact behavior). The reference the helper
   returns is a new one in both cases, so the caller's `Py_INCREF` after
   the call is right on both engines. */
static PyObject *ps_island_add_module(PyObject *name_obj) {
#ifdef PS_ENGINE_PYPY
    const char *utf8 = PyUnicode_AsUTF8(name_obj);
    if (utf8 == NULL) {
        return NULL;
    }
    return PyImport_AddModule(utf8);
#else
    return PyImport_AddModuleObject(name_obj);
#endif
}

/* Issue #668: the GIL discipline is engine-specific, and the two engines
   disagree on every step of it. Measured on the real PyPy 7.3.23 pack
   (not on the docs alone):

   - CPython: `Py_InitializeEx` leaves the calling thread holding the GIL,
     so the init releases it with `PyEval_SaveThread()` and every entry
     point re-enters with `PyGILState_Ensure`. That is the path below,
     unchanged and byte for byte.

   - PyPy: `pypy_init_threads` leaves the **main** thread holding the GIL
     and does not want it released. `PyEval_SaveThread` is a CPython
     extension-module API: PyPy aborts with "GIL not held when a CPython
     C extension module calls 'PyEval_SaveThread'", so the CPython
     release step cannot run at all. `PyGILState_Ensure` on the main
     thread returns `PyGILState_LOCKED` and then segfaults on the next
     Python call, because the main thread's thread state is already the
     running one.

   So under PyPy the main thread runs Python code directly (it already
   holds the GIL from the init) and never calls `PyGILState_Ensure` or
   `PyGILState_Release`; a **foreign** thread (one the engine did not
   create) calls `pypy_thread_attach` first, which is what makes
   `PyGILState_Ensure` safe there. The helpers below are the seam: they
   are the only place the two disciplines meet.

   `ps_island_attach_thread` is called by `ps_island_acquire`, which
   every native thread that reaches the island goes through; on CPython
   it is a no-op (the CPython discipline is `PyGILState_Ensure`, which
   creates the thread state itself), on PyPy it registers the thread
   with the GC. */
static void ps_island_attach_thread(void) {
#ifdef PS_ENGINE_PYPY
    pypy_thread_attach();
#endif
}

/* Take the GIL for the current thread, the engine's way. Under PyPy the
   answer is "it already has it": the main thread holds the GIL from
   `pypy_init_threads`, and a foreign thread registers itself with
   `pypy_thread_attach`, after which PyPy's cpyext acquires the GIL
   internally around every C-API call (measured: a `pypy_thread_attach`
   thread imports and calls concurrently with the main thread without an
   explicit `Ensure`; an explicit `Ensure` on either thread returns LOCKED
   and segfaults on the next Python call). The returned state is the dummy
   `PyGILState_UNLOCKED`: `ps_island_done` releases nothing under PyPy. */
/* Release the GIL the entry point took. Under PyPy the main thread never
   took it through `PyGILState_Ensure` (it holds it from the init), so
   there is nothing to release there; under CPython the release is the
   `PyGILState_Release` the CPython discipline needs. */
static void ps_island_release(PyGILState_STATE gstate) {
#ifndef PS_ENGINE_PYPY
    PyGILState_Release(gstate);
#else
    (void)gstate;
#endif
}

static PyGILState_STATE ps_island_acquire(void) {
    ps_island_attach_thread();
#ifdef PS_ENGINE_PYPY
    return PyGILState_UNLOCKED;
#else
    return PyGILState_Ensure();
#endif
}



/* Issue #679: island-side `atexit.register` lands on the embedded
   interpreter's callback list, but the process leaves through libc exit()
   without Py_FinalizeEx, so CPython's own exitfuncs never ran and a handler
   like `atexit.register(lambda: print("bye"))` was silently dropped. This
   C atexit hook runs them once, at process exit, the way Py_FinalizeEx's
   exitfuncs pass would: fetch the GIL, call the atexit module's
   `_run_exitfuncs` (LIFO order, per-handler exceptions printed not
   raised), then flush the standard streams so buffered handler output is
   not lost. */
static void ps_island_run_exitfuncs(void) {
    PyObject *mod;
    PyObject *fn;
    PyObject *result;
    PyObject *sys;
    if (!Py_IsInitialized()) {
        return;
    }
    PyGILState_STATE gstate = ps_island_acquire();
    mod = PyImport_ImportModule("atexit");
    if (mod != NULL) {
        fn = PyObject_GetAttrString(mod, "_run_exitfuncs");
        Py_DECREF(mod);
        if (fn != NULL) {
            result = PyObject_CallNoArgs(fn);
            Py_DECREF(fn);
            Py_XDECREF(result);
            if (result == NULL) {
                PyErr_Print();
            }
        } else {
            PyErr_Clear();
        }
    } else {
        PyErr_Clear();
    }
    sys = PyImport_ImportModule("sys");
    if (sys != NULL) {
        PyObject *names[2] = {PyUnicode_InternFromString("stdout"), PyUnicode_InternFromString("stderr")};
        for (int i = 0; i < 2; i++) {
            PyObject *stream;
            PyObject *flush;
            if (names[i] == NULL) {
                PyErr_Clear();
                continue;
            }
            stream = PyObject_GetAttr(sys, names[i]);
            Py_DECREF(names[i]);
            if (stream == NULL || stream == Py_None) {
                Py_XDECREF(stream);
                PyErr_Clear();
                continue;
            }
            flush = PyObject_GetAttrString(stream, "flush");
            Py_DECREF(stream);
            if (flush != NULL) {
                result = PyObject_CallNoArgs(flush);
                Py_DECREF(flush);
                Py_XDECREF(result);
                if (result == NULL) {
                    PyErr_Clear();
                }
            } else {
                PyErr_Clear();
            }
        }
        Py_DECREF(sys);
    } else {
        PyErr_Clear();
    }
    ps_island_release(gstate);
}

/* The engine seam (issue #667). The default path is the embedded CPython:
   `Py_InitializeEx(0)`, byte-identical behavior. With `-DPS_ENGINE_PYPY`
   the same entry compiles against PyPy's embedding API instead: the
   startup order below follows the PyPy embedding docs
   (https://doc.pypy.org/embedding.html) — `rpython_startup_code` first
   (it initializes the RPython GC and cannot fail), then
   `pypy_setup_home` (NULL lets PyPy 5.5+ locate its home from the loaded
   `libpypy-c.so`), then `pypy_init_threads` (must come after
   `pypy_setup_home`; it is what makes `PyGILState_Ensure` safe from the
   native threads the island entry points run on). Verified against the
   docs, not against a live PyPy on this host: #668 owns the first real
   PyPy run and may still need to adjust the order there. The home search
   is verbose (1) so a missing stdlib reports itself instead of leaving
   the island to fail later with no message. */

/* Insert the staged program-payload directories adjacent to the running
   image. Program data stages at `<image dir>/pyscriptc-data/<program>/`;
   the native-to-island seam otherwise only puts `<image dir>` itself on
   sys.path, so a vendored `PyInit_*` module beside its private shared
   library is invisible after relocation (issue #2510). One compile carries
   one program directory; the loop is tolerant of the directory simply not
   existing (the common single-script case). */
static int ps_island_insert_program_data(PyObject *sys, const char *image_path) {
    int inserted = 0;
    char data_parent[PATH_MAX];
    const char *slash = strrchr(image_path, '/');
#ifdef _WIN32
    const char *bslash = strrchr(image_path, '\\');
    if (bslash != NULL && (slash == NULL || bslash > slash)) {
        slash = bslash;
    }
#endif
    if (slash == NULL) {
        return 0;
    }
    size_t bin_len = (size_t)(slash - image_path);
    if (bin_len == 0) {
        return 0;
    }
#ifdef _WIN32
    snprintf(data_parent, sizeof data_parent, "%.*s\\pyscriptc-data", (int)bin_len, image_path);
#else
    snprintf(data_parent, sizeof data_parent, "%.*s/pyscriptc-data", (int)bin_len, image_path);
#endif
    struct stat parent_st;
    if (stat(data_parent, &parent_st) != 0 || !S_ISDIR(parent_st.st_mode)) {
        return 0;
    }

    PyObject *sys_path = PyObject_GetAttrString(sys, "path");
    if (sys_path == NULL || !PyList_Check(sys_path)) {
        Py_XDECREF(sys_path);
        PyErr_Clear();
        return 0;
    }
    PyObject *os = PyImport_ImportModule("os");
    if (os == NULL) {
        Py_DECREF(sys_path);
        PyErr_Clear();
        return 0;
    }
    PyObject *entries = PyObject_CallMethod(os, "listdir", "s", data_parent);
    if (entries != NULL && PyList_Check(entries)) {
        Py_ssize_t count = PyList_Size(entries);
        for (Py_ssize_t index = 0; index < count; index++) {
            PyObject *item = PyList_GetItem(entries, index);
            if (item == NULL || !PyUnicode_Check(item)) {
                continue;
            }
            const char *name = PyUnicode_AsUTF8(item);
            if (name == NULL) {
                PyErr_Clear();
                continue;
            }
            if (name[0] == '\0' || name[0] == '.' || strcmp(name, "packaging") == 0) {
                continue;
            }
            char child[PATH_MAX];
#ifdef _WIN32
            snprintf(child, sizeof child, "%s\\%s", data_parent, name);
#else
            snprintf(child, sizeof child, "%s/%s", data_parent, name);
#endif
            struct stat child_st;
            if (stat(child, &child_st) != 0 || !S_ISDIR(child_st.st_mode)) {
                continue;
            }
            PyObject *pdir = PyUnicode_DecodeFSDefault(child);
            if (pdir != NULL) {
                if (PyList_Insert(sys_path, 0, pdir) == 0) {
                    inserted = 1;
                }
                Py_DECREF(pdir);
            }
        }
    }
    Py_XDECREF(entries);
    Py_DECREF(os);
    Py_DECREF(sys_path);
    PyErr_Clear();
    return inserted;
}

static void ps_island_init(void) {
#ifdef PS_ENGINE_PYPY
    rpython_startup_code();
    if (pypy_setup_home(NULL, 1) != 0) {
        fprintf(stderr, "PyPy island failed to find its home directory\n");
        abort();
    }
    pypy_init_threads();
#else
    Py_InitializeEx(0);
#endif
    if (!Py_IsInitialized()) {
        /* No exception state to report from here: abort loudly. */
        fprintf(stderr, "CPython island failed to initialize\n");
        abort();
    }
    atexit(ps_island_run_exitfuncs);
    PyObject *site = PyImport_ImportModule("site");
    PyObject *sys = PyImport_ImportModule("sys");
    int staged_program_path = 0;
    if (sys != NULL) {
        /* Issue #688: `Py_InitializeEx(0)` leaves `sys.executable` empty, and
           every `multiprocessing` helper spawn (the resource tracker, the
           forkserver) execs it, fails ENOENT, and the parent dies of SIGPIPE
           (exit 141) on the first Pool/Queue/Process use. Set it from the
           running image, then argv[0] - the first that yields a real file. */
        PyObject *executable = NULL;
        char argv0[PATH_MAX];
        char image_path[PATH_MAX];
        image_path[0] = '\0';
#if defined(_WIN32)
        char image[MAX_PATH];
        DWORD image_n = GetModuleFileNameA(NULL, image, sizeof image);
        if (image_n > 0 && image_n < sizeof image) {
            image[image_n] = '\0';
            executable = PyUnicode_DecodeFSDefault(image);
            memcpy(image_path, image, (size_t)image_n + 1);
        }
#elif defined(__APPLE__)
        char image[PATH_MAX];
        uint32_t image_size = sizeof image;
        if (_NSGetExecutablePath(image, &image_size) == 0) {
            image[sizeof image - 1] = '\0';
            executable = PyUnicode_DecodeFSDefault(image);
            memcpy(image_path, image, strlen(image) + 1);
        }
#else
        char image[PATH_MAX];
        ssize_t image_n = readlink("/proc/self/exe", image, sizeof image - 1);
        if (image_n > 0) {
            image[image_n] = '\0';
            executable = PyUnicode_DecodeFSDefaultAndSize(image, (Py_ssize_t)image_n);
            memcpy(image_path, image, (size_t)image_n + 1);
        }
#endif
        if (executable == NULL) {
            PyErr_Clear();
            PsSeq *argv_seq = ps_argv_get();
            if (argv_seq != NULL && argv_seq->len > 0) {
                PsBuf *b = (PsBuf *)argv_seq->data;
                size_t n0 = b->len < sizeof argv0 - 1 ? b->len : sizeof argv0 - 1;
                if (n0 > 0) {
                    memcpy(argv0, b->data, n0);
                    argv0[n0] = '\0';
                    executable = PyUnicode_DecodeFSDefault(argv0);
                }
            }
        }
        if (executable != NULL) {
            PyObject_SetAttrString(sys, "executable", executable);
            Py_DECREF(executable);
            PyErr_Clear();
        }
        PyObject *out = PyObject_GetAttrString(sys, "stdout");
        if (out != NULL && out != Py_None) {
            PyObject *detach = PyObject_GetAttrString(out, "detach");
            if (detach != NULL) {
                PyObject *raw = PyObject_CallObject(detach, NULL);
                if (raw != NULL) {
                    PyObject *io = PyImport_ImportModule("io");
                    if (io != NULL) {
                        PyObject *maker = PyObject_GetAttrString(io, "TextIOWrapper");
                        if (maker != NULL) {
                            /* buffer, encoding, errors, newline, line_buffering,
                               write_through: line-buffered, UTF-8. */
                            PyObject *wrapper =
                                PyObject_CallFunction(maker, "Osssii", raw, "utf-8", "strict", "\n", 1, 0);
                            if (wrapper != NULL) {
                                PyObject_SetAttrString(sys, "stdout", wrapper);
                                /* the original stdout object is left with a
                                   detached buffer; anything that resolves the
                                   original stream through sys.__stdout__ -
                                   subprocess's stderr=STDOUT fallback the
                                   canonical case - must see the live wrapper
                                   instead of the husk. */
                                PyObject_SetAttrString(sys, "__stdout__", wrapper);
                                Py_DECREF(wrapper);
                            }
                            Py_DECREF(maker);
                        }
                        Py_DECREF(io);
                    }
                    Py_DECREF(raw);
                }
                Py_DECREF(detach);
            }
            PyErr_Clear();
            Py_DECREF(out);
        }
        /* A relocated program bundle stages its pure dependencies in the
           bundle's own lib/pythonX.Y/site-packages next to the stdlib. Neither
           VIRTUAL_ENV nor PYTHONPATH names it, so derive it from the running
           image (<prefix>/bin/<name>) and seed it when it exists. */
        if (site != NULL && image_path[0] != '\0') {
            char bundle_site[PATH_MAX];
            char *bin = strrchr(image_path, '/');
#ifdef _WIN32
            char *bwin = strrchr(image_path, '\\');
            if (bwin != NULL && (bin == NULL || bwin > bin)) {
                bin = bwin;
            }
#endif
            if (bin != NULL) {
                /* image is <prefix>/bin/<name>; the bundle site sits at
                   <prefix>/lib/..., so the /bin component comes off too. */
                char *sep = bin;
                while (sep > image_path && *(sep - 1) != '/' && *(sep - 1) != '\\') {
                    sep--;
                }
                size_t prefix_len = (size_t)(sep - image_path);
#ifdef _WIN32
                snprintf(bundle_site, sizeof bundle_site, "%.*s\\Lib\\site-packages", (int)prefix_len, image_path);
#else
                snprintf(bundle_site, sizeof bundle_site, "%.*s/lib/python%d.%d/site-packages", (int)prefix_len, image_path, PY_MAJOR_VERSION, PY_MINOR_VERSION);
#endif
                struct stat bst;
                if (stat(bundle_site, &bst) == 0 && S_ISDIR(bst.st_mode)) {
                    PyObject *res = PyObject_CallMethod(site, "addsitedir", "s", bundle_site);
                    Py_XDECREF(res);
                    PyErr_Clear();
                    /* Issue #2056: addsitedir appends, so the bundle's locked
                       dependencies sat behind every host PYTHONPATH entry and a
                       host-installed copy of a locked package shadowed the
                       staged bytes - the lock verified at staging time and
                       unenforced at run time. The bundle site is the artifact's
                       own dependency closure: move it ahead of every inherited
                       entry (the "" cwd insert below still lands in front of
                       it, matching python's script-dir-first ordering). */
                    PyObject *path_list = PyObject_GetAttrString(sys, "path");
                    if (path_list != NULL && PyList_Check(path_list)) {
                        PyObject *want = PyUnicode_DecodeFSDefault(bundle_site);
                        if (want != NULL) {
                            Py_ssize_t plen = PyList_Size(path_list);
                            for (Py_ssize_t pi = plen - 1; pi >= 0; pi--) {
                                PyObject *entry = PyList_GetItem(path_list, pi);
                                if (entry != NULL && PyUnicode_Check(entry) &&
                                    PyUnicode_Compare(entry, want) == 0) {
                                    PyList_SetSlice(path_list, pi, pi + 1, NULL);
                                }
                            }
                            PyList_Insert(path_list, 0, want);
                            Py_DECREF(want);
                        }
                        Py_DECREF(path_list);
                    }
                    PyErr_Clear();
                }
            }
        }
        if (image_path[0] != '\0') {
            staged_program_path = ps_island_insert_program_data(sys, image_path);
        }
        PyErr_Clear();
    }
    const char *venv = getenv("VIRTUAL_ENV");
    if (venv != NULL && site != NULL) {
        char path[1024];
#ifdef _WIN32
        snprintf(path, sizeof path, "%s\\Lib\\site-packages", venv);
#else
        snprintf(path, sizeof path, "%s/lib/python%d.%d/site-packages", venv, PY_MAJOR_VERSION, PY_MINOR_VERSION);
#endif
        PyObject *res = PyObject_CallMethod(site, "addsitedir", "s", path);
        Py_XDECREF(res);
        PyErr_Clear();
    }
    const char *pythonpath = getenv("PYTHONPATH");
    if (pythonpath != NULL && pythonpath[0] != '\0' && site != NULL) {
        char *copy = strdup(pythonpath);
        if (copy != NULL) {
#ifdef _WIN32
            const char *delim = ";";
#else
            const char *delim = ":";
#endif
            char *tok = strtok(copy, delim);
            while (tok != NULL) {
                if (tok[0] != '\0') {
                    PyObject *res = PyObject_CallMethod(site, "addsitedir", "s", tok);
                    Py_XDECREF(res);
                    PyErr_Clear();
                }
                tok = strtok(NULL, delim);
            }
            free(copy);
        }
    }
    if (sys != NULL) {
        PyObject *sys_path = PyObject_GetAttrString(sys, "path");
        if (sys_path != NULL && PyList_Check(sys_path)) {
            if (!staged_program_path) {
                PyObject *dot = PyUnicode_FromString("");
                if (dot != NULL) {
                    PyList_Insert(sys_path, 0, dot);
                    Py_DECREF(dot);
                }
            }
            const char *prog_dir = getenv("PYSC_PROGRAM_DIR");
            if (prog_dir != NULL && prog_dir[0] != '\0') {
                if (site != NULL) {
                    PyObject *res = PyObject_CallMethod(site, "addsitedir", "s", prog_dir);
                    Py_XDECREF(res);
                    PyErr_Clear();
                }
                PyObject *pdir = PyUnicode_FromString(prog_dir);
                if (pdir != NULL) {
                    PyList_Insert(sys_path, 0, pdir);
                    Py_DECREF(pdir);
                }
            } else {
                /* Issue #665: the argv[0] fallback exists for the bare
                   single-script binary, where CPython's sys.path[0] is the
                   script's directory. In a relocated program bundle argv[0]
                   is the binary inside bin/, and putting bin/ on the path
                   would shadow stdlib names with whatever sits beside the
                   binary. A directory is also what `python SCRIPT` records,
                   so anything else (a directory-shaped argv[0] would be
                   `python dir`, and that puts nothing on sys.path) falls
                   back to the '' cwd entry, CPython's own. */
                PsSeq *argv_seq = ps_argv_get();
                if (argv_seq != NULL && argv_seq->len > 0) {
                    PsBuf *b = (PsBuf *)argv_seq->data;
                    if (b != NULL && b->data != NULL && b->len > 0) {
                        char buf[1024];
                        size_t len = (size_t)b->len < sizeof(buf) - 1 ? (size_t)b->len : sizeof(buf) - 1;
                        memcpy(buf, b->data, len);
                        buf[len] = '\0';
                        char *last_slash = strrchr(buf, '/');
#ifdef _WIN32
                        char *last_bslash = strrchr(buf, '\\');
                        if (last_bslash != NULL && (last_slash == NULL || last_bslash > last_slash)) {
                            last_slash = last_bslash;
                        }
#endif
                        if (last_slash != NULL) {
                            *last_slash = '\0';
                            /* Only an absolute directory joins the path: a
                               relative argv[0] (`./name`) would pin a path
                               that breaks on the first working-directory
                               change, and CPython records the script's
                               directory absolute. */
                            int absolute = buf[0] == '/';
#ifdef _WIN32
                            if (!absolute && buf[0] != '\0' && buf[1] == ':') {
                                absolute = 1;
                            }
#endif
                            struct stat st;
                            if (!staged_program_path && absolute && stat(buf, &st) == 0 && S_ISDIR(st.st_mode)) {
                                if (site != NULL) {
                                    PyObject *res = PyObject_CallMethod(site, "addsitedir", "s", buf);
                                    Py_XDECREF(res);
                                    PyErr_Clear();
                                }
                                PyObject *pdir = PyUnicode_FromString(buf);
                                if (pdir != NULL) {
                                    PyList_Insert(sys_path, 0, pdir);
                                    Py_DECREF(pdir);
                                }
                            }
                        }
                    }
                }
            }
            Py_DECREF(sys_path);
        }
        Py_DECREF(sys);
        PyErr_Clear();
    }
    if (site != NULL) {
        Py_DECREF(site);
        PyErr_Clear();
    }
#ifndef PS_ENGINE_PYPY
    PyEval_SaveThread();
#endif
}

/* Take the GIL for the island's entry points. The once-guard stops two
   threads from racing the init itself (the second Py_InitializeEx aborts
   with "global import state already initialized"; the second
   `pypy_init_threads` is equally wrong). */
static void ps_island_ensure(void) {
    pthread_once(&ps_island_once, ps_island_init);
    ps_island_acquire();
}

/* Leave the island. Release the GIL the entry point took. Failure paths
   release through ps_island_fail before the raise unwinds the thread, so a
   thread that unwinds never leaves the interpreter locked. */
static void ps_island_done(void) {
#ifndef PS_ENGINE_PYPY
    PyGILState_Release(PyGILState_UNLOCKED);
#endif
}

static int32_t ps_island_exc_code(PyObject *typ) {
    if (typ == NULL) {
        return PS_RUNTIME;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_TypeError)) {
        return PS_TYPEERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_ValueError)) {
        return PS_VALUEERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_KeyError)) {
        return PS_KEYERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_IndexError)) {
        return PS_INDEXERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_FileNotFoundError)) {
        return PS_FILENOTFOUNDERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_PermissionError)) {
        return PS_PERMISSIONERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_TimeoutError)) {
        return PS_TIMEOUTERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_ZeroDivisionError)) {
        return PS_ZERODIVISIONERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_OverflowError)) {
        return PS_OVERFLOWERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_AttributeError)) {
        return PS_ATTRIBUTEERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_NotImplementedError)) {
        return PS_NOTIMPLEMENTEDERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_ModuleNotFoundError)) {
        return PS_MODULENOTFOUNDERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_ImportError)) {
        return PS_IMPORTERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_OSError)) {
        return PS_OSERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_StopIteration)) {
        return PS_STOPITERATION;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_RecursionError)) {
        return PS_RECURSIONERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_AssertionError)) {
        return PS_ASSERTIONERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_MemoryError)) {
        return PS_MEMORYERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_NameError)) {
        return PS_NAMEERROR;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_RuntimeError)) {
        return PS_RUNTIME;
    }
    if (PyErr_GivenExceptionMatches(typ, PyExc_Exception)) {
        return PS_EXCEPTION;
    }
    return PS_RUNTIME;
}

static void ps_island_fail(void) {
    PyObject *typ = NULL;
    PyObject *val = NULL;
    PyObject *tb = NULL;
    PyObject *text = NULL;
    const char *msg = "island call failed";
    int32_t code = PS_RUNTIME;
    PyErr_Fetch(&typ, &val, &tb);
    PyErr_NormalizeException(&typ, &val, &tb);
    if (typ != NULL) {
        code = ps_island_exc_code(typ);
    }
    if (val != NULL) {
        if (PyErr_GivenExceptionMatches(val, PyExc_KeyError)) {
            /* Issue #667: `PyObject_GetAttrString(val, "args")` instead of
               `PyException_GetArgs` so the file compiles against PyPy's
               cpyext too. On CPython the two are semantically identical:
               after PyErr_NormalizeException `BaseException.args` always
               exists, and the attribute fetch returns the same args tuple
               object as the API call (a new reference either way — the
               attribute never steals, GetArgs never steals). The
               PyTuple_GET_ITEM borrow for PyObject_Str stays a borrow, and
               the tuple is released once the message is built. */
            PyObject *args = PyObject_GetAttrString(val, "args");
            if (args == NULL) {
                PyErr_Clear();
            } else if (PyTuple_Check(args) && PyTuple_GET_SIZE(args) > 0) {
                text = PyObject_Str(PyTuple_GET_ITEM(args, 0));
            }
            Py_XDECREF(args);
        }
        if (text == NULL) {
            text = PyObject_Str(val);
        }
        if (text != NULL) {
            const char *got = PyUnicode_AsUTF8(text);
            if (got != NULL) {
                msg = got;
            }
        }
        /* The island top level (issue #613, Decision E): an island
           `raise SystemExit(status)` or an uncaught `SystemExit` out of the
           seeded body carries the process status through the closed native
           table, exactly as CPython's own uncaught handler would. A str
           value stays a PS_SYSTEMEXIT message; the last-resort handler
           prints it and exits 1. */
        if (PyErr_GivenExceptionMatches(val, PyExc_SystemExit)) {
            /* CPython's rule on `SystemExit.code`: None exits 0, an int
               (bool included) is the status, anything else prints str(code)
               to stderr and exits 1. The message path flags the record so
               the last-resort handler prints it (issue #642). */
            PyObject *payload = PyObject_GetAttrString(val, "code");
            if (payload == NULL) {
                PyErr_Clear();
            } else if (payload == Py_None) {
                Py_DECREF(payload);
                Py_XDECREF(text);
                Py_XDECREF(typ);
                Py_XDECREF(val);
                Py_XDECREF(tb);
                ps_island_done();
                ps_raise_system_exit(PS_SYSTEMEXIT, 0);
            } else if (PyLong_Check(payload)) {
                int overflow = 0;
                long status = PyLong_AsLongAndOverflow(payload, &overflow);
                if (!overflow && PyErr_Occurred() == NULL) {
                    Py_DECREF(payload);
                    Py_XDECREF(text);
                    Py_XDECREF(typ);
                    Py_XDECREF(val);
                    Py_XDECREF(tb);
                    ps_island_done();
                    ps_raise_system_exit(PS_SYSTEMEXIT, (int64_t)status);
                }
                PyErr_Clear();
                Py_DECREF(payload);
            } else {
                PyObject *shown = PyObject_Str(payload);
                Py_DECREF(payload);
                if (shown != NULL) {
                    Py_XDECREF(text);
                    text = shown;
                    const char *got = PyUnicode_AsUTF8(text);
                    msg = got != NULL ? got : msg;
                } else {
                    PyErr_Clear();
                }
            }
            code = PS_SYSTEMEXIT;
        }
    }
    /* The GIL goes back before the raise unwinds the thread. */
    ps_island_done();
    if (code == PS_SYSTEMEXIT) {
        ps_raise_msg(code, (int64_t)strnlen(msg, 256), msg);
    }
    ps_raise_cstr(code, msg);
}

static PyObject *ps_import(const char *name) {
    PyObject *mod = PyImport_ImportModule(name);
    if (mod == NULL) {
        ps_island_fail();
    }
    return mod;
}

static void ps_take_unicode(PyObject *obj, PsBuf *out) {
    Py_ssize_t n = 0;
    const char *s = PyUnicode_AsUTF8AndSize(obj, &n);
    if (s == NULL) {
        ps_island_fail();
    }
    ps_buf_copy(out, s, (int64_t)n);
}

static void ps_take_bytes(PyObject *obj, PsBuf *out) {
    char *s = NULL;
    Py_ssize_t n = 0;
    if (PyBytes_AsStringAndSize(obj, &s, &n) < 0) {
        ps_island_fail();
    }
    ps_buf_copy(out, s, (int64_t)n);
}

void ps_island_check_output(PsSeq *args, PsBuf *out) {
    PyObject *mod;
    PyObject *fn;
    PyObject *list;
    PyObject *result;
    int64_t i;
    ps_island_ensure();
    list = PyList_New((Py_ssize_t)args->len);
    if (list == NULL) {
        ps_island_fail();
    }
    for (i = 0; i < args->len; i++) {
        PsBuf item;
        PyObject *text;
        memcpy(&item, (char *)args->data + (size_t)i * (size_t)args->elem, sizeof item);
        text = PyUnicode_FromStringAndSize(item.data, (Py_ssize_t)item.len);
        if (text == NULL || PyList_SetItem(list, (Py_ssize_t)i, text) < 0) {
            ps_island_fail();
        }
    }
    mod = ps_import("subprocess");
    fn = PyObject_GetAttrString(mod, "check_output");
    Py_DECREF(mod);
    if (fn == NULL) {
        Py_DECREF(list);
        ps_island_fail();
    }
    result = PyObject_CallFunctionObjArgs(fn, list, NULL);
    Py_DECREF(fn);
    Py_DECREF(list);
    if (result == NULL) {
        ps_island_fail();
    }
    ps_take_bytes(result, out);
    Py_DECREF(result);
    ps_island_done();
}

void ps_island_hostname(PsBuf *out) {
    PyObject *mod;
    PyObject *result;
    ps_island_ensure();
    mod = ps_import("socket");
    result = PyObject_CallMethod(mod, "gethostname", NULL);
    Py_DECREF(mod);
    if (result == NULL) {
        ps_island_fail();
    }
    ps_take_unicode(result, out);
    Py_DECREF(result);
    ps_island_done();
}

int64_t ps_island_threads(void) {
    PyObject *mod;
    PyObject *result;
    long value;
    ps_island_ensure();
    mod = ps_import("threading");
    result = PyObject_CallMethod(mod, "active_count", NULL);
    Py_DECREF(mod);
    if (result == NULL) {
        ps_island_fail();
    }
    value = PyLong_AsLong(result);
    Py_DECREF(result);
    if (value == -1 && PyErr_Occurred()) {
        ps_island_fail();
    }
    ps_island_done();
    return (int64_t)value;
}

void ps_island_thread_name(PsBuf *out) {
    PyObject *mod;
    PyObject *thread;
    PyObject *name;
    ps_island_ensure();
    mod = ps_import("threading");
    thread = PyObject_CallMethod(mod, "current_thread", NULL);
    Py_DECREF(mod);
    if (thread == NULL) {
        ps_island_fail();
    }
    name = PyObject_GetAttrString(thread, "name");
    Py_DECREF(thread);
    if (name == NULL) {
        ps_island_fail();
    }
    ps_take_unicode(name, out);
    Py_DECREF(name);
    ps_island_done();
}

void ps_island_cleandoc(int64_t n, const char *s, PsBuf *out) {
    PyObject *mod;
    PyObject *fn;
    PyObject *text;
    PyObject *result;
    ps_island_ensure();
    mod = ps_import("inspect");
    fn = PyObject_GetAttrString(mod, "cleandoc");
    Py_DECREF(mod);
    if (fn == NULL) {
        ps_island_fail();
    }
    text = PyUnicode_FromStringAndSize(s, (Py_ssize_t)n);
    if (text == NULL) {
        Py_DECREF(fn);
        ps_island_fail();
    }
    result = PyObject_CallFunctionObjArgs(fn, text, NULL);
    Py_DECREF(fn);
    Py_DECREF(text);
    if (result == NULL) {
        ps_island_fail();
    }
    ps_take_unicode(result, out);
    Py_DECREF(result);
    ps_island_done();
}

extern int ps_log_config_state(int64_t *level, const char **fmt, int64_t *fmtlen);

/* basicConfig recorded in the native runtime applies to the island's root
   logger the first time a module-level record crosses, so the two worlds
   read one configuration. The island's own basicConfig carries CPython's
   exact semantics, including the no-op once handlers exist. */
static int ps_island_log_configured = 0;

static void ps_island_log_apply_config(void) {
    int64_t level;
    int64_t fmtlen;
    const char *fmt;
    PyObject *mod;
    PyObject *fn;
    PyObject *args;
    PyObject *kwargs;
    if (ps_island_log_configured) {
        return;
    }
    if (!ps_log_config_state(&level, &fmt, &fmtlen)) {
        /* No explicit basicConfig: the island's convenience call runs the
           implicit one itself, so mark the native side to match. An explicit
           basicConfig after this point is a no-op in both worlds, the same
           rule CPython's handlers-already-exist check gives. */
        extern void ps_log_implicit_config(void);
        ps_log_implicit_config();
        ps_island_log_configured = 1;
        return;
    }
    ps_island_log_configured = 1;
    mod = ps_import("logging");
    fn = PyObject_GetAttrString(mod, "basicConfig");
    Py_DECREF(mod);
    if (fn == NULL) {
        ps_island_fail();
    }
    args = PyTuple_New(0);
    kwargs = PyDict_New();
    PyObject *levelnum = PyLong_FromLongLong(level);
    PyDict_SetItemString(kwargs, "level", levelnum);
    Py_DECREF(levelnum);
    if (fmt != NULL) {
        PyObject *fmtstr = PyUnicode_FromStringAndSize(fmt, (Py_ssize_t)fmtlen);
        PyDict_SetItemString(kwargs, "format", fmtstr);
        Py_DECREF(fmtstr);
    }
    PyObject *result = PyObject_Call(fn, args, kwargs);
    Py_DECREF(fn);
    Py_DECREF(args);
    Py_DECREF(kwargs);
    if (result == NULL) {
        ps_island_fail();
    }
    Py_DECREF(result);
}

static void ps_island_log(const char *level, int64_t n, const char *s) {
    PyObject *mod;
    PyObject *fn;
    PyObject *text;
    PyObject *result;
    ps_island_ensure();
    ps_island_log_apply_config();
    mod = ps_import("logging");
    fn = PyObject_GetAttrString(mod, level);
    Py_DECREF(mod);
    if (fn == NULL) {
        ps_island_fail();
    }
    text = PyUnicode_FromStringAndSize(s, (Py_ssize_t)n);
    if (text == NULL) {
        Py_DECREF(fn);
        ps_island_fail();
    }
    result = PyObject_CallFunctionObjArgs(fn, text, NULL);
    Py_DECREF(fn);
    Py_DECREF(text);
    Py_XDECREF(result);
    if (result == NULL) {
        ps_island_fail();
    }
    ps_island_done();
}

void ps_island_log_info(int64_t n, const char *s) { ps_island_log("info", n, s); }

void ps_island_log_warning(int64_t n, const char *s) { ps_island_log("warning", n, s); }

void ps_island_log_debug(int64_t n, const char *s) { ps_island_log("debug", n, s); }

void ps_island_log_error(int64_t n, const char *s) { ps_island_log("error", n, s); }

void ps_island_log_critical(int64_t n, const char *s) { ps_island_log("critical", n, s); }

/* nativeprobe is a PyInit_* extension over libmix. Embedded CPython loads
   it the same way a normal interpreter does. The direct path is ps_mix.c. */

static int64_t ps_island_mix_call(const char *name, int64_t n, const char *data, int64_t times, int with_times) {
    PyObject *mod;
    PyObject *fn;
    PyObject *buf;
    PyObject *result;
    PyObject *count;
    int64_t value;
    ps_island_ensure();
    mod = ps_import("nativeprobe");
    fn = PyObject_GetAttrString(mod, name);
    Py_DECREF(mod);
    if (fn == NULL) {
        ps_island_fail();
    }
    buf = PyBytes_FromStringAndSize(data, (Py_ssize_t)n);
    if (buf == NULL) {
        Py_DECREF(fn);
        ps_island_fail();
    }
    if (with_times) {
        count = PyLong_FromLongLong(times);
        if (count == NULL) {
            Py_DECREF(fn);
            Py_DECREF(buf);
            ps_island_fail();
        }
        result = PyObject_CallFunctionObjArgs(fn, buf, count, NULL);
        Py_DECREF(count);
    } else {
        result = PyObject_CallFunctionObjArgs(fn, buf, NULL);
    }
    Py_DECREF(fn);
    Py_DECREF(buf);
    if (result == NULL) {
        ps_island_fail();
    }
    value = PyLong_AsLongLong(result);
    Py_DECREF(result);
    if (value == -1 && PyErr_Occurred()) {
        ps_island_fail();
    }
    ps_island_done();
    return value;
}

int64_t ps_island_mix_crc32(int64_t n, const char *data) {
    return ps_island_mix_call("crc32", n, data, 0, 0);
}

int64_t ps_island_mix_crc32_n(int64_t n, const char *data, int64_t times) {
    return ps_island_mix_call("crc32_n", n, data, times, 1);
}

/* The generic trampoline (issue #553): one import, one call and one attribute
   entry point over boxed lowered values, so an untyped PyPI dependency needs
   no per-symbol C shim. The kind codes match the emitter's `%ps.arg` store:

     1 int, 2 float, 3 str, 4 bool, 5 list, 6 bytes, 7 handle (a PyObject*).

   `pad` carries the element kind for a list. Handles are opaque and
   unidirectional: the island owns the object, the side only holds a pointer
   and ends the ownership through `ps_island_free`. */

static int64_t ps_island_elem_size(int32_t pad) {
    /* Nested containers (numpy's 2-D construction is the shape that
       matters): the low byte is the cell kind and a list cell is the
       pointer to the inner sequence, so any pad whose low byte is 5
       measures pointer-sized. The inner element shape rides pad >> 8. */
    if ((pad & 0xff) == 5) {
        return 8;
    }
    switch (pad) {
    case 1:
    case 2:
    case 7:
        return 8;
    case 3:
    case 6:
        return 16;
    case 4:
        return 1;
    }
    return 0;
}

static PyObject *ps_island_from_cell(const void *cell, int32_t pad) {
    if ((pad & 0xff) == 5) {
        /* A nested list cell is the pointer to the inner native sequence;
           the elements decode one pad lane down. */
        PsSeq *inner;
        memcpy(&inner, cell, sizeof inner);
        if (inner == NULL) {
            Py_INCREF(Py_None);
            return Py_None;
        }
        int32_t inner_pad = pad >> 8;
        PyObject *list = PyList_New((Py_ssize_t)inner->len);
        if (list == NULL) {
            return NULL;
        }
        int64_t i;
        for (i = 0; i < inner->len; i++) {
            PyObject *item = ps_island_from_cell((char *)inner->data + (size_t)i * (size_t)inner->elem, inner_pad);
            if (item == NULL || PyList_SetItem(list, (Py_ssize_t)i, item) < 0) {
                Py_XDECREF(item);
                Py_DECREF(list);
                return NULL;
            }
        }
        return list;
    }
    if (pad == 1) {
        int64_t v;
        memcpy(&v, cell, sizeof v);
        return PyLong_FromLongLong(v);
    }
    if (pad == 2) {
        double v;
        memcpy(&v, cell, sizeof v);
        return PyFloat_FromDouble(v);
    }
    if (pad == 3 || pad == 6) {
        PsBuf b;
        memcpy(&b, cell, sizeof b);
        if (pad == 3) {
            return PyUnicode_FromStringAndSize(b.data, (Py_ssize_t)b.len);
        }
        return PyBytes_FromStringAndSize(b.data, (Py_ssize_t)b.len);
    }
    if (pad == 4) {
        return PyBool_FromLong(*(unsigned char *)cell != 0);
    }
    PyErr_Format(PyExc_TypeError, "island cannot marshal list element kind %d", (int)pad);
    return NULL;
}

static PyObject *ps_island_from_arg(const PsArg *arg) {
    switch (arg->kind) {
    case 0:
        /* Positional kind 0 is None (in kwargs, kind 0 marks a ** unpack on
           the key arg, which the kwargs builder consumes before this). */
        Py_INCREF(Py_None);
        return Py_None;
    case 1:
        return PyLong_FromLongLong(arg->i);
    case 2:
        return PyFloat_FromDouble(arg->f);
    case 3:
        return PyUnicode_FromStringAndSize(arg->b.data, (Py_ssize_t)arg->b.len);
    case 4:
        return PyBool_FromLong(arg->i != 0);
    case 6:
        return PyBytes_FromStringAndSize(arg->b.data, (Py_ssize_t)arg->b.len);
    case 7: {
        PyObject *obj = (PyObject *)(uintptr_t)arg->i;
        Py_INCREF(obj);
        return obj;
    }
    case 5: {
        PsSeq *seq = (PsSeq *)(uintptr_t)arg->i;
        PyObject *list = PyList_New((Py_ssize_t)seq->len);
        int64_t i;
        if (list == NULL) {
            return NULL;
        }
        for (i = 0; i < seq->len; i++) {
            PyObject *item = ps_island_from_cell((char *)seq->data + (size_t)i * (size_t)seq->elem, arg->pad);
            if (item == NULL || PyList_SetItem(list, (Py_ssize_t)i, item) < 0) {
                Py_XDECREF(item);
                Py_DECREF(list);
                return NULL;
            }
        }
        return list;
    }
    case 8: {
        PsMap *map = (PsMap *)(uintptr_t)arg->i;
        PyObject *dict = PyDict_New();
        int32_t key_pad = (arg->pad >> 16) & 0xffff;
        int32_t val_pad = arg->pad & 0xffff;
        int64_t i;
        if (dict == NULL) {
            return NULL;
        }
        for (i = 0; i < map->len; i++) {
            char kcell[16];
            char vcell[16];
            ps_map_key_at(map, i, kcell);
            ps_map_val_at(map, i, vcell);
            PyObject *kobj = ps_island_from_cell(kcell, key_pad);
            PyObject *vobj = ps_island_from_cell(vcell, val_pad);
            if (kobj == NULL || vobj == NULL || PyDict_SetItem(dict, kobj, vobj) < 0) {
                Py_XDECREF(kobj);
                Py_XDECREF(vobj);
                Py_DECREF(dict);
                return NULL;
            }
            Py_DECREF(kobj);
            Py_DECREF(vobj);
        }
        return dict;
    }
    }
    PyErr_Format(PyExc_TypeError, "island cannot marshal argument kind %d", (int)arg->kind);
    return NULL;
}

static void ps_island_set_cell(char *cell, PyObject *obj, int32_t pad) {
    if ((pad & 0xff) == 5) {
        /* A nested list marshals elementwise into its own native sequence;
           the outer cell keeps the pointer. */
        if (!PyList_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island element is %s, not list", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        int32_t inner_pad = pad >> 8;
        int64_t inner_size = ps_island_elem_size(inner_pad);
        if (inner_size == 0) {
            PyErr_Format(PyExc_TypeError, "island cannot marshal nested list element pad %d", (int)inner_pad);
            ps_island_fail();
        }
        Py_ssize_t count = PyList_GET_SIZE(obj);
        PsSeq *inner = ps_seq_new(inner_size, (int64_t)count);
        Py_ssize_t i;
        for (i = 0; i < count; i++) {
            char icell[16];
            memset(icell, 0, sizeof icell);
            ps_island_set_cell(icell, PyList_GET_ITEM(obj, i), inner_pad);
            ps_seq_set(inner, (int64_t)i, icell);
        }
        memcpy(cell, &inner, sizeof inner);
        return;
    }
    if (pad == 1) {
        if (!PyLong_Check(obj) || PyBool_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island element is %s, not int", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        int64_t v = PyLong_AsLongLong(obj);
        if (v == -1 && PyErr_Occurred()) {
            ps_island_fail();
        }
        memcpy(cell, &v, sizeof v);
        return;
    }
    if (pad == 2) {
        if (!PyFloat_Check(obj) && !PyLong_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island element is %s, not float", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        double v = PyFloat_AsDouble(obj);
        if (v == -1.0 && PyErr_Occurred()) {
            ps_island_fail();
        }
        memcpy(cell, &v, sizeof v);
        return;
    }
    if (pad == 3 || pad == 6) {
        if (pad == 3 && !PyUnicode_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island element is %s, not str", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        if (pad == 6 && !PyBytes_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island element is %s, not bytes", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        PsBuf b;
        if (pad == 3) {
            ps_take_unicode(obj, &b);
        } else {
            ps_take_bytes(obj, &b);
        }
        memcpy(cell, &b, sizeof b);
        return;
    }
    if (pad == 4) {
        if (!PyBool_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island element is %s, not bool", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        *(unsigned char *)cell = (obj == Py_True);
        return;
    }
    PyErr_Format(PyExc_TypeError, "island cannot marshal element kind %d", (int)pad);
    ps_island_fail();
}

static void ps_island_set_arg(PyObject *obj, int32_t want, int32_t pad, PsArg *out) {
    memset(out, 0, sizeof *out);
    out->kind = want;
    out->pad = pad;
    if (want == 1) {
        if (!PyLong_Check(obj) || PyBool_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island value is %s, not int", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        int64_t v = PyLong_AsLongLong(obj);
        if (v == -1 && PyErr_Occurred()) {
            ps_island_fail();
        }
        out->i = v;
        return;
    }
    if (want == 2) {
        if (!PyFloat_Check(obj) && !PyLong_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island value is %s, not float", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        double v = PyFloat_AsDouble(obj);
        if (v == -1.0 && PyErr_Occurred()) {
            ps_island_fail();
        }
        out->f = v;
        return;
    }
    if (want == 3) {
        if (!PyUnicode_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island value is %s, not str", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        ps_take_unicode(obj, &out->b);
        return;
    }
    if (want == 6) {
        if (!PyBytes_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island value is %s, not bytes", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        ps_take_bytes(obj, &out->b);
        return;
    }
    if (want == 4) {
        if (!PyBool_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island value is %s, not bool", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        out->i = (obj == Py_True);
        return;
    }
    if (want == 7) {
        out->i = (int64_t)(uintptr_t)obj;
        return;
    }
    if (want == 5) {
        if (!PyList_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island value is %s, not list", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        Py_ssize_t count = PyList_GET_SIZE(obj);
        int64_t elem = ps_island_elem_size(pad);
        if (elem == 0) {
            PyErr_Format(PyExc_TypeError, "island cannot marshal list element kind %d", (int)pad);
            ps_island_fail();
        }
        PsSeq *seq = ps_seq_new(elem, (int64_t)count);
        for (Py_ssize_t i = 0; i < count; i++) {
            char cell[16];
            PyObject *item = PyList_GET_ITEM(obj, i);
            ps_island_set_cell(cell, item, pad);
            ps_seq_set(seq, (int64_t)i, cell);
        }
        out->i = (int64_t)(uintptr_t)seq;
        return;
    }
    if (want == 8) {
        if (!PyDict_Check(obj)) {
            PyErr_Format(PyExc_TypeError, "island value is %s, not dict", Py_TYPE(obj)->tp_name);
            ps_island_fail();
        }
        int32_t key_pad = (pad >> 16) & 0xffff;
        int32_t val_pad = pad & 0xffff;
        int64_t key_size = ps_island_elem_size(key_pad);
        int64_t val_size = ps_island_elem_size(val_pad);
        if (key_size == 0 || val_size == 0) {
            PyErr_Format(PyExc_TypeError, "island cannot marshal dict with key kind %d, val kind %d", (int)key_pad, (int)val_pad);
            ps_island_fail();
        }
        int32_t key_kind = (key_pad == 1 ? 1 : 2);
        Py_ssize_t count = PyDict_Size(obj);
        PsMap *map = ps_map_new(key_kind, key_size, val_size, (int64_t)count);
        PyObject *key_obj;
        PyObject *val_obj;
        Py_ssize_t pos = 0;
        while (PyDict_Next(obj, &pos, &key_obj, &val_obj)) {
            char kcell[16];
            char vcell[16];
            ps_island_set_cell(kcell, key_obj, key_pad);
            ps_island_set_cell(vcell, val_obj, val_pad);
            ps_map_put(map, kcell, vcell);
        }
        out->i = (int64_t)(uintptr_t)map;
        return;
    }
    PyErr_Format(PyExc_TypeError, "island cannot marshal result kind %d", (int)want);
    ps_island_fail();
}

void *ps_island_import(int64_t n, const char *name) {
    PyObject *modname;
    PyObject *mod;
    ps_island_ensure();
    modname = PyUnicode_FromStringAndSize(name, (Py_ssize_t)n);
    if (modname == NULL) {
        ps_island_fail();
    }
    mod = PyImport_Import(modname);
    Py_DECREF(modname);
    if (mod == NULL) {
        ps_island_fail();
    }
    ps_island_done();
    return mod;
}

static PyObject *ps_island_build_args(int64_t nargs, const PsArg *args) {
    int has_starred = 0;
    int64_t i;
    for (i = 0; i < nargs; i++) {
        if ((args[i].kind & 0x100) != 0) {
            has_starred = 1;
            break;
        }
    }
    if (!has_starred) {
        PyObject *tuple = PyTuple_New((Py_ssize_t)nargs);
        if (tuple == NULL) {
            return NULL;
        }
        for (i = 0; i < nargs; i++) {
            PyObject *item = ps_island_from_arg(&args[i]);
            if (item == NULL || PyTuple_SetItem(tuple, (Py_ssize_t)i, item) < 0) {
                Py_XDECREF(item);
                Py_DECREF(tuple);
                return NULL;
            }
        }
        return tuple;
    }
    PyObject *list = PyList_New(0);
    if (list == NULL) {
        return NULL;
    }
    for (i = 0; i < nargs; i++) {
        if ((args[i].kind & 0x100) != 0) {
            PsArg base = args[i];
            base.kind &= ~0x100;
            PyObject *seq = ps_island_from_arg(&base);
            if (seq == NULL) {
                Py_DECREF(list);
                return NULL;
            }
            PyObject *iter = PyObject_GetIter(seq);
            Py_DECREF(seq);
            if (iter == NULL) {
                Py_DECREF(list);
                return NULL;
            }
            PyObject *sub;
            while ((sub = PyIter_Next(iter)) != NULL) {
                if (PyList_Append(list, sub) < 0) {
                    Py_DECREF(sub);
                    Py_DECREF(iter);
                    Py_DECREF(list);
                    return NULL;
                }
                Py_DECREF(sub);
            }
            Py_DECREF(iter);
            if (PyErr_Occurred()) {
                Py_DECREF(list);
                return NULL;
            }
        } else {
            PyObject *item = ps_island_from_arg(&args[i]);
            if (item == NULL) {
                Py_DECREF(list);
                return NULL;
            }
            if (PyList_Append(list, item) < 0) {
                Py_DECREF(item);
                Py_DECREF(list);
                return NULL;
            }
            Py_DECREF(item);
        }
    }
    PyObject *tuple = PyList_AsTuple(list);
    Py_DECREF(list);
    return tuple;
}

static PyObject *ps_island_build_kwargs(int64_t nkw, const PsArg *kws) {
    if (nkw == 0 || kws == NULL) {
        return NULL;
    }
    PyObject *kwdict = PyDict_New();
    if (kwdict == NULL) {
        return NULL;
    }
    int64_t i;
    for (i = 0; i < nkw; i++) {
        const PsArg *k_arg = &kws[2 * i];
        const PsArg *v_arg = &kws[2 * i + 1];
        if (k_arg->kind == 0) {
            PyObject *d = ps_island_from_arg(v_arg);
            if (d == NULL) {
                Py_DECREF(kwdict);
                return NULL;
            }
            if (PyDict_Update(kwdict, d) < 0) {
                Py_DECREF(d);
                Py_DECREF(kwdict);
                return NULL;
            }
            Py_DECREF(d);
        } else {
            PyObject *key = ps_island_from_arg(k_arg);
            PyObject *val = ps_island_from_arg(v_arg);
            if (key == NULL || val == NULL) {
                Py_XDECREF(key);
                Py_XDECREF(val);
                Py_DECREF(kwdict);
                return NULL;
            }
            if (PyDict_SetItem(kwdict, key, val) < 0) {
                Py_DECREF(key);
                Py_DECREF(val);
                Py_DECREF(kwdict);
                return NULL;
            }
            Py_DECREF(key);
            Py_DECREF(val);
        }
    }
    return kwdict;
}

void *ps_island_call(void *handle, int64_t n, const char *name, int64_t nargs, const PsArg *args, int64_t nkw, const PsArg *kws) {
    PyObject *target = (PyObject *)handle;
    PyObject *name_obj;
    PyObject *fn;
    PyObject *tuple;
    PyObject *kwdict;
    PyObject *result;
    ps_island_ensure();
    name_obj = PyUnicode_FromStringAndSize(name, (Py_ssize_t)n);
    if (name_obj == NULL) {
        ps_island_fail();
    }
    fn = PyObject_GetAttr(target, name_obj);
    Py_DECREF(name_obj);
    if (fn == NULL) {
        ps_island_fail();
    }
    tuple = ps_island_build_args(nargs, args);
    if (tuple == NULL) {
        Py_DECREF(fn);
        ps_island_fail();
    }
    kwdict = ps_island_build_kwargs(nkw, kws);
    if (kwdict == NULL && PyErr_Occurred()) {
        Py_DECREF(fn);
        Py_DECREF(tuple);
        ps_island_fail();
    }
    result = PyObject_Call(fn, tuple, kwdict);
    Py_DECREF(fn);
    Py_DECREF(tuple);
    Py_XDECREF(kwdict);
    if (result == NULL) {
        ps_island_fail();
    }
    ps_island_done();
    return result;
}

void ps_island_getattr(void *handle, int64_t n, const char *name, int32_t want, int32_t pad, PsArg *out) {
    PyObject *target = (PyObject *)handle;
    PyObject *name_obj;
    PyObject *value;
    ps_island_ensure();
    name_obj = PyUnicode_FromStringAndSize(name, (Py_ssize_t)n);
    if (name_obj == NULL) {
        ps_island_fail();
    }
    value = PyObject_GetAttr(target, name_obj);
    Py_DECREF(name_obj);
    if (value == NULL) {
        ps_island_fail();
    }
    ps_island_set_arg(value, want, pad, out);
    if (want != 7) {
        Py_DECREF(value);
    }
    ps_island_done();
}

void ps_island_call_value(void *handle, int64_t n, const char *name, int64_t nargs, const PsArg *args, int64_t nkw, const PsArg *kws, int32_t want, int32_t pad, PsArg *out) {
    PyObject *result = (PyObject *)ps_island_call(handle, n, name, nargs, args, nkw, kws);
    ps_island_ensure();
    ps_island_set_arg(result, want, pad, out);
    if (want != 7) {
        Py_DECREF(result);
    }
    ps_island_done();
}

void ps_island_unmarshal(void *handle, int32_t want, int32_t pad, PsArg *out) {
    PyObject *target = (PyObject *)handle;
    ps_island_ensure();
    if (target == NULL) {
        ps_island_fail();
    }
    ps_island_set_arg(target, want, pad, out);
    ps_island_done();
}

void ps_island_free(void *handle) {
    if (handle == NULL) {
        return;
    }
    ps_island_ensure();
    Py_DECREF((PyObject *)handle);
    ps_island_done();
}

/* The boxed per-definition tier (issue #612): the user's own module text is
   exec'd once into a namespace owned here, and every fenced definition is
   called by name through this trampoline beside ps_island_call. The source
   is a NUL-terminated UTF-8 global the emitter formats; `main_guard` is
   false while the seeding exec runs so `if __name__ == "__main__":` inside
   the island text does not fire (the entry shim invokes the entry itself). */

static PyObject *ps_island_ns = NULL;

/* Mirror the process argv the native runtime already holds (ps_argv_init)
   into sys.argv, so `sys.argv` reads inside island functions see the real
   arguments (issue #635). The island top-level seed does the same thing
   inline; this shared helper exists because the per-definition seed used
   here runs after the native main's ps_argv_init, and the embedded
   interpreter otherwise keeps the CPython default `['']`.

   `argv0_override`, when not NULL and not empty, replaces the mirrored
   argv[0] (and becomes argv[0] outright when the process argv is empty):
   the island top level seeds it with the source path (issue #711), so a
   script that reads `sys.argv[0]` or lets argparse derive its default
   `prog` sees the source name (`binary_size.py`) — the value CPython
   records for `python binary_size.py` — instead of the emitted binary's
   basename, which loses the `.py` suffix. `first` is the process-argv
   index the mirror starts at: a `-c` child mirrors only the tail after
   the payload, CPython's own `['-c', *rest]` argv shape. */
static void ps_island_seed_argv(const char *argv0_override, int64_t first) {
    PyObject *sys = PyImport_ImportModule("sys");
    if (sys == NULL) {
        PyErr_Clear();
        return;
    }
    PsSeq *argv_seq = ps_argv_get();
    PyObject *argv_list = PyList_New(0);
    if (argv_list != NULL) {
        int64_t i;
        int64_t n = argv_seq != NULL ? argv_seq->len : 0;
        if (n <= first && argv0_override != NULL && argv0_override[0] != '\0') {
            n = first + 1; /* the override alone becomes argv[0] */
        }
        for (i = first; i < n; i++) {
            PyObject *item = NULL;
            if (i == first && argv0_override != NULL && argv0_override[0] != '\0') {
                item = PyUnicode_DecodeUTF8(argv0_override, (Py_ssize_t)strlen(argv0_override), "strict");
            } else {
                PsBuf *b = (PsBuf *)argv_seq->data + i;
                item = PyUnicode_DecodeUTF8(b->data, (Py_ssize_t)b->len, "strict");
            }
            if (item == NULL || PyList_Append(argv_list, item) < 0) {
                Py_XDECREF(item);
                Py_DECREF(argv_list);
                argv_list = NULL;
                break;
            }
            Py_DECREF(item);
        }
        if (argv_list != NULL) {
            PyObject_SetAttrString(sys, "argv", argv_list);
            Py_DECREF(argv_list);
        }
    }
    Py_DECREF(sys);
    PyErr_Clear();
}

/* The seed namespace is a real module object registered in `sys.modules`
   (issue #689): `pickle` and `multiprocessing` resolve island functions
   through `<module>.__dict__`, so an exec'd plain dict leaves every island
   function unpicklable ("it's not found as __main__.worker"). The module
   carries the seed's `__name__` (`__pyscriptc_island__`), so a failed
   re-import names the island instead of a phantom file. */
static PyObject *ps_island_seed_module(const char *name) {
    PyObject *module = NULL;
    PyObject *sys = NULL;
    PyObject *modules;
    module = PyImport_AddModule(name);
    if (module == NULL) {
        return NULL;
    }
    Py_INCREF(module);
    sys = PyImport_ImportModule("sys");
    modules = sys != NULL ? PyObject_GetAttrString(sys, "modules") : NULL;
    if (modules == NULL || PyDict_SetItemString(modules, name, module) < 0) {
        Py_XDECREF(modules);
        Py_XDECREF(sys);
        Py_DECREF(module);
        return NULL;
    }
    Py_XDECREF(modules);
    Py_XDECREF(sys);
    return module;
}

static int ps_island_seed(int64_t n, const char *source) {
    PyObject *text = PyUnicode_DecodeUTF8(source, (Py_ssize_t)n, "strict");
    PyObject *builtins = NULL;
    PyObject *main_name = NULL;
    PyObject *module = NULL;
    PyObject *result = NULL;
    if (text == NULL) {
        return -1;
    }
    module = ps_island_seed_module("__pyscriptc_island__");
    if (module == NULL) {
        Py_DECREF(text);
        return -1;
    }
    /* Fresh module each seed: a stale `__dict__` from an earlier unit would
       satisfy lookups that should fail. */
    PyDict_Clear(PyModule_GetDict(module));
    ps_island_ns = PyModule_GetDict(module);
    builtins = PyImport_ImportModule("builtins");
    if (builtins == NULL || PyDict_SetItemString(ps_island_ns, "__builtins__", builtins) < 0) {
        Py_XDECREF(builtins);
        Py_DECREF(text);
        Py_DECREF(module);
        return -1;
    }
    Py_DECREF(builtins);
    /* `__name__` is not `"__main__"` while the seeding exec runs, so the
       script's main guard stays closed; `ps_island_fn_name` rewrites it
       before the entry shim runs the entry. */
    main_name = PyUnicode_FromString("__pyscriptc_island__");
    if (main_name == NULL || PyDict_SetItemString(ps_island_ns, "__name__", main_name) < 0) {
        Py_XDECREF(main_name);
        Py_DECREF(text);
        Py_DECREF(module);
        return -1;
    }
    Py_DECREF(main_name);
    /* Mirror the process argv into sys.argv (issue #635) so island
       functions see the same arguments the native side recorded. */
    ps_island_seed_argv(NULL, 0);
    result = PyRun_String(PyUnicode_AsUTF8(text) != NULL ? PyUnicode_AsUTF8(text) : "",
                          Py_file_input, ps_island_ns, ps_island_ns);
    Py_DECREF(text);
    Py_DECREF(module);
    if (result == NULL) {
        return -1;
    }
    Py_DECREF(result);
    return 0;
}

/* The compat veneer carry (issue #2754): an islanded module execs the
   original source under embedded CPython, and that source can still spell
   `from pyscriptc import parse` - the compile-time veneer the native tree
   erased. Embedded CPython ships no `pyscriptc` module, so the seed would
   die at startup with ModuleNotFoundError. The compiler embeds the facade
   and its pure-Python veneer modules as data and registers them here
   before any seed runs: one real module object in `sys.modules` per
   veneer name, in dependency order, so the facade's lazy import resolves
   against the carried copies. A veneer whose exec fails (an optional
   stdlib piece missing from the host interpreter, the way `_runtime_db`
   wants sqlite3) drops out of `sys.modules` again: the import then fails
   at use time exactly the way CPython's own missing module would, never
   at startup. */
void ps_island_veneer(int64_t nn, const char *name, int64_t sn, const char *source) {
    PyObject *name_obj;
    PyObject *text;
    PyObject *module;
    PyObject *result;
    ps_island_ensure();
    name_obj = PyUnicode_DecodeUTF8(name, (Py_ssize_t)nn, "strict");
    if (name_obj == NULL) {
        ps_island_fail();
    }
    module = ps_island_seed_module(PyUnicode_AsUTF8(name_obj));
    Py_DECREF(name_obj);
    if (module == NULL) {
        ps_island_fail();
    }
    text = PyUnicode_DecodeUTF8(source, (Py_ssize_t)sn, "strict");
    if (text == NULL) {
        Py_DECREF(module);
        ps_island_fail();
    }
    result = PyRun_String(PyUnicode_AsUTF8(text), Py_file_input,
                          PyModule_GetDict(module), PyModule_GetDict(module));
    Py_DECREF(text);
    if (result == NULL) {
        PyObject *sys;
        PyObject *modules;
        PyErr_Clear();
        sys = PyImport_ImportModule("sys");
        modules = sys != NULL ? PyObject_GetAttrString(sys, "modules") : NULL;
        if (modules != NULL) {
            PyDict_DelItemString(modules, PyModule_GetName(module));
            Py_DECREF(modules);
        }
        Py_XDECREF(sys);
        Py_DECREF(module);
        ps_island_done();
        return;
    }
    Py_DECREF(result);
    Py_DECREF(module);
    ps_island_done();
}

void ps_island_fn_seed(int64_t n, const char *source) {
    ps_island_ensure();
    if (ps_island_seed(n, source) < 0) {
        ps_island_fail();
    }
    ps_island_done();
}

/* The per-module plane split: one island namespace per program module.
   The seed of a fenced module execs into its own module object (registered
   in `sys.modules` under the program module's real name, so `__name__`,
   pickle and re-import failures behave), and a native caller reaches its
   definitions through ps_island_mod_fn_invoke beside the single-namespace
   ps_island_fn_invoke. The registry is a plain dict keyed by module name;
   a re-seed clears the namespace like the single-namespace seed does. */

static PyObject *ps_island_mod_ns(int64_t n, const char *name, int create) {
    PyObject *name_obj;
    PyObject *modules = NULL;
    PyObject *sys = NULL;
    PyObject *module = NULL;
    PyObject *dict = NULL;
    PyObject *builtins = NULL;
    name_obj = PyUnicode_DecodeUTF8(name, (Py_ssize_t)n, "strict");
    if (name_obj == NULL) {
        return NULL;
    }
    sys = PyImport_ImportModule("sys");
    if (sys != NULL) {
        modules = PyObject_GetAttrString(sys, "modules");
    }
    if (modules != NULL) {
        module = PyDict_GetItemWithError(modules, name_obj);
        Py_XINCREF(module);
    }
    if (module == NULL && PyErr_Occurred()) {
        goto fail;
    }
    PyErr_Clear();
    if (module == NULL) {
        if (!create) {
            PyErr_Format(PyExc_NameError, "island module %s is not seeded", name);
            goto fail;
        }
        module = ps_island_add_module(name_obj);
        if (module == NULL) {
            goto fail;
        }
        Py_INCREF(module);
        if (modules != NULL && PyDict_SetItem(modules, name_obj, module) < 0) {
            goto fail;
        }
    }
    dict = PyModule_GetDict(module);
    Py_INCREF(dict);
    if (create) {
        PyDict_Clear(dict);
        builtins = PyImport_ImportModule("builtins");
        if (builtins == NULL || PyDict_SetItemString(dict, "__builtins__", builtins) < 0) {
            Py_CLEAR(dict);
        }
        Py_XDECREF(builtins);
    }
fail:
    Py_XDECREF(module);
    Py_XDECREF(modules);
    Py_XDECREF(sys);
    Py_DECREF(name_obj);
    return dict;
}

extern void ps_data_rebase(int64_t pn, const char *path, int64_t rn, const char *root, int64_t progn,
                           const char *prog, PsBuf *out);

void ps_island_mod_seed(int64_t mod_n, const char *mod, int64_t src_n, const char *source, int64_t path_n,
                        const char *path, int64_t root_n, const char *root, int64_t prog_n, const char *prog) {
    PyObject *text = NULL;
    PyObject *dict = NULL;
    PyObject *name_obj = NULL;
    PyObject *result = NULL;
    ps_island_ensure();
    dict = ps_island_mod_ns(mod_n, mod, 1);
    if (dict == NULL) {
        ps_island_fail();
    }
    text = PyUnicode_DecodeUTF8(source, (Py_ssize_t)src_n, "strict");
    if (text == NULL) {
        Py_DECREF(dict);
        ps_island_fail();
    }
    /* `__name__` is the program module's real name while the seed execs: a
       script's main guard stays closed and the definitions resolve their
       globals here. */
    name_obj = PyUnicode_DecodeUTF8(mod, (Py_ssize_t)mod_n, "strict");
    if (name_obj == NULL || PyDict_SetItemString(dict, "__name__", name_obj) < 0) {
        Py_XDECREF(name_obj);
        Py_DECREF(text);
        Py_DECREF(dict);
        ps_island_fail();
    }
    Py_DECREF(name_obj);
    /* `__file__` is the module's source path, rebased onto the staged data
       tree when the binary relocated beside one - the same answer the
       native lane's frozen paths give, so a module-level or in-function
       `Path(__file__)` resolves its siblings whichever lane the reader
       runs in. Without it the seed exec died with a NameError on any
       module that reads the dunder (the whole-program island imports
       through the real machinery, which sets it; the per-module seed
       execs the source directly). */
    if (path != NULL && path_n > 0) {
        const char *fdata = path;
        int64_t flen = path_n;
        PsBuf rebased;
        if (root != NULL && root_n > 0) {
            ps_data_rebase(path_n, path, root_n, root, prog_n, prog, &rebased);
            fdata = rebased.data;
            flen = rebased.len;
        }
        PyObject *file_obj = PyUnicode_DecodeUTF8(fdata, (Py_ssize_t)flen, "strict");
        if (file_obj == NULL || PyDict_SetItemString(dict, "__file__", file_obj) < 0) {
            Py_XDECREF(file_obj);
            Py_DECREF(text);
            Py_DECREF(dict);
            ps_island_fail();
        }
        Py_DECREF(file_obj);
    }
    ps_island_seed_argv(NULL, 0);
    result = PyRun_String(PyUnicode_AsUTF8(text) != NULL ? PyUnicode_AsUTF8(text) : "",
                          Py_file_input, dict, dict);
    Py_DECREF(text);
    if (result == NULL) {
        Py_DECREF(dict);
        ps_island_fail();
    }
    Py_DECREF(result);
    Py_DECREF(dict);
    ps_island_done();
}

static PyObject *ps_island_mod_fn(int64_t mod_n, const char *mod, int64_t n, const char *name) {
    PyObject *dict;
    PyObject *name_obj;
    PyObject *fn;
    dict = ps_island_mod_ns(mod_n, mod, 0);
    if (dict == NULL) {
        ps_island_fail();
    }
    name_obj = PyUnicode_DecodeUTF8(name, (Py_ssize_t)n, "strict");
    if (name_obj == NULL) {
        Py_DECREF(dict);
        ps_island_fail();
    }
    fn = PyDict_GetItemWithError(dict, name_obj);
    Py_DECREF(name_obj);
    if (fn == NULL) {
        if (!PyErr_Occurred()) {
            PyErr_Format(PyExc_NameError, "island function %s.%s is not defined", mod, name);
        }
        Py_DECREF(dict);
        ps_island_fail();
    }
    Py_INCREF(fn);
    Py_DECREF(dict);
    return fn;
}

void *ps_island_mod_fn_invoke(int64_t mod_n, const char *mod, int64_t n, const char *name, int64_t nargs, const PsArg *args, int64_t nkw, const PsArg *kws) {
    PyObject *fn;
    PyObject *tuple;
    PyObject *kwdict;
    PyObject *result;
    ps_island_ensure();
    fn = ps_island_mod_fn(mod_n, mod, n, name);
    tuple = ps_island_build_args(nargs, args);
    if (tuple == NULL) {
        Py_DECREF(fn);
        ps_island_fail();
    }
    kwdict = ps_island_build_kwargs(nkw, kws);
    if (kwdict == NULL && PyErr_Occurred()) {
        Py_DECREF(fn);
        Py_DECREF(tuple);
        ps_island_fail();
    }
    result = PyObject_Call(fn, tuple, kwdict);
    Py_DECREF(fn);
    Py_DECREF(tuple);
    Py_XDECREF(kwdict);
    if (result == NULL) {
        ps_island_fail();
    }
    ps_island_done();
    return result;
}

void ps_island_mod_fn_invoke_value(int64_t mod_n, const char *mod, int64_t n, const char *name, int64_t nargs, const PsArg *args, int64_t nkw, const PsArg *kws, int32_t want, int32_t pad, PsArg *out) {
    PyObject *result = (PyObject *)ps_island_mod_fn_invoke(mod_n, mod, n, name, nargs, args, nkw, kws);
    ps_island_ensure();
    ps_island_set_arg(result, want, pad, out);
    if (want != 7) {
        Py_DECREF(result);
    }
    ps_island_done();
}

void *ps_island_mod_def_handle(int64_t mod_n, const char *mod, int64_t n, const char *name) {
    PyObject *fn;
    ps_island_ensure();
    fn = ps_island_mod_fn(mod_n, mod, n, name);
    ps_island_done();
    return fn;
}

/* The program island's precompiled code cache (issue #782): one blob of
   zlib-compressed marshalled code objects the compiler built at compile
   time, registered under `__pyscriptc_seedcache__.codes` before the seed
   execs. The bootstrap validates the header (CPython magic, checksum) and
   unmarshals lazily per module; a missing or invalid blob leaves the
   bootstrap compiling source exactly as before. Runs once, at main, before
   the seed. */
void ps_island_codecache(int64_t n, const char *blob) {
    PyObject *bytes;
    PyObject *module;
    ps_island_ensure();
    bytes = PyBytes_FromStringAndSize(blob, (Py_ssize_t)n);
    if (bytes == NULL) {
        ps_island_fail();
    }
    module = PyImport_AddModule("__pyscriptc_seedcache__");
    if (module == NULL || PyModule_AddObjectRef(module, "codes", bytes) < 0) {
        Py_XDECREF(bytes);
        ps_island_fail();
    }
    Py_DECREF(bytes);
    ps_island_done();
}

static int ps_buf_contains(const PsBuf *b, const char *needle) {
    int64_t nl = (int64_t)strlen(needle);
    int64_t i;
    if (b->data == NULL || b->len < nl) {
        return 0;
    }
    for (i = 0; i + nl <= b->len; i++) {
        if (memcmp(b->data + i, needle, (size_t)nl) == 0) {
            return 1;
        }
    }
    return 0;
}

/* Issue #690: `sys.executable` is this binary (issue #688), so every
   multiprocessing helper child - the spawn re-exec, the forkserver, the
   resource tracker - runs it as `binary -c PAYLOAD ...`. Detect that
   shape: a `-c` argument whose payload names multiprocessing. Returns the
   ps_argv index of the payload argument, or -1 when this run is the
   program itself, including a user `-c` that does not touch
   multiprocessing (a compiled CLI keeps taking the flag for itself). */
static int64_t ps_island_mp_child(void) {
    PsSeq *argv_seq = ps_argv_get();
    int64_t i;
    if (argv_seq == NULL) {
        return -1;
    }
    for (i = 1; i + 1 < argv_seq->len; i++) {
        PsBuf *flag = (PsBuf *)argv_seq->data + i;
        if (flag->len == 2 && memcmp(flag->data, "-c", 2) == 0 &&
            ps_buf_contains((PsBuf *)argv_seq->data + i + 1, "multiprocessing")) {
            return i + 1;
        }
    }
    return -1;
}

/* The island top level (issue #613): the seed is the module's own source,
   so the exec runs with `__name__` set to `__main__` - the script's own
   main guard fires island-side, exactly once, and `raise SystemExit(...)`
   out of the body delivers the process status through ps_island_fail.
   `path` seeds `__file__` (a Path-global script resolves its data files
   through it); it may be NULL. The native entry never runs when this seed
   is present: it IS the program. */
static void ps_island_top_seed_common(PyObject *text, int64_t path_n, const char *path, int32_t package_mode) {
    PyObject *builtins = NULL;
    PyObject *main_name = NULL;
    PyObject *island_name = NULL;
    PyObject *file_name = NULL;
    PyObject *module = NULL;
    PyObject *main_module = NULL;
    PyObject *result = NULL;
    /* Issue #690: -1 for a normal run, else the ps_argv index of the `-c`
       payload that names multiprocessing - the spawn re-exec, forkserver
       or resource tracker running this binary as `sys.executable`. */
    int64_t c_arg = -1;
    if (text == NULL) {
        ps_island_fail();
    }
    c_arg = ps_island_mp_child();
    /* Issue #689: exec into the real `__main__` module registered in
       `sys.modules`, the way `runpy` seeds a script: the whole program runs
       in this one seed, so pickle must resolve functions out of
       `sys.modules["__main__"]` while it runs. `__pyscriptc_island__`
       aliases the same module object, so a failed re-import names the
       island instead of a phantom `__main__` file. */
    main_module = ps_island_seed_module("__main__");
    if (main_module == NULL) {
        Py_DECREF(text);
        ps_island_fail();
    }
    module = main_module;
    Py_INCREF(module);
    {
        PyObject *sys_mods = NULL;
        PyObject *sysm = PyImport_ImportModule("sys");
        island_name = PyUnicode_FromString("__pyscriptc_island__");
        if (sysm != NULL) {
            sys_mods = PyObject_GetAttrString(sysm, "modules");
        }
        if (island_name == NULL || sys_mods == NULL ||
            PyDict_SetItem(sys_mods, island_name, main_module) < 0) {
            Py_XDECREF(sys_mods);
            Py_XDECREF(sysm);
            Py_XDECREF(island_name);
            Py_DECREF(module);
            Py_DECREF(main_module);
            Py_DECREF(text);
            ps_island_fail();
        }
        Py_DECREF(sys_mods);
        Py_XDECREF(sysm);
        Py_DECREF(island_name);
    }
    PyDict_Clear(PyModule_GetDict(module));
    ps_island_ns = PyModule_GetDict(module);
    builtins = PyImport_ImportModule("builtins");
    if (builtins == NULL || PyDict_SetItemString(ps_island_ns, "__builtins__", builtins) < 0) {
        Py_XDECREF(builtins);
        Py_DECREF(text);
        ps_island_fail();
    }
    Py_DECREF(builtins);
    /* Issue #690: a multiprocessing child re-imports `__main__` as
       `__mp_main__` (runpy's `run_name`): the seed populates
       `sys.modules["__main__"]` under that name so the top level's
       `if __name__ == "__main__"` guard stays closed, exactly as
       `runpy.run_path` leaves it in a spawned child under CPython. */
    main_name = PyUnicode_FromString(c_arg >= 0 ? "__mp_main__" : "__main__");
    if (main_name == NULL || PyDict_SetItemString(ps_island_ns, "__name__", main_name) < 0) {
        Py_XDECREF(main_name);
        Py_DECREF(main_module);
        Py_DECREF(module);
        Py_DECREF(text);
        ps_island_fail();
    }
    Py_DECREF(main_name);
    /* multiprocessing's spawn/forkserver bootstrapping reads
       `__main__.__spec__`; a plain script has `None` there, and a missing
       attribute breaks the bootstrap differently. */
    PyDict_SetItemString(ps_island_ns, "__spec__", Py_None);
    if (path != NULL) {
        file_name = PyUnicode_DecodeUTF8(path, (Py_ssize_t)path_n, "strict");
        if (file_name == NULL || PyDict_SetItemString(ps_island_ns, "__file__", file_name) < 0) {
            Py_XDECREF(file_name);
            Py_DECREF(main_module);
            Py_DECREF(module);
            Py_DECREF(text);
            ps_island_fail();
        }
        Py_DECREF(file_name);
    }
    if (c_arg >= 0) {
        /* The child is the re-import: `__main__` is already the module the
           spawn fixup would build, so it registers under `__mp_main__` too
           and `__file__` normalizes the way the parent's
           `init_main_from_path` does (`normpath`, absolutized). `prepare`
           then sees the same path and skips its re-import fixup, and the
           pickled target resolves out of the seeded module - the embedded
           source, never a file on disk. */
        result = PyRun_String(
            "import sys as _ps_sys, os as _ps_os\n"
            "_ps_sys.modules[\"__mp_main__\"] = _ps_sys.modules[\"__main__\"]\n"
            "if \"__file__\" in globals():\n"
            "    __file__ = _ps_os.path.normpath(_ps_os.path.abspath(__file__))\n"
            "del _ps_sys, _ps_os\n",
            Py_file_input, ps_island_ns, ps_island_ns);
        if (result == NULL) {
            Py_DECREF(main_module);
            Py_DECREF(module);
            Py_DECREF(text);
            ps_island_fail();
        }
        Py_DECREF(result);
        result = NULL;
    }
    /* sys.argv mirrors the process argv the native runtime already holds
       (ps_argv_init), so `len(sys.argv) != 2` and friends behave as under
       CPython. argv[0] is the invocation path (issue #2512): the compiled
       artifact is the program a shell executed, so argparse, symlinks and
       multicall dispatch observe its runtime name rather than the source
       tree's build-time path. A `-c` child instead gets CPython's `-c`
       argv: `['-c']` plus the tail after the payload
       (`--multiprocessing-fork`, or the forkserver's sys.argv). */
    (void)package_mode;
    ps_island_seed_argv(c_arg >= 0 ? "-c" : NULL, c_arg >= 0 ? c_arg : 0);
    result = PyRun_String(PyUnicode_AsUTF8(text) != NULL ? PyUnicode_AsUTF8(text) : "",
                          Py_file_input, ps_island_ns, ps_island_ns);
    Py_DECREF(text);
    if (result == NULL) {
        Py_DECREF(main_module);
        Py_DECREF(module);
        ps_island_fail();
    }
    Py_DECREF(result);
    if (c_arg >= 0) {
        /* The seeded `__main__` is what the child needs; run the `-c`
           payload on top of it instead of re-running the program. A
           SystemExit inside the payload (spawn_main ends in sys.exit)
           exits through PyErr_Print with its own code; any other error
           already printed its traceback, matching `python -c`. The
           island's writers flush before the C exit. */
        PsBuf *payload = (PsBuf *)ps_argv_get()->data + c_arg;
        char *prog = (char *)malloc((size_t)payload->len + 1);
        int rc = -1;
        if (prog == NULL) {
            Py_DECREF(main_module);
            Py_DECREF(module);
            ps_island_fail();
        }
        memcpy(prog, payload->data, (size_t)payload->len);
        prog[payload->len] = '\0';
        rc = PyRun_SimpleString(prog);
        free(prog);
        PyRun_SimpleString("import sys\nsys.stdout.flush()\nsys.stderr.flush()");
        Py_DECREF(main_module);
        Py_DECREF(module);
        exit(rc == 0 ? 0 : 1);
    }
    Py_DECREF(main_module);
    Py_DECREF(module);
    ps_island_done();
}

void ps_island_top_seed(int64_t n, const char *source, int64_t path_n, const char *path, int32_t package_mode) {
    PyObject *text;
    ps_island_ensure();
    text = PyUnicode_DecodeUTF8(source, (Py_ssize_t)n, "strict");
    ps_island_top_seed_common(text, path_n, path, package_mode);
}

/* The bytecode-backed seed (issue #712): the program's module bodies are
   marshalled code objects, deflated one module at a time, in the `body`
   blob; the `index` blob is the marshalled
   `{name: (origin, is_package, offset, length)}` table. Both are handed to
   the bootstrap through the `__pyscriptc_seed__` module, which the bootstrap
   reads before it installs the finder. The body blob is exposed as a
   read-only memoryview over the binary's own bytes: a run touches only the
   pages of the modules it imports, so the program text never sits in the
   resident set as source or as one inflated blob. */
void ps_island_top_seed_payload(int64_t n, const char *source, int64_t path_n, const char *path,
                                int64_t index_n, const char *index, int64_t body_n, const char *body,
                                int32_t package_mode) {
    PyObject *text = NULL;
    PyObject *index_obj = NULL;
    PyObject *body_obj = NULL;
    PyObject *body_view = NULL;
    PyObject *seed_module = NULL;
    PyObject *sys = NULL;
    PyObject *modules = NULL;
    PyObject *seed_name = NULL;
    Py_buffer view;
    ps_island_ensure();
    text = PyUnicode_DecodeUTF8(source, (Py_ssize_t)n, "strict");
    index_obj = PyBytes_FromStringAndSize(index, (Py_ssize_t)index_n);
    /* A read-only view over the binary's own bytes: no copy, so the pages
       stay file-backed until a module body is read out of them. */
    memset(&view, 0, sizeof(view));
    view.buf = (void *)body;
    view.obj = Py_None;
    view.len = (Py_ssize_t)body_n;
    view.readonly = 1;
    view.itemsize = 1;
    view.format = "B";
    view.ndim = 1;
    view.shape = NULL;
    view.strides = NULL;
    view.suboffsets = NULL;
    view.internal = NULL;
    body_view = PyMemoryView_FromBuffer(&view);
    if (body_view == NULL) {
        PyErr_Clear();
        body_view = PyBytes_FromStringAndSize(body, (Py_ssize_t)body_n);
    }
    seed_module = PyImport_AddModule("__pyscriptc_seed__");
    if (text == NULL || index_obj == NULL || body_view == NULL || seed_module == NULL) {
        Py_XDECREF(text);
        Py_XDECREF(index_obj);
        Py_XDECREF(body_view);
        ps_island_fail();
    }
    if (PyObject_SetAttrString(seed_module, "index", index_obj) < 0 ||
        PyObject_SetAttrString(seed_module, "body", body_view) < 0) {
        Py_DECREF(text);
        Py_DECREF(index_obj);
        Py_DECREF(body_view);
        ps_island_fail();
    }
    Py_DECREF(index_obj);
    Py_DECREF(body_view);
    /* The seed module has to be reachable as `sys.modules['__pyscriptc_seed__']`
       before the bootstrap runs: the bootstrap reads it there. */
    sys = PyImport_ImportModule("sys");
    seed_name = PyUnicode_FromString("__pyscriptc_seed__");
    if (sys != NULL) {
        modules = PyObject_GetAttrString(sys, "modules");
    }
    if (modules == NULL || seed_name == NULL ||
        PyDict_SetItem(modules, seed_name, seed_module) < 0) {
        Py_XDECREF(modules);
        Py_XDECREF(sys);
        Py_XDECREF(seed_name);
        Py_DECREF(text);
        ps_island_fail();
    }
    Py_XDECREF(modules);
    Py_XDECREF(sys);
    Py_XDECREF(seed_name);
    ps_island_top_seed_common(text, path_n, path, package_mode);
}

/* Unbox one annotated scalar global the island top level bound (issue #613,
   Decision E): the value is read out of the island namespace once, after the
   seed ran, and stored into the native process-wide slot the native readers
   of the global use. Later island-side rewrites stay invisible (the
   documented one-directional seam). `want`/`pad` select the unmarshal shape,
   the same encoding `ps_island_set_arg` already speaks. */
void ps_island_top_global(int64_t n, const char *name, int32_t want, int32_t pad) {
    PyObject *name_obj;
    PyObject *value;
    PsArg arg;
    memset(&arg, 0, sizeof(arg));
    ps_island_ensure();
    if (ps_island_ns == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "island module namespace is not seeded");
        ps_island_fail();
    }
    name_obj = PyUnicode_DecodeUTF8(name, (Py_ssize_t)n, "strict");
    if (name_obj == NULL) {
        ps_island_fail();
    }
    value = PyDict_GetItemWithError(ps_island_ns, name_obj);
    Py_DECREF(name_obj);
    if (value == NULL) {
        if (!PyErr_Occurred()) {
            PyErr_Format(PyExc_NameError, "island global %s is not defined", name);
        }
        ps_island_fail();
    }
    Py_INCREF(value);
    ps_island_set_arg(value, want, pad, &arg);
    Py_DECREF(value);
    /* The native slot names carry the island prefix so a program cannot
       collide with its own `global` writes (which fence, issue #613). */
    {
        char full[512];
        snprintf(full, sizeof full, "__island__%.*s", (int)(n > 480 ? 480 : n), name);
        switch (want) {
        case 1: /* int */
            ps_global_set_i64((int64_t)strlen(full), full, arg.i);
            break;
        case 4: /* bool */
            ps_global_set_i64((int64_t)strlen(full), full, arg.i ? 1 : 0);
            break;
        case 3: /* str */
        case 6: /* bytes */
            ps_global_set_str((int64_t)strlen(full), full, arg.b.len, (const char *)arg.b.data);
            break;
        default: /* list of scalars: crosses as the seq pointer */
            ps_global_set_ptr((int64_t)strlen(full), full, (void *)(uintptr_t)arg.i);
            break;
        }
    }
    ps_island_done();
}

/* One object out of the island namespace, as a new reference (issue #628).
   An island class definition is exec'd into this namespace, and compiled
   code reaches the class object itself (a class-level attribute read, a
   class passed as a value) through this trampoline beside
   ps_island_fn_invoke, which handles the call. */
void *ps_island_def_handle(int64_t n, const char *name) {
    PyObject *name_obj;
    PyObject *value;
    ps_island_ensure();
    if (ps_island_ns == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "island module namespace is not seeded");
        ps_island_fail();
    }
    name_obj = PyUnicode_DecodeUTF8(name, (Py_ssize_t)n, "strict");
    if (name_obj == NULL) {
        ps_island_fail();
    }
    value = PyDict_GetItemWithError(ps_island_ns, name_obj);
    Py_DECREF(name_obj);
    if (value == NULL) {
        if (!PyErr_Occurred()) {
            PyErr_Format(PyExc_NameError, "island definition %s is not defined", name);
        }
        ps_island_fail();
    }
    Py_INCREF(value);
    ps_island_done();
    return value;
}

void ps_island_fn_name(int64_t n, const char *name) {
    PyObject *name_obj;
    ps_island_ensure();
    if (ps_island_ns == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "island module namespace is not seeded");
        ps_island_fail();
    }
    name_obj = PyUnicode_DecodeUTF8(name, (Py_ssize_t)n, "strict");
    if (name_obj == NULL || PyDict_SetItemString(ps_island_ns, "__name__", name_obj) < 0) {
        Py_XDECREF(name_obj);
        ps_island_fail();
    }
    Py_DECREF(name_obj);
    ps_island_done();
}

void *ps_island_fn_invoke(int64_t n, const char *name, int64_t nargs, const PsArg *args, int64_t nkw, const PsArg *kws) {
    PyObject *name_obj;
    PyObject *fn;
    PyObject *tuple;
    PyObject *kwdict;
    PyObject *result;
    ps_island_ensure();
    if (ps_island_ns == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "island module namespace is not seeded");
        ps_island_fail();
    }
    name_obj = PyUnicode_DecodeUTF8(name, (Py_ssize_t)n, "strict");
    if (name_obj == NULL) {
        ps_island_fail();
    }
    fn = PyDict_GetItemWithError(ps_island_ns, name_obj);
    Py_DECREF(name_obj);
    if (fn == NULL) {
        if (!PyErr_Occurred()) {
            PyErr_Format(PyExc_NameError, "island function %s is not defined", name);
        }
        ps_island_fail();
    }
    Py_INCREF(fn);
    tuple = ps_island_build_args(nargs, args);
    if (tuple == NULL) {
        Py_DECREF(fn);
        ps_island_fail();
    }
    kwdict = ps_island_build_kwargs(nkw, kws);
    if (kwdict == NULL && PyErr_Occurred()) {
        Py_DECREF(fn);
        Py_DECREF(tuple);
        ps_island_fail();
    }
    result = PyObject_Call(fn, tuple, kwdict);
    Py_DECREF(fn);
    Py_DECREF(tuple);
    Py_XDECREF(kwdict);
    if (result == NULL) {
        ps_island_fail();
    }
    ps_island_done();
    return result;
}

void ps_island_fn_invoke_value(int64_t n, const char *name, int64_t nargs, const PsArg *args, int64_t nkw, const PsArg *kws, int32_t want, int32_t pad, PsArg *out) {
    PyObject *result = (PyObject *)ps_island_fn_invoke(n, name, nargs, args, nkw, kws);
    ps_island_ensure();
    ps_island_set_arg(result, want, pad, out);
    if (want != 7) {
        Py_DECREF(result);
    }
    ps_island_done();
}

void ps_island_getitem(void *handle, int64_t n, const char *key, int32_t want, int32_t pad, PsArg *out) {
    PyObject *target = (PyObject *)handle;
    PyObject *key_obj;
    PyObject *value;
    ps_island_ensure();
    key_obj = PyUnicode_DecodeUTF8(key, (Py_ssize_t)n, "strict");
    if (key_obj == NULL) {
        ps_island_fail();
    }
    value = PyObject_GetItem(target, key_obj);
    Py_DECREF(key_obj);
    if (value == NULL) {
        ps_island_fail();
    }
    ps_island_set_arg(value, want, pad, out);
    if (want != 7) {
        Py_DECREF(value);
    }
    ps_island_done();
}
