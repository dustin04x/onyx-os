/* Read-only VFS over Limine modules: each module becomes a file path. */
#include "vfs.h"
#include "blk.h"
#include "bootinfo.h"
#include "fat16.h"
#include "limine.h"
#include "mem.h"
#include "paging.h"
#include "serial.h"

#define VFS_MAX_FILES 32
#define ENAMETOOLONG 36
#define EINVAL 22
#define ENOENT 2
#define EEXIST 17
#define ENOTDIR 20
#define EISDIR 21
#define ENOSPC 28

static struct vfs_file g_files[VFS_MAX_FILES];
static uint64_t g_file_count;

struct vfs_mount_entry {
    int used;
    char prefix[VFS_PATH_MAX];
    size_t prefix_len;
    struct vfs_superblock *sb;
};

static struct vfs_mount_entry g_mounts[VFS_MAX_MOUNTS];
static struct fat16_fs g_disk_fat16;
static struct vfs_superblock g_disk_sb;
static struct vfs_file g_disk_file_cache[16];
static uint32_t g_disk_file_next;

static int fat16_sb_read(struct vfs_superblock *sb, const char *rel, void *buf,
                         uint64_t len, uint64_t off, uint64_t *out_n)
{
    return fat16_read((struct fat16_fs *)sb->fs_priv, rel, buf, len, off, out_n);
}

static int fat16_sb_write(struct vfs_superblock *sb, const char *rel,
                          const void *buf, uint64_t len, uint64_t off)
{
    return fat16_write((struct fat16_fs *)sb->fs_priv, rel, buf, len, off);
}

static int fat16_sb_readdir(struct vfs_superblock *sb, const char *rel,
                            char *buf, uint64_t len)
{
    return fat16_readdir((struct fat16_fs *)sb->fs_priv, rel, buf, len);
}

static int fat16_sb_stat(struct vfs_superblock *sb, const char *rel,
                         struct onyx_stat *st)
{
    return fat16_stat((struct fat16_fs *)sb->fs_priv, rel, st);
}

static int fat16_sb_create(struct vfs_superblock *sb, const char *rel)
{
    return fat16_create((struct fat16_fs *)sb->fs_priv, rel);
}

static int fat16_sb_mkdir(struct vfs_superblock *sb, const char *rel)
{
    return fat16_mkdir((struct fat16_fs *)sb->fs_priv, rel);
}

static int fat16_sb_unlink(struct vfs_superblock *sb, const char *rel)
{
    return fat16_unlink((struct fat16_fs *)sb->fs_priv, rel);
}

static int fat16_sb_rmdir(struct vfs_superblock *sb, const char *rel)
{
    return fat16_rmdir((struct fat16_fs *)sb->fs_priv, rel);
}

static int fat16_sb_truncate(struct vfs_superblock *sb, const char *rel)
{
    return fat16_truncate((struct fat16_fs *)sb->fs_priv, rel);
}

static const struct vfs_file_ops g_fat16_fops = {
    .read = fat16_sb_read,
    .write = fat16_sb_write,
    .readdir = fat16_sb_readdir,
};

static const struct vfs_inode_ops g_fat16_iops = {
    .stat = fat16_sb_stat,
    .create = fat16_sb_create,
    .mkdir = fat16_sb_mkdir,
    .unlink = fat16_sb_unlink,
    .rmdir = fat16_sb_rmdir,
    .truncate = fat16_sb_truncate,
};

/* Copy a NUL-terminated string, returning the number of bytes copied
 * (not including the NUL). */
static size_t vfs_strlen(const char *s)
{
    size_t n = 0;
    while (s[n])
        n++;
    return n;
}

/* Normalize "boot():/foo", "/foo" or "foo" to "/foo".
 * Returns 0 on success, -ENAMETOOLONG if the result does not fit in cap. */
static int normalize_path(const char *src, char *dst, size_t cap)
{
    if (!src)
        src = "";
    const char *start = src;
    const char *prefix = "boot():";
    int is_prefix = 1;
    for (int i = 0; prefix[i]; i++) {
        if (src[i] != prefix[i]) {
            is_prefix = 0;
            break;
        }
    }
    if (is_prefix)
        start = src + 7;
    while (*start == '/')
        start++;

    /* Validate path components: reject empty, '.' and '..' segments, as well
     * as trailing slashes (which would otherwise create an empty segment). */
    for (const char *p = start; *p; ) {
        const char *seg = p;
        while (*p && *p != '/')
            p++;
        size_t seglen = (size_t)(p - seg);
        if (seglen == 0 || (seglen == 1 && seg[0] == '.') ||
            (seglen == 2 && seg[0] == '.' && seg[1] == '.'))
            return -EINVAL;
        if (*p == '/') {
            p++;
            if (*p == '\0')
                return -EINVAL;
        }
    }

    size_t len = 0;
    for (const char *p = start; *p; p++)
        len++;

    if (cap == 0 || len + 2 > cap)
        return -ENAMETOOLONG;

    size_t i = 0;
    dst[i++] = '/';
    for (const char *q = start; *q; q++)
        dst[i++] = *q;
    dst[i] = '\0';
    return 0;
}

