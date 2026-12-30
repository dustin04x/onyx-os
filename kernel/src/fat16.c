/* FAT16 filesystem driver over struct blk_dev. */
#include "fat16.h"
#include "blk.h"
#include "mem.h"
#include "vfs.h"

#define FAT16_ATTR_RO  0x01
#define FAT16_ATTR_DIR 0x10
#define FAT16_ATTR_ARC 0x20

#define ENOENT 2
#define EEXIST 17
#define ENOTDIR 20
#define EISDIR 21
#define EINVAL 22
#define ENOSPC 28
#define EIO    5

struct fat16_bpb {
    uint8_t jmp[3];
    uint8_t oem[8];
    uint16_t bytes_per_sector;
    uint8_t sectors_per_cluster;
    uint16_t reserved_sectors;
    uint8_t num_fats;
    uint16_t root_entries;
    uint16_t total_sectors_16;
    uint8_t media;
    uint16_t sectors_per_fat;
    uint16_t sectors_per_track;
    uint16_t num_heads;
    uint32_t hidden_sectors;
    uint32_t total_sectors_32;
    uint8_t drive_num;
    uint8_t reserved1;
    uint8_t boot_sig;
    uint32_t volume_id;
    uint8_t volume_label[11];
    uint8_t fs_type[8];
} __attribute__((packed));

struct fat16_dirent {
    uint8_t name[8];
    uint8_t ext[3];
    uint8_t attr;
    uint8_t nt_res;
    uint8_t ctime_tenth;
    uint16_t ctime;
    uint16_t cdate;
    uint16_t adate;
    uint16_t cluster_hi;
    uint16_t mtime;
    uint16_t mdate;
    uint16_t cluster_lo;
    uint32_t file_size;
} __attribute__((packed));

_Static_assert(sizeof(struct fat16_dirent) == 32, "FAT16 dirent must be 32 B");

static char to_upper(char c)
{
    if (c >= 'a' && c <= 'z')
        return (char)(c - 'a' + 'A');
    return c;
}

static int to_83_name(const char *seg, size_t len, uint8_t out[11])
{
    if (!seg || len == 0 || len > 12)
        return -1;
    memset(out, ' ', 11);

    size_t dot = len;
    for (size_t i = 0; i < len; i++) {
        if (seg[i] == '.') {
            if (dot != len)
                return -1;
            dot = i;
        }
    }
    size_t name_len = dot;
    size_t ext_len = (dot < len) ? (len - dot - 1) : 0;
    if (name_len == 0 || name_len > 8 || ext_len > 3)
        return -1;

    for (size_t i = 0; i < name_len; i++)
        out[i] = (uint8_t)to_upper(seg[i]);
    for (size_t i = 0; i < ext_len; i++)
        out[8 + i] = (uint8_t)to_upper(seg[dot + 1 + i]);
    return 0;
}

static int fat16_read_fat(struct fat16_fs *fs, uint16_t cluster, uint16_t *val)
{
    uint32_t byte_off = (uint32_t)cluster * 2U;
    uint32_t sec = fs->fat_lba + (byte_off / BLK_SECTOR_SIZE);
    uint32_t off = byte_off % BLK_SECTOR_SIZE;
    uint8_t buf[BLK_SECTOR_SIZE];
    if (blk_read(fs->dev, sec, 1, buf) != 0)
        return -EIO;
    *val = (uint16_t)buf[off] | ((uint16_t)buf[off + 1] << 8);
    return 0;
}

static int fat16_write_fat(struct fat16_fs *fs, uint16_t cluster, uint16_t val)
{
    uint32_t byte_off = (uint32_t)cluster * 2U;
    uint32_t rel_sec = byte_off / BLK_SECTOR_SIZE;
    uint32_t off = byte_off % BLK_SECTOR_SIZE;
    uint8_t buf[BLK_SECTOR_SIZE];

    for (uint8_t f = 0; f < fs->num_fats; f++) {
        uint32_t sec = fs->fat_lba + (uint32_t)f * fs->sectors_per_fat + rel_sec;
        if (blk_read(fs->dev, sec, 1, buf) != 0)
            return -EIO;
        buf[off] = (uint8_t)(val & 0xFF);
        buf[off + 1] = (uint8_t)(val >> 8);
        if (blk_write(fs->dev, sec, 1, buf) != 0)
            return -EIO;
    }
    return 0;
}

