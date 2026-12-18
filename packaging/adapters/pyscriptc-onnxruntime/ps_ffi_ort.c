/* pyscriptc-onnxruntime: the ffi-lane shim over ONNX Runtime.
 *
 * ORT ships as a shared library and its C API is a vtable behind the one
 * exported symbol OrtGetApiBase, so the shim resolves the library with
 * dlopen at runtime - the static binary property of the compiled program
 * is untouched. Search order: ONNXRUNTIME_LIB, beside the executable,
 * the vendored adapter path, the system paths.
 *
 * The crossings are coarse, the polars/capstone pattern: byte frames in,
 * byte frames out, no ORT type crosses the boundary.
 *
 *   open_session(model) -> int      the session handle, 0 on failure
 *   last_error() -> bytes           the error of the last failed call
 *   input_count(handle) -> int      the input tensor count
 *   output_count(handle) -> int     the output tensor count
 *   io_names(handle) -> bytes       'T' + input names then output names,
 *                                   each u32 length + bytes
 *   run_raw(handle, desc, data) -> bytes
 *                                   'T' + packed outputs or 'E' + message
 *
 * desc frame, little-endian: u32 ninputs; per input u32 namelen, name
 * bytes, u32 dtype (1 float32, 2 int64), u32 ndim, ndim x i64 dims.
 * data carries the tensor bytes concatenated in input order.
 *
 * the answer frame: 'T', u32 noutputs; per output u32 namelen, name
 * bytes, u32 dtype, u32 ndim, ndim x i64 dims, u64 bytecount, the bytes.
 */

#define _POSIX_C_SOURCE 200809L

#include <dlfcn.h>
#include <unistd.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "onnxruntime_c_api.h"
#include "ps_rt.h"

static void *ort_lib = 0;
static const OrtApi *ort = 0;
static OrtEnv *ort_env = 0;
static OrtAllocator *ort_alloc = 0;
static OrtMemoryInfo *ort_meminfo = 0;

static char errbuf[1024];

static void set_error(const char *msg) {
    size_t n = strlen(msg);
    if (n >= sizeof(errbuf)) {
        n = sizeof(errbuf) - 1;
    }
    memcpy(errbuf, msg, n);
    errbuf[n] = 0;
}

static void set_status_error(OrtStatus *status) {
    const char *msg = ort->GetErrorMessage(status);
    set_error(msg);
    ort->ReleaseStatus(status);
}

static int ort_load(void) {
    void *handle;
    OrtApiBase *(*get_base)(void);
    const OrtApiBase *base;
    int i;
    const char *candidates[5];
    char exe_dir[4096];
    ssize_t got;

    if (ort) {
        return 1;
    }
    candidates[0] = getenv("ONNXRUNTIME_LIB");
    candidates[1] = 0;
    got = readlink("/proc/self/exe", exe_dir, sizeof(exe_dir) - 64);
    if (got > 0) {
        exe_dir[got] = 0;
        char *slash = strrchr(exe_dir, '/');
        if (slash) {
            strcpy(slash + 1, "libonnxruntime.so");
            candidates[1] = exe_dir;
        }
    }
    candidates[2] = "libonnxruntime.so.1";
    candidates[3] = "libonnxruntime.so";
    candidates[4] = 0;
    handle = 0;
    for (i = 0; i < 4; i++) {
        if (candidates[i] == 0) {
            continue;
        }
        handle = dlopen(candidates[i], RTLD_NOW | RTLD_LOCAL);
        if (handle) {
            break;
        }
    }
    if (!handle) {
        set_error("onnxruntime: libonnxruntime.so not found; set ONNXRUNTIME_LIB");
        return 0;
    }
    ort_lib = handle;
    get_base = (OrtApiBase * (*)(void)) dlsym(handle, "OrtGetApiBase");
    if (!get_base) {
        set_error("onnxruntime: OrtGetApiBase missing from the library");
        return 0;
    }
    base = get_base();
    ort = base->GetApi(ORT_API_VERSION);
    if (!ort) {
        set_error("onnxruntime: api version unsupported by the library");
        return 0;
    }
    OrtStatus *status = ort->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "pyscriptc", &ort_env);
    if (status) {
        set_status_error(status);
        return 0;
    }
    status = ort->GetAllocatorWithDefaultOptions(&ort_alloc);
    if (status) {
        set_status_error(status);
        return 0;
    }
    status = ort->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &ort_meminfo);
    if (status) {
        set_status_error(status);
        return 0;
    }
    return 1;
}

