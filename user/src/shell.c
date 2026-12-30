/* Minimal ring-3 shell for BAREMETAL: ONYX. */
#include "onyx_user.h"

int main(void)
{
    puts("shell: ready\n");

    long fd = open("/hello.txt", O_RDONLY);
    if (fd >= 0) {
        char buf[256];
        long n = read(fd, buf, sizeof(buf) - 1);
        if (n > 0) {
            buf[n] = '\0';
            puts("shell: /hello.txt: ");
            puts(buf);
            if (buf[n - 1] != '\n')
                puts("\n");
        }
        close(fd);
    }

    puts("shell: exiting\n");
    return 0;
}