static uint16_t fat16_alloc_cluster(struct fat16_fs *fs)
{
    for (uint32_t c = 2; c < fs->total_clusters + 2; c++) {
        uint16_t v = 0;
        if (fat16_read_fat(fs, (uint16_t)c, &v) != 0)
            return 0;
        if (v == 0) {
            if (fat16_write_fat(fs, (uint16_t)c, 0xFFFF) != 0)
                return 0;
            uint8_t zero[BLK_SECTOR_SIZE];
            memset(zero, 0, sizeof(zero));
            uint32_t lba = fs->data_lba + (c - 2U) * fs->sectors_per_cluster;
            for (uint8_t s = 0; s < fs->sectors_per_cluster; s++)
                (void)blk_write(fs->dev, lba + s, 1, zero);
            return (uint16_t)c;
        }
    }
    return 0;
}

static void fat16_free_chain(struct fat16_fs *fs, uint16_t start)
{
    uint16_t c = start;
    while (c >= 2 && c < 0xFFF8) {
        uint16_t next = 0;
        if (fat16_read_fat(fs, c, &next) != 0)
            break;
        (void)fat16_write_fat(fs, c, 0);
        c = next;
    }
}

int fat16_format(struct blk_dev *dev)
{
    if (!dev || dev->sector_count < 4096)
        return -EINVAL;

    uint32_t total = (uint32_t)(dev->sector_count > 65535 ? 65535 : dev->sector_count);
    uint8_t sec[BLK_SECTOR_SIZE];
    memset(sec, 0, sizeof(sec));

    struct fat16_bpb *bpb = (struct fat16_bpb *)sec;
    bpb->jmp[0] = 0xEB; bpb->jmp[1] = 0x3C; bpb->jmp[2] = 0x90;
    memcpy(bpb->oem, "ONYXFAT ", 8);
    bpb->bytes_per_sector = BLK_SECTOR_SIZE;
    bpb->sectors_per_cluster = 2;
    bpb->reserved_sectors = 1;
    bpb->num_fats = 2;
    bpb->root_entries = 512;
    bpb->total_sectors_16 = (uint16_t)total;
    bpb->media = 0xF8;
    bpb->sectors_per_fat = 64;
    bpb->sectors_per_track = 63;
    bpb->num_heads = 16;
    bpb->boot_sig = 0x29;
    bpb->volume_id = 0x4F4E5958;
    memcpy(bpb->volume_label, "ONYXDISK   ", 11);
    memcpy(bpb->fs_type, "FAT16   ", 8);
    sec[510] = 0x55;
    sec[511] = 0xAA;

    if (blk_write(dev, 0, 1, sec) != 0)
        return -EIO;

    uint8_t zero[BLK_SECTOR_SIZE];
    memset(zero, 0, sizeof(zero));
    uint32_t clear_end = 1U + 2U * 64U + (512U * 32U) / BLK_SECTOR_SIZE;
    for (uint32_t s = 1; s < clear_end; s++) {
        if (blk_write(dev, s, 1, zero) != 0)
            return -EIO;
    }

    /* Initialize FAT[0] and FAT[1] reserved entries. */
    uint8_t fat0[BLK_SECTOR_SIZE];
    memset(fat0, 0, sizeof(fat0));
    fat0[0] = 0xF8; fat0[1] = 0xFF;
    fat0[2] = 0xFF; fat0[3] = 0xFF;
    if (blk_write(dev, 1, 1, fat0) != 0)
        return -EIO;
    if (blk_write(dev, 1 + 64, 1, fat0) != 0)
        return -EIO;

    return 0;
}

int fat16_mount(struct blk_dev *dev, struct fat16_fs *fs)
{
    if (!dev || !fs)
        return -EINVAL;
    uint8_t sec[BLK_SECTOR_SIZE];
    if (blk_read(dev, 0, 1, sec) != 0)
        return -EIO;
    if (sec[510] != 0x55 || sec[511] != 0xAA)
        return -EINVAL;

    const struct fat16_bpb *bpb = (const struct fat16_bpb *)sec;
    if (memcmp(bpb->fs_type, "FAT16   ", 8) != 0 ||
        bpb->bytes_per_sector != BLK_SECTOR_SIZE ||
        bpb->sectors_per_cluster == 0)
        return -EINVAL;

    memset(fs, 0, sizeof(*fs));
    fs->dev = dev;
    fs->bytes_per_sector = bpb->bytes_per_sector;
    fs->sectors_per_cluster = bpb->sectors_per_cluster;
    fs->reserved_sectors = bpb->reserved_sectors;
    fs->num_fats = bpb->num_fats;
    fs->root_entries = bpb->root_entries;
    fs->sectors_per_fat = bpb->sectors_per_fat;
    fs->fat_lba = fs->reserved_sectors;
    fs->root_lba = fs->fat_lba + (uint32_t)fs->num_fats * fs->sectors_per_fat;
    fs->root_sectors = ((uint32_t)fs->root_entries * 32U + BLK_SECTOR_SIZE - 1) /
                       BLK_SECTOR_SIZE;
    fs->data_lba = fs->root_lba + fs->root_sectors;

    uint32_t total_sec = bpb->total_sectors_16 ? bpb->total_sectors_16 : bpb->total_sectors_32;
    if (total_sec <= fs->data_lba)
        return -EINVAL;
    fs->total_clusters = (total_sec - fs->data_lba) / fs->sectors_per_cluster;
    fs->mounted = 1;
    return 0;
}