void vfs_init(const struct bootinfo *info)
{
    g_file_count = 0;
    memset(g_mounts, 0, sizeof(g_mounts));
    if (info && info->modules_available) {
        for (uint64_t i = 0; i < info->module_count && i < VFS_MAX_FILES; i++) {
            struct limine_file *mod = info->modules[i];
            if (!mod || !mod->address)
                continue;
            struct vfs_file *f = &g_files[g_file_count];
            memset(f, 0, sizeof(*f));
            if (normalize_path(mod->path, f->path, sizeof(f->path)) != 0) {
                f->path[0] = '\0';
                continue;
            }
            f->data = mod->address;
            f->size = mod->size;
            g_file_count++;
        }
    }

    blk_init();
    struct blk_dev *disk = blk_find("hda1");
    if (!disk)
        disk = blk_find("hda");
    if (disk) {
        if (fat16_mount(disk, &g_disk_fat16) != 0) {
            if (fat16_format(disk) == 0 && fat16_mount(disk, &g_disk_fat16) == 0)
                serial_write("vfs: formatted FAT16 on ");
            else
                serial_write("vfs: FAT16 format/mount failed on ");
        } else {
            serial_write("vfs: mounted FAT16 on ");
        }
        serial_write(disk->name);
        serial_write(" at /disk\n");
        if (g_disk_fat16.mounted) {
            g_disk_sb.fs_type = "fat16";
            g_disk_sb.blk = disk;
            g_disk_sb.i_ops = &g_fat16_iops;
            g_disk_sb.f_ops = &g_fat16_fops;
            g_disk_sb.fs_priv = &g_disk_fat16;
            (void)vfs_mount("/disk", &g_disk_sb);
        }
    }
}

int vfs_mount(const char *mountpoint, struct vfs_superblock *sb)
{
    if (!mountpoint || !sb)
        return -EINVAL;
    char norm[VFS_PATH_MAX];
    if (normalize_path(mountpoint, norm, sizeof(norm)) != 0)
        return -EINVAL;
    size_t len = vfs_strlen(norm);
    for (int i = 0; i < VFS_MAX_MOUNTS; i++) {
        if (!g_mounts[i].used) {
            g_mounts[i].used = 1;
            memcpy(g_mounts[i].prefix, norm, len + 1);
            g_mounts[i].prefix_len = len;
            g_mounts[i].sb = sb;
            return 0;
        }
    }
    return -ENOSPC;
}

static struct vfs_superblock *vfs_lookup_mount(const char *norm,
                                               const char **rel_out)
{
    for (int i = 0; i < VFS_MAX_MOUNTS; i++) {
        if (!g_mounts[i].used)
            continue;
        size_t plen = g_mounts[i].prefix_len;
        if (memcmp(norm, g_mounts[i].prefix, plen) == 0 &&
            (norm[plen] == '\0' || norm[plen] == '/')) {
            if (rel_out)
                *rel_out = (norm[plen] == '/') ? (norm + plen + 1) : "";
            return g_mounts[i].sb;
        }
    }
    return 0;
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
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return 0;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->stat) {
        struct onyx_stat st;
        if (sb->i_ops->stat(sb, rel, &st) == 0 && st.type == ONYX_STAT_FILE) {
            struct vfs_file *vf = &g_disk_file_cache[g_disk_file_next % 16];
            g_disk_file_next++;
            memcpy(vf->path, norm, vfs_strlen(norm) + 1);
            vf->data = 0;
            vf->size = st.size;
            return vf;
        }
        return 0;
    }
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

/* ---- Ramfs (writable in-memory files) ---- */

#define RAMFS_MAX_FILES 64

struct ramfs_file {
    char path[VFS_PATH_MAX];
    char symlink_target[VFS_PATH_MAX];
    uint8_t *data;   /* HHDM pointer to backing page(s), NULL for directories */
    uint64_t size;
    uint64_t cap;    /* allocated capacity in bytes */
    int used;
    int is_dir;      /* 1 for directories, 0 for regular files */
    int is_symlink;  /* 1 for symlinks */
};