/* The session cache: open sessions live for the process lifetime - ORT
   sessions are thread-safe for concurrent Run, and the veneer caches one
   session per model so the cache never churns. */
#define MAX_SESSIONS 64
static OrtSession *sessions[MAX_SESSIONS];
static OrtSessionOptions *session_opts = 0;

static int64_t open_session_core(int64_t len_slot, const char *model) {
    OrtStatus *status;
    OrtSession *session = 0;
    int slot;
    if (!ort_load()) {
        return 0;
    }
    if (!session_opts) {
        status = ort->CreateSessionOptions(&session_opts);
        if (status) {
            set_status_error(status);
            return 0;
        }
    }
    status = ort->CreateSessionFromArray(ort_env, model, (size_t)len_slot, session_opts, &session);
    if (status) {
        set_status_error(status);
        return 0;
    }
    for (slot = 1; slot < MAX_SESSIONS; slot++) {
        if (!sessions[slot]) {
            sessions[slot] = session;
            return slot;
        }
    }
    set_error("onnxruntime: session table full");
    return 0;
}

static OrtSession *session_of(int64_t handle) {
    if (handle <= 0 || handle >= MAX_SESSIONS || !sessions[handle]) {
        return 0;
    }
    return sessions[handle];
}

static int64_t input_count_core(int64_t handle) {
    size_t count = 0;
    OrtSession *session = session_of(handle);
    OrtStatus *status;
    if (!session) {
        return -1;
    }
    status = ort->SessionGetInputCount(session, &count);
    if (status) {
        ort->ReleaseStatus(status);
        return -1;
    }
    return (int64_t)count;
}

static int64_t output_count_core(int64_t handle) {
    size_t count = 0;
    OrtSession *session = session_of(handle);
    OrtStatus *status;
    if (!session) {
        return -1;
    }
    status = ort->SessionGetOutputCount(session, &count);
    if (status) {
        ort->ReleaseStatus(status);
        return -1;
    }
    return (int64_t)count;
}

/* Frame writing into a growable byte buffer. */
typedef struct {
    char *buf;
    size_t len;
    size_t cap;
} Frame;

static void frame_init(Frame *f) {
    f->cap = 4096;
    f->len = 0;
    f->buf = (char *)malloc(f->cap);
}

static void frame_need(Frame *f, size_t extra) {
    if (f->len + extra <= f->cap) {
        return;
    }
    while (f->len + extra > f->cap) {
        f->cap *= 2;
    }
    f->buf = (char *)realloc(f->buf, f->cap);
}

static void frame_u32(Frame *f, uint32_t v) {
    frame_need(f, 4);
    memcpy(f->buf + f->len, &v, 4);
    f->len += 4;
}

static void frame_u64(Frame *f, uint64_t v) {
    frame_need(f, 8);
    memcpy(f->buf + f->len, &v, 8);
    f->len += 8;
}

static void frame_i64(Frame *f, int64_t v) {
    frame_need(f, 8);
    memcpy(f->buf + f->len, &v, 8);
    f->len += 8;
}

static void frame_bytes(Frame *f, const char *data, size_t n) {
    frame_need(f, n);
    memcpy(f->buf + f->len, data, n);
    f->len += n;
}

static void frame_name(Frame *f, const char *name) {
    size_t n = strlen(name);
    frame_u32(f, (uint32_t)n);
    frame_bytes(f, name, n);
}

static const char *finish_frame(Frame *f, int64_t *out_len) {
    const char *ret = f->buf;
    *out_len = (int64_t)f->len;
    return ret;
}

static const char *error_frame(int64_t *out_len) {
    Frame f;
    frame_init(&f);
    frame_bytes(&f, "E", 1);
    frame_bytes(&f, errbuf, strlen(errbuf));
    return finish_frame(&f, out_len);
}

static const char *last_error_core(int64_t *out_len) {
    *out_len = (int64_t)strlen(errbuf);
    return errbuf;
}


static uint32_t ps_ort_frame_dtype(ONNXTensorElementDataType elem_type);

/* The shape frame of one input or output: dtype u32, ndim u32, ndim x i64
   dims, symbolic or unknown dimensions answering -1. */