static int dir_find_slot(struct fat16_fs *fs, uint16_t dir_cluster,
                         const uint8_t name83[11], int find_free,
                         struct fat16_dirent *out_de, uint32_t *out_lba,
                         uint32_t *out_off)
{
    uint8_t buf[BLK_SECTOR_SIZE];
    if (dir_cluster == 0) {
        for (uint32_t s = 0; s < fs->root_sectors; s++) {
            uint32_t lba = fs->root_lba + s;
            if (blk_read(fs->dev, lba, 1, buf) != 0)
                return -EIO;
            for (uint32_t off = 0; off < BLK_SECTOR_SIZE; off += 32) {
                struct fat16_dirent *de = (struct fat16_dirent *)(buf + off);
                if (find_free) {
                    if (de->name[0] == 0x00 || de->name[0] == 0xE5) {
                        if (out_de) *out_de = *de;
                        if (out_lba) *out_lba = lba;
                        if (out_off) *out_off = off;
                        return 0;
                    }
                } else {
                    if (de->name[0] == 0x00)
                        return -ENOENT;
                    if (de->name[0] != 0xE5 &&
                        memcmp(de->name, name83, 11) == 0) {
                        if (out_de) *out_de = *de;
                        if (out_lba) *out_lba = lba;
                        if (out_off) *out_off = off;
                        return 0;
                    }
                }
            }
        }
        return find_free ? -ENOSPC : -ENOENT;
    }

    uint16_t c = dir_cluster;
    while (c >= 2 && c < 0xFFF8) {
        uint32_t base_lba = fs->data_lba + (uint32_t)(c - 2U) * fs->sectors_per_cluster;
        for (uint8_t s = 0; s < fs->sectors_per_cluster; s++) {
            uint32_t lba = base_lba + s;
            if (blk_read(fs->dev, lba, 1, buf) != 0)
                return -EIO;
            for (uint32_t off = 0; off < BLK_SECTOR_SIZE; off += 32) {
                struct fat16_dirent *de = (struct fat16_dirent *)(buf + off);
                if (find_free) {
                    if (de->name[0] == 0x00 || de->name[0] == 0xE5) {
                        if (out_de) *out_de = *de;
                        if (out_lba) *out_lba = lba;
                        if (out_off) *out_off = off;
                        return 0;
                    }
                } else {
                    if (de->name[0] == 0x00)
                        return -ENOENT;
                    if (de->name[0] != 0xE5 &&
                        memcmp(de->name, name83, 11) == 0) {
                        if (out_de) *out_de = *de;
                        if (out_lba) *out_lba = lba;
                        if (out_off) *out_off = off;
                        return 0;
                    }
                }
            }
        }
        uint16_t next = 0;
        if (fat16_read_fat(fs, c, &next) != 0)
            return -EIO;
        c = next;
    }
    return find_free ? -ENOSPC : -ENOENT;
}

static int resolve_parent(struct fat16_fs *fs, const char *relpath,
                          uint16_t *parent_cluster, uint8_t leaf83[11])
{
    if (!fs || !fs->mounted || !relpath)
        return -EINVAL;
    while (*relpath == '/')
        relpath++;
    if (*relpath == '\0')
        return -EINVAL;

    uint16_t cur = 0;
    const char *p = relpath;
    while (*p) {
        const char *seg = p;
        while (*p && *p != '/')
            p++;
        size_t seglen = (size_t)(p - seg);
        uint8_t n83[11];
        if (to_83_name(seg, seglen, n83) != 0)
            return -EINVAL;
        if (*p == '\0') {
            *parent_cluster = cur;
            memcpy(leaf83, n83, 11);
            return 0;
        }
        while (*p == '/')
            p++;
        struct fat16_dirent de;
        if (dir_find_slot(fs, cur, n83, 0, &de, 0, 0) != 0)
            return -ENOENT;
        if (!(de.attr & FAT16_ATTR_DIR))
            return -ENOTDIR;
        cur = de.cluster_lo;
    }
    return -EINVAL;
}

