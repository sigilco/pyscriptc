/* pyscriptc-whisper: one-call speech transcription over vendored whisper.cpp.
 *
 * The surface is the coarsest possible crossing: the model path and the
 * PCM audio go in, the transcript comes back, one FFI call per utterance.
 * Audio massaging (wav decoding, resampling to 16kHz mono) lives in the
 * compiled-Python composer; this shim speaks raw signed-16bit PCM at
 * 16kHz mono, the only format whisper.cpp consumes.
 *
 * Two ABI spellings share the one core: `ps_whisper_transcribe` answers
 * through the ps_abi PsBuf for the compiled world, and the `_shim`/`_free`
 * pair answers a malloc'd frame for the CPython twin's ctypes binding.
 * The context memoizes on the model path: utterance-per-crossing is the
 * granularity, and reloading a GB-class model per utterance would be the
 * one cost that is not noise. Single-threaded consumer shape, like the
 * other adapters.
 */

#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "whisper.h"
#include "ps_rt.h"

static struct whisper_context *cached_ctx = NULL;
static char cached_path[1024] = {0};

/* The core: a malloc'd 'T'/'E'-prefixed frame, the length out. */
static char *transcribe_core(int64_t path_len, const char *path_data,
                             int64_t pcm_len, const char *pcm_data,
                             int64_t *out_len) {
    char path[1024];
    if (path_len <= 0 || path_len >= (int64_t)sizeof(path)) {
        *out_len = 19;
        return strdup("E model path length");
    }
    memcpy(path, path_data, (size_t)path_len);
    path[path_len] = 0;

    if (cached_ctx == NULL || strcmp(cached_path, path) != 0) {
        if (cached_ctx != NULL) {
            whisper_free(cached_ctx);
            cached_ctx = NULL;
        }
        struct whisper_context_params cparams = whisper_context_default_params();
        cached_ctx = whisper_init_from_file_with_params(path, cparams);
        if (cached_ctx == NULL) {
            *out_len = 19;
            return strdup("E model load failed");
        }
        strncpy(cached_path, path, sizeof(cached_path) - 1);
    }

    /* PCM16 mono 16kHz in, float32 normalized - the only conversion the
       wire format needs. */
    int64_t n_samples = pcm_len / 2;
    float *pcmf32 = (float *)malloc((size_t)(n_samples > 0 ? n_samples : 1) * sizeof(float));
    if (pcmf32 == NULL) {
        *out_len = 15;
        return strdup("E out of memory");
    }
    const int16_t *pcm16 = (const int16_t *)pcm_data;
    for (int64_t i = 0; i < n_samples; i++) {
        pcmf32[i] = (float)pcm16[i] / 32768.0f;
    }

    struct whisper_full_params wparams = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    wparams.n_threads = 4;
    wparams.print_progress = 0;
    wparams.print_realtime = 0;
    wparams.print_timestamps = 0;
    wparams.print_special = 0;
    wparams.single_segment = 0;
    wparams.no_timestamps = 1;

    if (whisper_full(cached_ctx, wparams, pcmf32, (int)n_samples) != 0) {
        free(pcmf32);
        *out_len = 22;
        return strdup("E transcription failed");
    }
    free(pcmf32);

    /* Segments concatenate into one transcript. The 'T' prefix marks
       success, 'E' an error string - the composer never confuses the two. */
    int n = whisper_full_n_segments(cached_ctx);
    size_t total = 1;
    for (int i = 0; i < n; i++) {
        const char *t = whisper_full_get_segment_text(cached_ctx, i);
        total += strlen(t);
    }
    char *buf = (char *)malloc(total + 1);
    if (buf == NULL) {
        *out_len = 15;
        return strdup("E out of memory");
    }
    char *w = buf;
    *w++ = 'T';
    for (int i = 0; i < n; i++) {
        const char *t = whisper_full_get_segment_text(cached_ctx, i);
        size_t len = strlen(t);
        memcpy(w, t, len);
        w += len;
    }
    *out_len = (int64_t)(w - buf);
    return buf;
}

void ps_whisper_transcribe(int64_t path_len, const char *path_data,
                           int64_t pcm_len, const char *pcm_data,
                           PsBuf *out) {
    int64_t len = 0;
    char *frame = transcribe_core(path_len, path_data, pcm_len, pcm_data, &len);
    ps_buf_copy(out, frame, len);
    free(frame);
}

/* The ctypes-twin spelling: the caller frees with ps_whisper_transcribe_free. */
void *ps_whisper_transcribe_shim(const char *path, const char *pcm,
                                 int64_t pcm_len, int64_t *out_len) {
    return (void *)transcribe_core((int64_t)strlen(path), path, pcm_len, pcm, out_len);
}

void ps_whisper_transcribe_free(void *ptr) {
    free(ptr);
}
