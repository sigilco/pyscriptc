#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <limits.h>

/* The runtime's raise symbol, stubbed: prints and exits like the real
   ps_raise_code does after writing the traceback. */
void ps_raise_code(int code) {
    printf("raise %d\n", code);
    exit(3);
}

extern int64_t checked_add(int64_t, int64_t);
int main(void) {
    printf("%ld\n", checked_add(20, 22));
    printf("%ld\n", checked_add(INT64_MAX, 1));
    printf("unreached\n");
    return 0;
}
