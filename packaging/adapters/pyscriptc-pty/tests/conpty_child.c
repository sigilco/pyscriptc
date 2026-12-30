// SPDX-License-Identifier: Apache-2.0
/* Child half of the real-Windows ConPTY receipt. It proves input reaches
   the console, output comes from the console, and the pseudoconsole size
   visible to the child follows ResizePseudoConsole. */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdio.h>
#include <string.h>

int main(void) {
    char line[128];
    CONSOLE_SCREEN_BUFFER_INFO info;
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
    puts("conpty-child-start");
    fflush(stdout);
    if (fgets(line, sizeof(line), stdin) == NULL) return 3;
    if (strstr(line, "ping") == NULL) return 4;
    memset(&info, 0, sizeof(info));
    if (!GetConsoleScreenBufferInfo(out, &info)) return 5;
    printf("size=%dx%d\n", (int)info.dwSize.X, (int)info.dwSize.Y);
    fflush(stdout);
    return 42;
}
