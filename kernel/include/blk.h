/* Block device abstraction, ATA PIO driver, and MBR partition table parser. */
#ifndef ONYX_BLK_H
#define ONYX_BLK_H

#include <stdint.h>
#include <stddef.h>

#define BLK_SECTOR_SIZE 512U
#define BLK_MAX_DEVS    8

struct blk_dev {
    char name[16];
    int used;
    uint32_t sector_size;
    uint64_t lba_offset;
    uint64_t sector_count;
    int (*read_sectors)(struct blk_dev *dev, uint64_t lba, uint32_t count, void *buf);
    int (*write_sectors)(struct blk_dev *dev, uint64_t lba, uint32_t count, const void *buf);
    void *priv;
};

/* Probe primary ATA PIO drive and MBR partitions. */
void blk_init(void);

/* Look up a registered block device by name (e.g. "hda", "hda1"). */
struct blk_dev *blk_find(const char *name);

/* Read/write sectors relative to the device's lba_offset. */
int blk_read(struct blk_dev *dev, uint64_t lba, uint32_t count, void *buf);
int blk_write(struct blk_dev *dev, uint64_t lba, uint32_t count, const void *buf);

#endif /* ONYX_BLK_H */