static struct ramfs_file g_ramfs[RAMFS_MAX_FILES];

static struct ramfs_file *ramfs_find_node(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return 0;
    for (int i = 0; i < RAMFS_MAX_FILES; i++) {
        if (g_ramfs[i].used && path_equal(norm, g_ramfs[i].path))
            return &g_ramfs[i];
    }
    return 0;
}

int ramfs_create(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;

    if (ramfs_find_node(norm))
        return 0; /* already exists */
    /* The namespace must have room for the new entry before any backing page
     * or ramfs slot is committed. */
    if (g_file_count >= VFS_MAX_FILES)
        return -ENOSPC;

    for (int i = 0; i < RAMFS_MAX_FILES; i++) {
        if (!g_ramfs[i].used) {
            uint64_t pa = page_alloc();
            if (!pa)
                return -12; /* ENOMEM */
            memset(&g_ramfs[i], 0, sizeof(g_ramfs[i]));
            /* copy norm */
            int j = 0;
            while (norm[j]) { g_ramfs[i].path[j] = norm[j]; j++; }
            g_ramfs[i].path[j] = '\0';
            g_ramfs[i].data = (uint8_t *)(pa + paging_hhdm_offset());
            g_ramfs[i].cap = PAGE_SIZE_4K;
            g_ramfs[i].size = 0;
            g_ramfs[i].used = 1;
            g_ramfs[i].is_dir = 0;
            /* Expose the new file in the VFS namespace so it can be opened
             * and looked up like any module-backed file. */
            struct vfs_file *f = &g_files[g_file_count];
            memset(f, 0, sizeof(*f));
            int k = 0;
            while (norm[k]) { f->path[k] = norm[k]; k++; }
            f->path[k] = '\0';
            f->data = g_ramfs[i].data;
            f->size = 0;
            g_file_count++;
            return 0;
        }
    }
    return -ENOSPC;
}

int ramfs_write(const char *path, const void *data, uint64_t len, uint64_t offset)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    struct ramfs_file *f = ramfs_find_node(norm);
    if (!f)
        return -2; /* ENOENT */
    if (f->is_dir)
        return -EISDIR;
    if (!data && len)
        return -22; /* EINVAL */
    if (offset > f->cap || len > f->cap - offset)
        return -28; /* ENOSPC (no growth in minimal impl) */
    memcpy(f->data + offset, data, len);
    if (offset + len > f->size)
        f->size = offset + len;
    /* Keep the VFS namespace entry size in sync with the ramfs node. */
    for (uint64_t i = 0; i < g_file_count; i++) {
        if (path_equal(norm, g_files[i].path))
            g_files[i].size = f->size;
    }
    return 0;
}

int ramfs_read(const char *path, void *buf, uint64_t len, uint64_t offset, uint64_t *out_n)
{
    struct ramfs_file *f = ramfs_find_node(path);
    if (!f)
        return -2; /* ENOENT */
    if (!buf)
        return -22; /* EINVAL */
    if (f->is_dir)
        return -EISDIR;
    uint64_t avail = 0;
    if (offset < f->size)
        avail = f->size - offset;
    if (len > avail)
        len = avail;
    if (len > 0)
        memcpy(buf, f->data + offset, len);
    if (out_n)
        *out_n = len;
    return 0;
}

static void vfs_drop_entry(const char *norm)
{
    for (uint64_t i = 0; i < g_file_count; i++) {
        if (path_equal(norm, g_files[i].path)) {
            g_files[i].path[0] = '\0';
            g_files[i].data = 0;
            g_files[i].size = 0;
            return;
        }
    }
}

int ramfs_mkdir(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -ENAMETOOLONG;
    if (ramfs_find_node(norm))
        return -EEXIST;
    if (g_file_count >= VFS_MAX_FILES)
        return -ENOSPC;

    for (int i = 0; i < RAMFS_MAX_FILES; i++) {
        if (!g_ramfs[i].used) {
            memset(&g_ramfs[i], 0, sizeof(g_ramfs[i]));
            int j = 0;
            while (norm[j]) { g_ramfs[i].path[j] = norm[j]; j++; }
            g_ramfs[i].path[j] = '\0';
            g_ramfs[i].data = 0;
            g_ramfs[i].cap = 0;
            g_ramfs[i].size = 0;
            g_ramfs[i].used = 1;
            g_ramfs[i].is_dir = 1;
            /* Directories are namespace entries with no backing page. */
            struct vfs_file *f = &g_files[g_file_count];
            memset(f, 0, sizeof(*f));
            int k = 0;
            while (norm[k]) { f->path[k] = norm[k]; k++; }
            f->path[k] = '\0';
            f->data = 0;
            f->size = 0;
            g_file_count++;
            return 0;
        }
    }
    return -ENOSPC;
}