static int write_dirent_at(struct fat16_fs *fs, uint32_t lba, uint32_t off,
                           const struct fat16_dirent *de)
{
    uint8_t buf[BLK_SECTOR_SIZE];
    if (blk_read(fs->dev, lba, 1, buf) != 0)
        return -EIO;
    memcpy(buf + off, de, sizeof(*de));
    return blk_write(fs->dev, lba, 1, buf) == 0 ? 0 : -EIO;
}

int fat16_stat(struct fat16_fs *fs, const char *relpath, struct onyx_stat *st)
{
    if (!fs || !fs->mounted || !st)
        return -EINVAL;
    while (*relpath == '/')
        relpath++;
    if (*relpath == '\0') {
        st->size = 0;
        st->type = ONYX_STAT_DIR;
        st->flags = 0;
        return 0;
    }
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent de;
    rc = dir_find_slot(fs, parent, name83, 0, &de, 0, 0);
    if (rc != 0)
        return rc;
    st->size = de.file_size;
    st->type = (de.attr & FAT16_ATTR_DIR) ? ONYX_STAT_DIR : ONYX_STAT_FILE;
    st->flags = de.attr;
    return 0;
}

int fat16_create(struct fat16_fs *fs, const char *relpath)
{
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent existing;
    if (dir_find_slot(fs, parent, name83, 0, &existing, 0, 0) == 0)
        return 0;

    uint32_t lba = 0, off = 0;
    rc = dir_find_slot(fs, parent, name83, 1, 0, &lba, &off);
    if (rc != 0)
        return rc;

    struct fat16_dirent de;
    memset(&de, 0, sizeof(de));
    memcpy(de.name, name83, 11);
    de.attr = FAT16_ATTR_ARC;
    return write_dirent_at(fs, lba, off, &de);
}

int fat16_mkdir(struct fat16_fs *fs, const char *relpath)
{
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent existing;
    if (dir_find_slot(fs, parent, name83, 0, &existing, 0, 0) == 0)
        return -EEXIST;

    uint16_t clus = fat16_alloc_cluster(fs);
    if (clus == 0)
        return -ENOSPC;

    uint32_t lba = 0, off = 0;
    rc = dir_find_slot(fs, parent, name83, 1, 0, &lba, &off);
    if (rc != 0) {
        fat16_free_chain(fs, clus);
        return rc;
    }

    struct fat16_dirent de;
    memset(&de, 0, sizeof(de));
    memcpy(de.name, name83, 11);
    de.attr = FAT16_ATTR_DIR;
    de.cluster_lo = clus;
    if (write_dirent_at(fs, lba, off, &de) != 0) {
        fat16_free_chain(fs, clus);
        return -EIO;
    }

    /* Write '.' and '..' entries in the new directory cluster. */
    uint8_t sec[BLK_SECTOR_SIZE];
    memset(sec, 0, sizeof(sec));
    struct fat16_dirent *dot = (struct fat16_dirent *)sec;
    memset(dot->name, ' ', 11);
    dot->name[0] = '.';
    dot->attr = FAT16_ATTR_DIR;
    dot->cluster_lo = clus;

    struct fat16_dirent *dotdot = dot + 1;
    memset(dotdot->name, ' ', 11);
    dotdot->name[0] = '.';
    dotdot->name[1] = '.';
    dotdot->attr = FAT16_ATTR_DIR;
    dotdot->cluster_lo = parent;

    uint32_t dir_lba = fs->data_lba + (uint32_t)(clus - 2U) * fs->sectors_per_cluster;
    return blk_write(fs->dev, dir_lba, 1, sec) == 0 ? 0 : -EIO;
}

int fat16_unlink(struct fat16_fs *fs, const char *relpath)
{
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent de;
    uint32_t lba = 0, off = 0;
    rc = dir_find_slot(fs, parent, name83, 0, &de, &lba, &off);
    if (rc != 0)
        return rc;
    if (de.attr & FAT16_ATTR_DIR)
        return -EISDIR;
    if (de.cluster_lo >= 2)
        fat16_free_chain(fs, de.cluster_lo);
    de.name[0] = 0xE5;
    return write_dirent_at(fs, lba, off, &de);
}