static void ps_ort_shape_frame(Frame *f, OrtSession *session, size_t index, int is_input) {
    OrtTypeInfo *type_info = 0;
    OrtTensorTypeAndShapeInfo *tensor_info = 0;
    ONNXTensorElementDataType elem_type;
    size_t ndim = 0, d;
    int64_t *dims;
    OrtStatus *status;
    if (is_input) {
        status = ort->SessionGetInputTypeInfo(session, index, &type_info);
    } else {
        status = ort->SessionGetOutputTypeInfo(session, index, &type_info);
    }
    if (status) {
        ort->ReleaseStatus(status);
        frame_u32(f, 0);
        frame_u32(f, 0);
        return;
    }
    status = ort->CastTypeInfoToTensorInfo(type_info, (const OrtTensorTypeAndShapeInfo **)&tensor_info);
    if (status || !tensor_info) {
        if (status) {
            ort->ReleaseStatus(status);
        }
        ort->ReleaseTypeInfo(type_info);
        frame_u32(f, 0);
        frame_u32(f, 0);
        return;
    }
    ort->GetTensorElementType(tensor_info, &elem_type);
    ort->GetDimensionsCount(tensor_info, &ndim);
    dims = (int64_t *)calloc(ndim ? ndim : 1, sizeof(int64_t));
    ort->GetDimensions(tensor_info, dims, ndim);
    frame_u32(f, ps_ort_frame_dtype(elem_type));
    frame_u32(f, (uint32_t)ndim);
    for (d = 0; d < ndim; d++) {
        frame_i64(f, dims[d]);
    }
    free(dims);
    ort->ReleaseTypeInfo(type_info);
}

static const char *io_names_core(int64_t handle, int64_t *out_len) {
    OrtSession *session = session_of(handle);
    size_t nin = 0, nout = 0, i;
    Frame f;
    OrtStatus *status;
    if (!session) {
        set_error("onnxruntime: bad session handle");
        return error_frame(out_len);
    }
    status = ort->SessionGetInputCount(session, &nin);
    if (status) {
        ort->ReleaseStatus(status);
    }
    status = ort->SessionGetOutputCount(session, &nout);
    if (status) {
        ort->ReleaseStatus(status);
    }
    frame_init(&f);
    frame_bytes(&f, "T", 1);
    frame_u32(&f, (uint32_t)nin);
    frame_u32(&f, (uint32_t)nout);
    for (i = 0; i < nin; i++) {
        char *name = 0;
        status = ort->SessionGetInputName(session, i, ort_alloc, &name);
        if (status) {
            ort->ReleaseStatus(status);
            frame_name(&f, "");
        } else {
            frame_name(&f, name);
            ort->AllocatorFree(ort_alloc, name);
        }
        ps_ort_shape_frame(&f, session, i, 1);
    }
    for (i = 0; i < nout; i++) {
        char *name = 0;
        status = ort->SessionGetOutputName(session, i, ort_alloc, &name);
        if (status) {
            ort->ReleaseStatus(status);
            frame_name(&f, "");
        } else {
            frame_name(&f, name);
            ort->AllocatorFree(ort_alloc, name);
        }
        ps_ort_shape_frame(&f, session, i, 0);
    }
    return finish_frame(&f, out_len);
}


/* The dtype vocabulary of the frame format: 1 float32, 2 int64, 3 float64,
   4 int32, 5 bool. The width is the byte count per element. */
static size_t ps_ort_width(uint32_t dtype) {
    switch (dtype) {
    case 1:
    case 4:
        return 4;
    case 3:
    case 2:
        return 8;
    case 5:
        return 1;
    }
    return 8;
}

static ONNXTensorElementDataType ps_ort_onnx_dtype(uint32_t dtype) {
    switch (dtype) {
    case 1:
        return ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT;
    case 3:
        return ONNX_TENSOR_ELEMENT_DATA_TYPE_DOUBLE;
    case 4:
        return ONNX_TENSOR_ELEMENT_DATA_TYPE_INT32;
    case 5:
        return ONNX_TENSOR_ELEMENT_DATA_TYPE_BOOL;
    }
    return ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64;
}

static uint32_t ps_ort_frame_dtype(ONNXTensorElementDataType elem_type) {
    switch (elem_type) {
    case ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT:
        return 1;
    case ONNX_TENSOR_ELEMENT_DATA_TYPE_DOUBLE:
        return 3;
    case ONNX_TENSOR_ELEMENT_DATA_TYPE_INT32:
        return 4;
    case ONNX_TENSOR_ELEMENT_DATA_TYPE_BOOL:
        return 5;
    }
    return 2;
}

/* desc parsing cursor. */
typedef struct {
    const char *buf;
    size_t len;
    size_t pos;
} Cursor;

static uint32_t cur_u32(Cursor *c) {
    uint32_t v = 0;
    if (c->pos + 4 <= c->len) {
        memcpy(&v, c->buf + c->pos, 4);
    }
    c->pos += 4;
    return v;
}