int ramfs_unlink(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    struct ramfs_file *f = ramfs_find_node(norm);
    if (!f)
        return -2; /* ENOENT */
    if (f->is_dir)
        return -EISDIR;
    if (f->data) {
        uint64_t pa = (uint64_t)f->data - paging_hhdm_offset();
        page_free(pa);
    }
    f->used = 0;
    vfs_drop_entry(norm);
    return 0;
}

int ramfs_rmdir(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    struct ramfs_file *f = ramfs_find_node(norm);
    if (!f)
        return -2; /* ENOENT */
    if (!f->is_dir)
        return -ENOTDIR;
    /* Flat namespace: directories have no children, so they are always
     * removable. */
    f->used = 0;
    vfs_drop_entry(norm);
    return 0;
}

int ramfs_truncate(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    struct ramfs_file *f = ramfs_find_node(norm);
    if (!f)
        return -ENOENT;
    f->size = 0;
    for (uint64_t i = 0; i < g_file_count; i++) {
        if (path_equal(norm, g_files[i].path))
            g_files[i].size = 0;
    }
    return 0;
}

int ramfs_getdents(char *buf, uint64_t len)
{
    if (!buf || len == 0)
        return -EINVAL;
    uint64_t written = 0;
    for (int i = 0; i < RAMFS_MAX_FILES; i++) {
        if (!g_ramfs[i].used)
            continue;
        const char *name = g_ramfs[i].path;
        size_t namelen = vfs_strlen(name);
        if (written + namelen + 1 > len)
            break;
        memcpy(buf + written, name, namelen);
        buf[written + namelen] = '\0';
        written += namelen + 1;
    }
    return (int)written;
}

/* Stat a path in either the mounted FS, module-backed, or ramfs namespace. */
int vfs_stat(const char *path, struct onyx_stat *st)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -ENAMETOOLONG;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->stat)
        return sb->i_ops->stat(sb, rel, st);
    /* The writable ramfs layer overlays the read-only module namespace, so
     * consult it first: directories (and any ramfs shadow) report their
     * real type and size. */
    struct ramfs_file *f = ramfs_find_node(norm);
    if (f) {
        st->size = f->size;
        st->type = f->is_dir ? ONYX_STAT_DIR : ONYX_STAT_FILE;
        st->flags = 0;
        return 0;
    }
    for (uint64_t i = 0; i < g_file_count; i++) {
        if (path_equal(norm, g_files[i].path)) {
            st->size = g_files[i].size;
            st->type = ONYX_STAT_FILE;
            st->flags = 0;
            return 0;
        }
    }
    return -ENOENT;
}

int ramfs_symlink(const char *target, const char *linkpath)
{
    if (!target || !linkpath || target[0] == '\0')
        return -EINVAL;
    char norm[VFS_PATH_MAX];
    if (normalize_path(linkpath, norm, sizeof(norm)) != 0)
        return -EINVAL;
    if (vfs_find(norm) || ramfs_find_node(norm))
        return -EEXIST;
    size_t tlen = vfs_strlen(target);
    if (tlen >= VFS_PATH_MAX)
        return -ENAMETOOLONG;
    for (int i = 0; i < RAMFS_MAX_FILES; i++) {
        if (!g_ramfs[i].used) {
            memset(&g_ramfs[i], 0, sizeof(g_ramfs[i]));
            g_ramfs[i].used = 1;
            g_ramfs[i].is_symlink = 1;
            memcpy(g_ramfs[i].path, norm, vfs_strlen(norm) + 1);
            memcpy(g_ramfs[i].symlink_target, target, tlen + 1);
            return 0;
        }
    }
    return -ENOSPC;
}

int vfs_create_file(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->create)
        return sb->i_ops->create(sb, rel);
    return ramfs_create(norm);
}

int vfs_write_file(const char *path, const void *data, uint64_t len, uint64_t offset)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->f_ops && sb->f_ops->write)
        return sb->f_ops->write(sb, rel, data, len, offset);
    return ramfs_write(norm, data, len, offset);
}

int vfs_read_file(const char *path, void *buf, uint64_t len, uint64_t offset, uint64_t *out_n)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->f_ops && sb->f_ops->read)
        return sb->f_ops->read(sb, rel, buf, len, offset, out_n);
    return ramfs_read(norm, buf, len, offset, out_n);
}

