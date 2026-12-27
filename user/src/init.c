/* ONYX userland init: exercises ring 3, syscalls, timer and VFS read. */
#include "onyx_user.h"

int main(void)
{
    puts("ring3: init running at CPL3 via int 0x80 syscalls\n");
    for (int i = 0; i < 3; i++)
        yield();
    puts("ring3: pid=");
    print_uint((uint64_t)getpid());
    puts(" ticks=");
    print_uint((uint64_t)uptime_ticks());
    puts(" (after 3 yields)\n");

    long fd = open("/hello.txt");
    if (fd < 0) {
        puts("ring3: open(/hello.txt) failed\n");
        return 1;
    }
    char buf[256];
    long n = read(fd, buf, sizeof(buf) - 1);
    if (n < 0) {
        puts("ring3: read(/hello.txt) failed\n");
        close(fd);
        return 1;
    }
    buf[n] = '\0';
    puts("ring3: VFS /hello.txt: ");
    puts(buf);
    if (n == 0 || buf[n - 1] != '\n')
        puts("\n");
    close(fd);

    puts("ring3: init exiting with status 42\n");
    return 42;
}
