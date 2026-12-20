#include <stdio.h>
#include <stdint.h>
extern int64_t add42(int64_t, int64_t);
int main(void) {
    printf("%ld\n", add42(1, 2));
    printf("%ld\n", add42(-10, 10));
    return 0;
}