static int64_t cur_i64(Cursor *c) {
    int64_t v = 0;
    if (c->pos + 8 <= c->len) {
        memcpy(&v, c->buf + c->pos, 8);
    }
    c->pos += 8;
    return v;
}

static const char *run_core(int64_t handle, int64_t desc_len, const char *desc,
                            int64_t data_len, const char *data, int64_t *out_len) {
    OrtSession *session = session_of(handle);
    Cursor c;
    uint32_t nin, i;
    OrtStatus *status;
    Frame f;
    const char *ret;
    OrtValue **inputs = 0;
    OrtValue **outputs = 0;
    char **input_names = 0;
    char **output_names = 0;
    size_t nout = 0;
    size_t data_off = 0;

    if (!session) {
        set_error("onnxruntime: bad session handle");
        return error_frame(out_len);
    }
    c.buf = desc;
    c.len = (size_t)desc_len;
    c.pos = 0;
    nin = cur_u32(&c);
    inputs = (OrtValue **)calloc(nin, sizeof(OrtValue *));
    input_names = (char **)calloc(nin, sizeof(char *));
    for (i = 0; i < nin; i++) {
        uint32_t namelen = cur_u32(&c);
        const char *name = c.buf + c.pos;
        uint32_t dtype, ndim, d;
        int64_t *shape;
        size_t elems = 1, bytes;
        OrtValue *tensor = 0;
        c.pos += namelen;
        dtype = cur_u32(&c);
        ndim = cur_u32(&c);
        shape = (int64_t *)calloc(ndim, sizeof(int64_t));
        for (d = 0; d < ndim; d++) {
            shape[d] = cur_i64(&c);
            elems *= (size_t)shape[d];
        }
        bytes = elems * ps_ort_width(dtype);
        if (data_off + bytes > (size_t)data_len) {
            free(shape);
            set_error("onnxruntime: input data shorter than the desc implies");
            goto fail;
        }
        input_names[i] = (char *)malloc(namelen + 1);
        memcpy(input_names[i], name, namelen);
        input_names[i][namelen] = 0;
        status = ort->CreateTensorWithDataAsOrtValue(
            ort_meminfo, (void *)(data + data_off), bytes, shape, ndim,
            ps_ort_onnx_dtype(dtype),
            &tensor);
        free(shape);
        if (status) {
            set_status_error(status);
            goto fail;
        }
        inputs[i] = tensor;
        data_off += bytes;
    }

    status = ort->SessionGetOutputCount(session, &nout);
    if (status) {
        set_status_error(status);
        goto fail;
    }
    output_names = (char **)calloc(nout, sizeof(char *));
    outputs = (OrtValue **)calloc(nout, sizeof(OrtValue *));
    for (i = 0; i < nout; i++) {
        char *name = 0;
        status = ort->SessionGetOutputName(session, i, ort_alloc, &name);
        if (status) {
            set_status_error(status);
            goto fail;
        }
        output_names[i] = name;
    }

    status = ort->Run(session, 0, (const char *const *)input_names, (const OrtValue *const *)inputs,
                      nin, (const char *const *)output_names, nout, outputs);
    if (status) {
        set_status_error(status);
        goto fail;
    }

    frame_init(&f);
    frame_bytes(&f, "T", 1);
    frame_u32(&f, (uint32_t)nout);
    for (i = 0; i < nout; i++) {
        OrtTensorTypeAndShapeInfo *info = 0;
        ONNXTensorElementDataType elem_type;
        size_t ndim = 0, d;
        int64_t *dims;
        void *tensor_data = 0;
        size_t elems = 1, width, bytes;
        frame_name(&f, output_names[i]);
        status = ort->GetTensorTypeAndShape(outputs[i], &info);
        if (status) {
            set_status_error(status);
            goto fail;
        }
        ort->GetDimensionsCount(info, &ndim);
        dims = (int64_t *)calloc(ndim, sizeof(int64_t));
        ort->GetDimensions(info, dims, ndim);
        ort->GetTensorElementType(info, &elem_type);
        ort->ReleaseTensorTypeAndShapeInfo(info);
        frame_u32(&f, ps_ort_frame_dtype(elem_type));
        frame_u32(&f, (uint32_t)ndim);
        for (d = 0; d < ndim; d++) {
            frame_i64(&f, dims[d]);
            elems *= (size_t)dims[d];
        }
        free(dims);
        width = ps_ort_width(ps_ort_frame_dtype(elem_type));
        bytes = elems * width;
        frame_u64(&f, (uint64_t)bytes);
        status = ort->GetTensorMutableData(outputs[i], &tensor_data);
        if (status) {
            set_status_error(status);
            goto fail;
        }
        frame_bytes(&f, (const char *)tensor_data, bytes);
    }
    ret = finish_frame(&f, out_len);
    goto done;

fail:
    frame_init(&f);
    frame_bytes(&f, "E", 1);
    frame_bytes(&f, errbuf, strlen(errbuf));
    ret = finish_frame(&f, out_len);

done:
    for (i = 0; i < nin; i++) {
        if (inputs[i]) {
            ort->ReleaseValue(inputs[i]);
        }
        free(input_names[i]);
    }
    for (i = 0; i < nout; i++) {
        if (outputs && outputs[i]) {
            ort->ReleaseValue(outputs[i]);
        }
        if (output_names && output_names[i]) {
            ort->AllocatorFree(ort_alloc, output_names[i]);
        }
    }
    free(inputs);
    free(outputs);
    free(input_names);
    free(output_names);
    return ret;
}

