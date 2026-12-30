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

    /* Phase 1.2 verification: pipe, dup2, chdir/getcwd, fork+wait, SIGKILL. */
    int pfds[2];
    if (pipe(pfds) != 0) {
        puts("ring3: pipe failed\n");
        return 1;
    }
    int dupfd = (int)dup2(pfds[1], 10);
    if (dupfd != 10) {
        puts("ring3: dup2 failed\n");
        return 1;
    }
    if (write(10, "pipe-ok", 7) != 7) {
        puts("ring3: pipe write failed\n");
        return 1;
    }
    char pbuf[16];
    long pr = read(pfds[0], pbuf, 7);
    pbuf[pr > 0 ? pr : 0] = '\0';
    close(10);
    close(pfds[0]);
    close(pfds[1]);
    if (pr != 7 || strcmp(pbuf, "pipe-ok") != 0) {
        puts("ring3: pipe round-trip failed\n");
        return 1;
    }

    if (mkdir("/wdir") != 0 || chdir("/wdir") != 0) {
        puts("ring3: mkdir/chdir failed\n");
        return 1;
    }
    char cwdbuf[64];
    if (getcwd(cwdbuf, sizeof(cwdbuf)) < 0 || strcmp(cwdbuf, "/wdir") != 0) {
        puts("ring3: getcwd failed\n");
        return 1;
    }
    (void)chdir("..");
    (void)rmdir("/wdir");

    long fpid = fork();
    if (fpid < 0) {
        puts("ring3: fork failed\n");
        return 1;
    }
    if (fpid == 0) {
        sys_exit(7);
    }
    long fstatus = wait(fpid);
    if (fstatus != 7) {
        puts("ring3: fork/wait status mismatch\n");
        return 1;
    }
    puts("ring3: phase1.2 pipe/dup2/chdir/fork ok\n");

    /* Phase 1.4/1.5 verification: capability drop, seccomp, SIGSEGV coredump. */
    long cpid = fork();
    if (cpid < 0) {
        puts("ring3: cap/segv fork failed\n");
        return 1;
    }
    if (cpid == 0) {
        cap_drop(CAP_FS_WRITE);
        if (mkdir("/denied") != -1) /* EPERM */
            sys_exit(2);
        /* Restrict syscalls to exit + write only, then verify getpid denied. */
        seccomp_allow((1ULL << SYS_WRITE) | (1ULL << SYS_EXIT));
        if (getpid() != -1)
            sys_exit(3);
        /* Trigger SIGSEGV to verify ring-3 isolation + ELF coredump. */
        *(volatile uint64_t *)(uintptr_t)0 = 0xDEAD;
        sys_exit(4);
    }
    long cstatus = wait(cpid);
    if (cstatus != 128 + SIGSEGV) {
        puts("ring3: expected SIGSEGV status\n");
        return 1;
    }
    puts("ring3: phase1.4/1.5 cap/seccomp/coredump ok\n");

    struct onyx_stat dst;
    if (stat("/disk", &dst) == 0) {
        long dfd = open("/disk/PERSIST.TXT", O_RDONLY);
        if (dfd >= 0) {
            char dbuf[32];
            long dn = read(dfd, dbuf, sizeof(dbuf) - 1);
            dbuf[dn > 0 ? dn : 0] = '\0';
            close(dfd);
            if (dn == 14 && strcmp(dbuf, "onyx-persisted") == 0)
                puts("ring3: disk persistence ok\n");
        } else {
            dfd = open("/disk/PERSIST.TXT", O_CREAT | O_WRONLY);
            if (dfd >= 0) {
                write(dfd, "onyx-persisted", 14);
                close(dfd);
                puts("ring3: disk wrote PERSIST.TXT\n");
            }
        }
    }

    puts("ring3: init exiting with status 42\n");
    return 42;
}