int fat16_rmdir(struct fat16_fs *fs, const char *relpath)
{
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent de;
    uint32_t lba = 0, off = 0;
    rc = dir_find_slot(fs, parent, name83, 0, &de, &lba, &off);
    if (rc != 0)
        return rc;
    if (!(de.attr & FAT16_ATTR_DIR))
        return -ENOTDIR;
    if (de.cluster_lo >= 2)
        fat16_free_chain(fs, de.cluster_lo);
    de.name[0] = 0xE5;
    return write_dirent_at(fs, lba, off, &de);
}

int fat16_truncate(struct fat16_fs *fs, const char *relpath)
{
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent de;
    uint32_t lba = 0, off = 0;
    rc = dir_find_slot(fs, parent, name83, 0, &de, &lba, &off);
    if (rc != 0)
        return rc;
    if (de.cluster_lo >= 2)
        fat16_free_chain(fs, de.cluster_lo);
    de.cluster_lo = 0;
    de.file_size = 0;
    return write_dirent_at(fs, lba, off, &de);
}

int fat16_read(struct fat16_fs *fs, const char *relpath, void *buf,
               uint64_t len, uint64_t offset, uint64_t *out_n)
{
    if (out_n)
        *out_n = 0;
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent de;
    rc = dir_find_slot(fs, parent, name83, 0, &de, 0, 0);
    if (rc != 0)
        return rc;
    if (de.attr & FAT16_ATTR_DIR)
        return -EISDIR;
    if (offset >= de.file_size || len == 0)
        return 0;

    uint64_t avail = de.file_size - offset;
    uint64_t to_read = len < avail ? len : avail;
    uint32_t cluster_bytes = (uint32_t)fs->sectors_per_cluster * BLK_SECTOR_SIZE;
    uint16_t c = de.cluster_lo;
    uint64_t pos = 0;

    while (c >= 2 && c < 0xFFF8 && pos + cluster_bytes <= offset) {
        if (fat16_read_fat(fs, c, &c) != 0)
            return -EIO;
        pos += cluster_bytes;
    }

    uint8_t sec[BLK_SECTOR_SIZE];
    uint64_t copied = 0;
    while (c >= 2 && c < 0xFFF8 && copied < to_read) {
        uint32_t base_lba = fs->data_lba + (uint32_t)(c - 2U) * fs->sectors_per_cluster;
        for (uint8_t s = 0; s < fs->sectors_per_cluster && copied < to_read; s++) {
            uint64_t sec_start = pos + (uint64_t)s * BLK_SECTOR_SIZE;
            uint64_t sec_end = sec_start + BLK_SECTOR_SIZE;
            if (sec_end <= offset + copied)
                continue;
            if (blk_read(fs->dev, base_lba + s, 1, sec) != 0)
                return -EIO;
            uint64_t in_off = (offset + copied) - sec_start;
            uint64_t chunk = BLK_SECTOR_SIZE - in_off;
            if (chunk > to_read - copied)
                chunk = to_read - copied;
            memcpy((uint8_t *)buf + copied, sec + in_off, (size_t)chunk);
            copied += chunk;
        }
        pos += cluster_bytes;
        if (copied < to_read && fat16_read_fat(fs, c, &c) != 0)
            return -EIO;
    }

    if (out_n)
        *out_n = copied;
    return 0;
}

