/* FAT16 filesystem driver over struct blk_dev. */
#ifndef ONYX_FAT16_H
#define ONYX_FAT16_H

#include <stdint.h>
#include <stddef.h>

struct blk_dev;
struct onyx_stat;

struct fat16_fs {
    struct blk_dev *dev;
    uint16_t bytes_per_sector;
    uint8_t sectors_per_cluster;
    uint16_t reserved_sectors;
    uint8_t num_fats;
    uint16_t root_entries;
    uint16_t sectors_per_fat;
    uint32_t fat_lba;
    uint32_t root_lba;
    uint32_t root_sectors;
    uint32_t data_lba;
    uint32_t total_clusters;
    int mounted;
};

int fat16_format(struct blk_dev *dev);
int fat16_mount(struct blk_dev *dev, struct fat16_fs *fs);

int fat16_stat(struct fat16_fs *fs, const char *relpath, struct onyx_stat *st);
int fat16_create(struct fat16_fs *fs, const char *relpath);
int fat16_mkdir(struct fat16_fs *fs, const char *relpath);
int fat16_unlink(struct fat16_fs *fs, const char *relpath);
int fat16_rmdir(struct fat16_fs *fs, const char *relpath);
int fat16_truncate(struct fat16_fs *fs, const char *relpath);
int fat16_read(struct fat16_fs *fs, const char *relpath, void *buf,
               uint64_t len, uint64_t offset, uint64_t *out_n);
int fat16_write(struct fat16_fs *fs, const char *relpath, const void *buf,
                uint64_t len, uint64_t offset);
int fat16_readdir(struct fat16_fs *fs, const char *relpath, char *buf,
                  uint64_t len);

#endif /* ONYX_FAT16_H */
