/* Read-only VFS over Limine modules: each module becomes a file path. */
#include "vfs.h"
#include "bootinfo.h"
#include "limine.h"
#include "mem.h"
#include "serial.h"

#define VFS_MAX_FILES 32
#define VFS_PATH_MAX 128

static struct vfs_file g_files[VFS_MAX_FILES];
static uint64_t g_file_count;

/* Normalize "boot():/foo", "/foo" or "foo" to "/foo". */
static void normalize_path(const char *src, char *dst, size_t cap)
{
    if (!src)
        src = "";
    const char *start = src;
    for (const char *p = src; *p; p++) {
        if (*p == ':')
            start = p + 1;
    }
    while (*start == '/')
        start++;
    size_t i = 0;
    if (cap > 1)
        dst[i++] = '/';
    while (*start && i + 1 < cap)
        dst[i++] = *start++;
    dst[i] = '\0';
}

void vfs_init(const struct bootinfo *info)
{
    g_file_count = 0;
    if (!info || !info->modules_available)
        return;

    for (uint64_t i = 0; i < info->module_count && i < VFS_MAX_FILES; i++) {
        struct limine_file *mod = info->modules[i];
        if (!mod || !mod->address)
            continue;
        struct vfs_file *f = &g_files[g_file_count];
        memset(f, 0, sizeof(*f));
        normalize_path(mod->path, f->path, sizeof(f->path));
        f->data = mod->address;
        f->size = mod->size;
        g_file_count++;
    }
}

uint64_t vfs_count(void)
{
    return g_file_count;
}

const struct vfs_file *vfs_get(uint64_t index)
{
    if (index >= g_file_count)
        return 0;
    return &g_files[index];
}

static int path_equal(const char *a, const char *b)
{
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return *a == '\0' && *b == '\0';
}

const struct vfs_file *vfs_find(const char *path)
{
    if (!path)
        return 0;
    char norm[VFS_PATH_MAX];
    normalize_path(path, norm, sizeof(norm));
    for (uint64_t i = 0; i < g_file_count; i++) {
        if (path_equal(norm, g_files[i].path))
            return &g_files[i];
    }
    return 0;
}

void vfs_print_listing(void)
{
    serial_write("VFS files: ");
    serial_write_dec(g_file_count);
    serial_write("\n");
    for (uint64_t i = 0; i < g_file_count; i++) {
        serial_write("  ");
        serial_write(g_files[i].path);
        serial_write(" (");
        serial_write_dec(g_files[i].size);
        serial_write(" bytes)\n");
    }
}