/* The ps_abi entries: copy the frame into the abi buffer and free. */

void ps_ort_open_session(int64_t len_slot, const char *model, PsBuf *out) {
    int64_t handle = open_session_core(len_slot, model);
    ps_buf_copy(out, (const char *)&handle, 0);
    /* the handle answers as the first bytes of the frame the veneer reads */
    {
        char frame[9];
        frame[0] = handle > 0 ? 'T' : 'E';
        memcpy(frame + 1, &handle, 8);
        ps_buf_copy(out, frame, 9);
    }
}

void ps_ort_input_count(int64_t handle, PsBuf *out) {
    char frame[9];
    int64_t count = input_count_core(handle);
    frame[0] = count >= 0 ? 'T' : 'E';
    memcpy(frame + 1, &count, 8);
    ps_buf_copy(out, frame, 9);
}

void ps_ort_output_count(int64_t handle, PsBuf *out) {
    char frame[9];
    int64_t count = output_count_core(handle);
    frame[0] = count >= 0 ? 'T' : 'E';
    memcpy(frame + 1, &count, 8);
    ps_buf_copy(out, frame, 9);
}

void ps_ort_last_error(PsBuf *out) {
    int64_t len = 0;
    const char *frame = last_error_core(&len);
    ps_buf_copy(out, frame, len);
}

void ps_ort_io_names(int64_t handle, PsBuf *out) {
    int64_t len = 0;
    const char *frame = io_names_core(handle, &len);
    ps_buf_copy(out, frame, len);
    free((void *)frame);
}

void ps_ort_run(int64_t handle, int64_t desc_len, const char *desc,
                int64_t data_len, const char *data, PsBuf *out) {
    int64_t len = 0;
    const char *frame = run_core(handle, desc_len, desc, data_len, data, &len);
    ps_buf_copy(out, frame, len);
    free((void *)frame);
}

/* The ctypes twin's entries: malloc'd frame out, explicit free. */

int64_t ps_ort_open_session_ct(int64_t len_slot, const char *model) {
    return open_session_core(len_slot, model);
}

int64_t ps_ort_input_count_ct(int64_t handle) {
    return input_count_core(handle);
}

int64_t ps_ort_output_count_ct(int64_t handle) {
    return output_count_core(handle);
}

void *ps_ort_last_error_ct(int64_t *out_len) {
    int64_t len = 0;
    const char *err = last_error_core(&len);
    char *copy = (char *)malloc((size_t)len + 1);
    memcpy(copy, err, (size_t)len);
    copy[len] = 0;
    *out_len = len;
    return copy;
}

void *ps_ort_io_names_ct(int64_t handle, int64_t *out_len) {
    return (void *)io_names_core(handle, out_len);
}

void *ps_ort_run_ct(int64_t handle, int64_t desc_len, const char *desc,
                    int64_t data_len, const char *data, int64_t *out_len) {
    return (void *)run_core(handle, desc_len, desc, data_len, data, out_len);
}

void ps_ort_free(void *frame) {
    free(frame);
}

#ifdef ORT_STANDALONE
/* The shared build of the ctypes twin never calls the ps_abi entries, so
   the runtime's buffer copy stubs out - the compiled world links the real
   one from the pyscriptc runtime. */
void ps_buf_copy(PsBuf *out, const char *p, int64_t n) {
    (void)out;
    (void)p;
    (void)n;
}
#endif