int vfs_mkdir_path(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->mkdir)
        return sb->i_ops->mkdir(sb, rel);
    return ramfs_mkdir(norm);
}

int vfs_unlink_path(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->unlink)
        return sb->i_ops->unlink(sb, rel);
    return ramfs_unlink(norm);
}

int vfs_rmdir_path(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->rmdir)
        return sb->i_ops->rmdir(sb, rel);
    return ramfs_rmdir(norm);
}

int vfs_truncate_path(const char *path)
{
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return -EINVAL;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->truncate)
        return sb->i_ops->truncate(sb, rel);
    return ramfs_truncate(norm);
}

int vfs_getdents_path(const char *path, char *buf, uint64_t len)
{
    if (path) {
        char norm[VFS_PATH_MAX];
        if (normalize_path(path, norm, sizeof(norm)) == 0) {
            const char *rel = 0;
            struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
            if (sb && sb->f_ops && sb->f_ops->readdir)
                return sb->f_ops->readdir(sb, rel, buf, len);
        }
    }
    return ramfs_getdents(buf, len);
}

int ramfs_is_dir(const char *path)
{
    if (!path)
        return 0;
    if (path[0] == '/' && path[1] == '\0')
        return 1;
    struct ramfs_file *f = ramfs_find_node(path);
    return f && f->is_dir;
}

int vfs_is_dir(const char *path)
{
    if (!path)
        return 0;
    if (path[0] == '/' && path[1] == '\0')
        return 1;
    char norm[VFS_PATH_MAX];
    if (normalize_path(path, norm, sizeof(norm)) != 0)
        return 0;
    const char *rel = 0;
    struct vfs_superblock *sb = vfs_lookup_mount(norm, &rel);
    if (sb && sb->i_ops && sb->i_ops->stat) {
        struct onyx_stat st;
        return sb->i_ops->stat(sb, rel, &st) == 0 && st.type == ONYX_STAT_DIR;
    }
    return ramfs_is_dir(norm);
}

static int resolve_once(const char *cwd, const char *input,
                        char *out, size_t cap)
{
    if (!input || input[0] == '\0' || cap < 2)
        return -EINVAL;

    char work[VFS_PATH_MAX];
    size_t wlen = 0;

    if (input[0] == '/') {
        work[0] = '/';
        work[1] = '\0';
        wlen = 1;
    } else {
        const char *base = (cwd && cwd[0] == '/') ? cwd : "/";
        size_t blen = vfs_strlen(base);
        if (blen >= sizeof(work))
            return -ENAMETOOLONG;
        memcpy(work, base, blen + 1);
        wlen = blen;
    }

    const char *p = input;
    while (*p) {
        while (*p == '/')
            p++;
        if (*p == '\0')
            break;
        const char *seg = p;
        while (*p && *p != '/')
            p++;
        size_t seglen = (size_t)(p - seg);

        if (seglen == 1 && seg[0] == '.')
            continue;
        if (seglen == 2 && seg[0] == '.' && seg[1] == '.') {
            if (wlen > 1) {
                while (wlen > 1 && work[wlen - 1] != '/')
                    wlen--;
                if (wlen > 1)
                    wlen--;
                work[wlen] = '\0';
            }
            continue;
        }
        if (wlen > 1) {
            if (wlen + 1 >= sizeof(work))
                return -ENAMETOOLONG;
            work[wlen++] = '/';
        }
        if (wlen + seglen >= sizeof(work))
            return -ENAMETOOLONG;
        memcpy(work + wlen, seg, seglen);
        wlen += seglen;
        work[wlen] = '\0';
    }

    if (wlen + 1 > cap)
        return -ENAMETOOLONG;
    memcpy(out, work, wlen + 1);
    return 0;
}

int vfs_resolve_path(const char *cwd, const char *input, char *out, size_t cap)
{
    char cur[VFS_PATH_MAX];
    int rc = resolve_once(cwd, input, cur, sizeof(cur));
    if (rc != 0)
        return rc;

    for (int depth = 0; depth < 8; depth++) {
        struct ramfs_file *f = ramfs_find_node(cur);
        if (!f || !f->is_symlink)
            break;
        char next[VFS_PATH_MAX];
        rc = resolve_once(cwd, f->symlink_target, next, sizeof(next));
        if (rc != 0)
            return rc;
        memcpy(cur, next, vfs_strlen(next) + 1);
    }

    size_t len = vfs_strlen(cur);
    if (len + 1 > cap)
        return -ENAMETOOLONG;
    memcpy(out, cur, len + 1);
    return 0;
}