int fat16_write(struct fat16_fs *fs, const char *relpath, const void *buf,
                uint64_t len, uint64_t offset)
{
    uint16_t parent = 0;
    uint8_t name83[11];
    int rc = resolve_parent(fs, relpath, &parent, name83);
    if (rc != 0)
        return rc;
    struct fat16_dirent de;
    uint32_t de_lba = 0, de_off = 0;
    rc = dir_find_slot(fs, parent, name83, 0, &de, &de_lba, &de_off);
    if (rc != 0)
        return rc;
    if (de.attr & FAT16_ATTR_DIR)
        return -EISDIR;
    if (len == 0)
        return 0;

    uint32_t cluster_bytes = (uint32_t)fs->sectors_per_cluster * BLK_SECTOR_SIZE;
    uint64_t end = offset + len;
    if (end > 0xFFFFFFFFULL)
        return -EINVAL;

    if (de.cluster_lo < 2) {
        de.cluster_lo = fat16_alloc_cluster(fs);
        if (de.cluster_lo == 0)
            return -ENOSPC;
    }

    uint16_t c = de.cluster_lo;
    uint64_t pos = 0;
    while (pos + cluster_bytes <= offset) {
        uint16_t next = 0;
        if (fat16_read_fat(fs, c, &next) != 0)
            return -EIO;
        if (next < 2 || next >= 0xFFF8) {
            next = fat16_alloc_cluster(fs);
            if (next == 0)
                return -ENOSPC;
            if (fat16_write_fat(fs, c, next) != 0)
                return -EIO;
        }
        c = next;
        pos += cluster_bytes;
    }

    uint8_t sec[BLK_SECTOR_SIZE];
    uint64_t written = 0;
    while (written < len) {
        uint32_t base_lba = fs->data_lba + (uint32_t)(c - 2U) * fs->sectors_per_cluster;
        for (uint8_t s = 0; s < fs->sectors_per_cluster && written < len; s++) {
            uint64_t sec_start = pos + (uint64_t)s * BLK_SECTOR_SIZE;
            uint64_t sec_end = sec_start + BLK_SECTOR_SIZE;
            if (sec_end <= offset + written)
                continue;
            if (blk_read(fs->dev, base_lba + s, 1, sec) != 0)
                return -EIO;
            uint64_t in_off = (offset + written) - sec_start;
            uint64_t chunk = BLK_SECTOR_SIZE - in_off;
            if (chunk > len - written)
                chunk = len - written;
            memcpy(sec + in_off, (const uint8_t *)buf + written, (size_t)chunk);
            if (blk_write(fs->dev, base_lba + s, 1, sec) != 0)
                return -EIO;
            written += chunk;
        }
        pos += cluster_bytes;
        if (written < len) {
            uint16_t next = 0;
            if (fat16_read_fat(fs, c, &next) != 0)
                return -EIO;
            if (next < 2 || next >= 0xFFF8) {
                next = fat16_alloc_cluster(fs);
                if (next == 0)
                    return -ENOSPC;
                if (fat16_write_fat(fs, c, next) != 0)
                    return -EIO;
            }
            c = next;
        }
    }

    if (end > de.file_size)
        de.file_size = (uint32_t)end;
    return write_dirent_at(fs, de_lba, de_off, &de);
}

int fat16_readdir(struct fat16_fs *fs, const char *relpath, char *buf,
                  uint64_t len)
{
    if (!fs || !fs->mounted || !buf || len == 0)
        return -EINVAL;
    while (relpath && *relpath == '/')
        relpath++;

    uint16_t dir_cluster = 0;
    if (relpath && *relpath != '\0') {
        uint16_t parent = 0;
        uint8_t name83[11];
        int rc = resolve_parent(fs, relpath, &parent, name83);
        if (rc != 0)
            return rc;
        struct fat16_dirent de;
        rc = dir_find_slot(fs, parent, name83, 0, &de, 0, 0);
        if (rc != 0)
            return rc;
        if (!(de.attr & FAT16_ATTR_DIR))
            return -ENOTDIR;
        dir_cluster = de.cluster_lo;
    }

    uint64_t written = 0;
    uint8_t sec[BLK_SECTOR_SIZE];
    uint32_t max_sec = (dir_cluster == 0) ? fs->root_sectors : fs->sectors_per_cluster;
    uint32_t base_lba = (dir_cluster == 0)
                            ? fs->root_lba
                            : fs->data_lba + (uint32_t)(dir_cluster - 2U) * fs->sectors_per_cluster;

    for (uint32_t s = 0; s < max_sec; s++) {
        if (blk_read(fs->dev, base_lba + s, 1, sec) != 0)
            return -EIO;
        for (uint32_t off = 0; off < BLK_SECTOR_SIZE; off += 32) {
            const struct fat16_dirent *de = (const struct fat16_dirent *)(sec + off);
            if (de->name[0] == 0x00)
                return (int)written;
            if (de->name[0] == 0xE5 || de->name[0] == '.')
                continue;
            char name[16];
            size_t pos = 0;
            for (int i = 0; i < 8 && de->name[i] != ' '; i++)
                name[pos++] = (char)de->name[i];
            if (de->ext[0] != ' ') {
                name[pos++] = '.';
                for (int i = 0; i < 3 && de->ext[i] != ' '; i++)
                    name[pos++] = (char)de->ext[i];
            }
            name[pos] = '\0';
            if (written + pos + 1 > len)
                return (int)written;
            memcpy(buf + written, name, pos + 1);
            written += pos + 1;
        }
    }
    return (int)written;
}
