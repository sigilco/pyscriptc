/* pyscriptc-capstone: disassembly over vendored capstone.
 *
 * The surface is one coarse crossing per buffer: the arch/mode pair, the
 * base address and the code bytes go in, the instruction rows come back.
 * Row encoding is the typed seam the composer parses:
 *
 *   'T' <hexaddr> '\t' <mnemonic> '\t' <op_str> '\n' ...   success frame
 *   'E' <message>                                          error frame
 *
 * capstone is vendored as a prebuilt static archive under vendor/
 * (capstone-engine/capstone, BSD-3) so the adapter links with no system
 * dependency. Disassembly is stateless per crossing - no memoization
 * needed, unlike the STT lane: the engine handle is cheap, the decode is
 * the work, and buffer-per-crossing is already the coarsest granularity a
 * disassembler has.
 *
 * Two ABI spellings share the one core: `ps_capstone_disassemble` answers
 * through the ps_abi PsBuf for the compiled world, and the `_shim`/`_free`
 * pair answers a malloc'd frame for the CPython twin's ctypes binding.
 */

#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdio.h>
#include "capstone/capstone.h"
#include "ps_rt.h"

/* The core: a malloc'd 'T'/'E'-prefixed frame, the length out. */
static char *disassemble_core(int64_t arch, int64_t mode, int64_t addr,
                              int64_t code_len, const char *code_data,
                              int64_t *out_len) {
    csh handle;
    if (cs_open((cs_arch)arch, (cs_mode)mode, &handle) != CS_ERR_OK) {
        char *err = strdup("E cs_open failed");
        *out_len = 16;
        return err;
    }
    cs_insn *insn = NULL;
    size_t count = cs_disasm(handle, (const uint8_t *)code_data,
                             (size_t)code_len, (uint64_t)addr, 0, &insn);
    if (count == 0) {
        cs_close(&handle);
        char *err = strdup("E disassembly failed");
        *out_len = 20;
        return err;
    }
    /* Upper bound: rows are short, but mnemonics+operands vary - grow the
       frame as rows append. */
    size_t cap = count * 64 + 2;
    char *buf = (char *)malloc(cap);
    size_t len = 0;
    buf[len++] = 'T';
    for (size_t i = 0; i < count; i++) {
        char row[512];
        int n = snprintf(row, sizeof(row), "%lx\t%s\t%s\n",
                         (unsigned long)insn[i].address, insn[i].mnemonic,
                         insn[i].op_str);
        if (len + (size_t)n + 1 > cap) {
            cap = (len + (size_t)n + 1) * 2;
            buf = (char *)realloc(buf, cap);
        }
        memcpy(buf + len, row, (size_t)n);
        len += (size_t)n;
    }
    cs_free(insn, count);
    cs_close(&handle);
    *out_len = (int64_t)len;
    return buf;
}

/* The compiled world's entry: ps_abi buffer handoff. */
void ps_capstone_disassemble(int64_t arch, int64_t mode, int64_t addr,
                             int64_t code_len, const char *code_data,
                             PsBuf *out) {
    int64_t len = 0;
    char *frame = disassemble_core(arch, mode, addr, code_len, code_data, &len);
    ps_buf_copy(out, frame, len);
    free(frame);
}

/* The ctypes twin's entries: malloc'd frame out, explicit free. */
void *ps_capstone_disassemble_shim(int64_t arch, int64_t mode, int64_t addr,
                                   int64_t code_len, const char *code_data,
                                   int64_t *out_len) {
    return (void *)disassemble_core(arch, mode, addr, code_len, code_data, out_len);
}

void ps_capstone_disassemble_free(void *frame) {
    free(frame);
}
