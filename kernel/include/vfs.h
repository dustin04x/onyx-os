/* Minimal VFS: read-only Limine modules plus writable ramfs layer. */
#ifndef ONYX_VFS_H
#define ONYX_VFS_H

#include <stdint.h>
#include <stddef.h>

struct bootinfo;
struct blk_dev;
struct onyx_stat;
struct vfs_inode;
struct vfs_superblock;

#define VFS_PATH_MAX 256
#define VFS_MAX_MOUNTS 4

struct vfs_file_ops {
    int (*read)(struct vfs_superblock *sb, const char *relpath, void *buf,
                uint64_t len, uint64_t offset, uint64_t *out_n);
    int (*write)(struct vfs_superblock *sb, const char *relpath, const void *buf,
                 uint64_t len, uint64_t offset);
    int (*readdir)(struct vfs_superblock *sb, const char *relpath, char *buf,
                   uint64_t len);
};

struct vfs_inode_ops {
    int (*stat)(struct vfs_superblock *sb, const char *relpath, struct onyx_stat *st);
    int (*create)(struct vfs_superblock *sb, const char *relpath);
    int (*mkdir)(struct vfs_superblock *sb, const char *relpath);
    int (*unlink)(struct vfs_superblock *sb, const char *relpath);
    int (*rmdir)(struct vfs_superblock *sb, const char *relpath);
    int (*truncate)(struct vfs_superblock *sb, const char *relpath);
};

struct vfs_inode {
    uint64_t ino;
    uint32_t mode;
    uint64_t size;
    uint64_t mtime;
    struct vfs_superblock *sb;
    const struct vfs_inode_ops *i_ops;
    const struct vfs_file_ops *f_ops;
};

struct vfs_dentry {
    char name[64];
    struct vfs_inode *inode;
    struct vfs_dentry *parent;
    struct vfs_superblock *mounted_sb;
};

struct vfs_superblock {
    const char *fs_type;
    struct blk_dev *blk;
    const struct vfs_inode_ops *i_ops;
    const struct vfs_file_ops *f_ops;
    void *fs_priv;
};

struct vfs_file {
    char path[VFS_PATH_MAX];
    const void *data;
    uint64_t size;
};

/* Open flags (shared with userspace libc). */
#define O_RDONLY  0x0000
#define O_WRONLY  0x0001
#define O_RDWR    0x0002
#define O_ACCMODE 0x0003
#define O_CREAT   0x0100
#define O_TRUNC   0x0200
#define O_APPEND  0x0400

/* on-disk/wire stat structure, exactly 16 bytes. */
struct onyx_stat {
    uint64_t size;  /* file size in bytes */
    uint32_t type;  /* ONYX_STAT_FILE or ONYX_STAT_DIR */
    uint32_t flags; /* reserved (open flags at stat time) */
};

#define ONYX_STAT_FILE 0
#define ONYX_STAT_DIR  1

/* Populate the VFS from the Limine module response in bootinfo. */
void vfs_init(const struct bootinfo *info);
int vfs_mount(const char *mountpoint, struct vfs_superblock *sb);

uint64_t vfs_count(void);
const struct vfs_file *vfs_get(uint64_t index);
const struct vfs_file *vfs_find(const char *path);
void vfs_print_listing(void);

/* Unified VFS operations (route across mounted filesystems). */
int vfs_create_file(const char *path);
int vfs_write_file(const char *path, const void *data, uint64_t len, uint64_t offset);
int vfs_read_file(const char *path, void *buf, uint64_t len, uint64_t offset, uint64_t *out_n);
int vfs_mkdir_path(const char *path);
int vfs_unlink_path(const char *path);
int vfs_rmdir_path(const char *path);
int vfs_truncate_path(const char *path);
int vfs_getdents_path(const char *path, char *buf, uint64_t len);
int vfs_is_dir(const char *path);

/* Stat a path in the module-backed or ramfs namespace. Returns 0, -ENOENT,
 * or -ENAMETOOLONG. Caller must have copied the path from userspace. */
int vfs_stat(const char *path, struct onyx_stat *st);

/* Resolve relative/./.. paths and symlinks against cwd. */
int vfs_resolve_path(const char *cwd, const char *input, char *out, size_t cap);

/* Ramfs (writable in-memory files backed by the page allocator). */
int ramfs_create(const char *path);
int ramfs_symlink(const char *target, const char *linkpath);
int ramfs_is_dir(const char *path);
int ramfs_write(const char *path, const void *data, uint64_t len, uint64_t offset);
int ramfs_read(const char *path, void *buf, uint64_t len, uint64_t offset, uint64_t *out_n);
int ramfs_mkdir(const char *path);
int ramfs_unlink(const char *path);
int ramfs_rmdir(const char *path);
/* Truncate a ramfs file to zero length. Returns 0 or -ENOENT. */
int ramfs_truncate(const char *path);
/* Write NUL-separated ramfs entry names into buf; returns bytes written
 * (may be 0) or -EINVAL. */
int ramfs_getdents(char *buf, uint64_t len);

#endif /* ONYX_VFS_H */