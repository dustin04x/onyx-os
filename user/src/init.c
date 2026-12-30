/* ONYX userland init: exercises ring 3, syscalls, timer, VFS read, and the
 * cooperative scheduler (spawn/exit/wait). Init spawns /shell.elf, waits for
 * it to exit, then exits with status 42. */
#include "onyx_user.h"

int main(int argc, char **argv, char **envp)
{
    (void)envp;
    puts("ring3: init running at CPL3 via int 0x80 syscalls\n");
    puts("ring3: argc=");
    print_uint((uint64_t)argc);
    puts(" argv0=");
    if (argc > 0 && argv && argv[0])
        puts(argv[0]);
    puts("\n");
    for (int i = 0; i < 3; i++)
        yield();
    puts("ring3: pid=");
    print_uint((uint64_t)getpid());
    puts(" ticks=");
    print_uint((uint64_t)uptime_ticks());
    puts(" (after 3 yields)\n");

    long fd = open("/hello.txt", O_RDONLY);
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

    /* Multi-program demo: spawn /shell.elf and wait for it to exit. */
    puts("ring3: init spawning /shell.elf\n");
    long shell_pid = spawn("/shell.elf");
    if (shell_pid < 0) {
        puts("ring3: init: spawn(/shell.elf) failed\n");
        return 1;
    }
    print_uint((uint64_t)shell_pid);
    puts("\n");

    long status = wait(shell_pid);
    puts("ring3: init: shell exited with status ");
    print_uint((uint64_t)status);
    puts("\n");

    puts("ring3: init exiting with status 42\n");
    return 42;
}
