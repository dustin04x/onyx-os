/* Minimal read-only virtual filesystem backed by Limine modules (initrd). */
#ifndef ONYX_VFS_H
#define ONYX_VFS_H

#include <stdint.h>
#include <stddef.h>

struct bootinfo;

struct vfs_file {
    char path[128];
    const void *data;
    uint64_t size;
};

/* Populate the VFS from the Limine module response in bootinfo. */
void vfs_init(const struct bootinfo *info);

uint64_t vfs_count(void);
const struct vfs_file *vfs_get(uint64_t index);
const struct vfs_file *vfs_find(const char *path);
void vfs_print_listing(void);

#endif /* ONYX_VFS_H */
