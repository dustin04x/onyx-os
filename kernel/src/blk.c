/* ATA PIO (28-bit LBA) block driver and MBR partition parser. */
#include "blk.h"
#include "mem.h"
#include "serial.h"

#define ATA_IO_BASE   0x1F0
#define ATA_CTRL_BASE 0x3F6

#define ATA_REG_DATA     (ATA_IO_BASE + 0)
#define ATA_REG_ERROR    (ATA_IO_BASE + 1)
#define ATA_REG_SECCOUNT (ATA_IO_BASE + 2)
#define ATA_REG_LBA0     (ATA_IO_BASE + 3)
#define ATA_REG_LBA1     (ATA_IO_BASE + 4)
#define ATA_REG_LBA2     (ATA_IO_BASE + 5)
#define ATA_REG_DRIVE    (ATA_IO_BASE + 6)
#define ATA_REG_STATUS   (ATA_IO_BASE + 7)
#define ATA_REG_COMMAND  (ATA_IO_BASE + 7)

#define ATA_CMD_READ_PIO  0x20
#define ATA_CMD_WRITE_PIO 0x30
#define ATA_CMD_CACHE_FLUSH 0xE7
#define ATA_CMD_IDENTIFY  0xEC

#define ATA_SR_BSY 0x80
#define ATA_SR_DRQ 0x08
#define ATA_SR_ERR 0x01
#define ATA_SR_DF  0x20

struct mbr_part {
    uint8_t status;
    uint8_t chs_first[3];
    uint8_t type;
    uint8_t chs_last[3];
    uint32_t lba_start;
    uint32_t sector_count;
} __attribute__((packed));

static struct blk_dev g_devs[BLK_MAX_DEVS];

static inline void outb(uint16_t port, uint8_t val)
{
    __asm__ volatile("outb %0, %1" : : "a"(val), "Nd"(port));
}

static inline uint8_t inb(uint16_t port)
{
    uint8_t val;
    __asm__ volatile("inb %1, %0" : "=a"(val) : "Nd"(port));
    return val;
}

static inline uint16_t inw(uint16_t port)
{
    uint16_t val;
    __asm__ volatile("inw %1, %0" : "=a"(val) : "Nd"(port));
    return val;
}

static inline void outw(uint16_t port, uint16_t val)
{
    __asm__ volatile("outw %0, %1" : : "a"(val), "Nd"(port));
}

static void ata_io_delay(void)
{
    (void)inb(ATA_CTRL_BASE);
    (void)inb(ATA_CTRL_BASE);
    (void)inb(ATA_CTRL_BASE);
    (void)inb(ATA_CTRL_BASE);
}

static int ata_wait_not_busy(void)
{
    for (int i = 0; i < 1000000; i++) {
        uint8_t st = inb(ATA_REG_STATUS);
        if (!(st & ATA_SR_BSY))
            return 0;
    }
    return -1;
}

static int ata_wait_drq(void)
{
    for (int i = 0; i < 1000000; i++) {
        uint8_t st = inb(ATA_REG_STATUS);
        if (st & (ATA_SR_ERR | ATA_SR_DF))
            return -1;
        if (!(st & ATA_SR_BSY) && (st & ATA_SR_DRQ))
            return 0;
    }
    return -1;
}

static int ata_pio_read(struct blk_dev *dev, uint64_t lba, uint32_t count, void *buf)
{
    if (!dev || !buf || count == 0)
        return -1;
    uint64_t abs_lba = dev->lba_offset + lba;
    if (lba + count > dev->sector_count || abs_lba + count > (1ULL << 28))
        return -1;

    uint16_t *wbuf = (uint16_t *)buf;
    for (uint32_t s = 0; s < count; s++) {
        uint64_t cur = abs_lba + s;
        if (ata_wait_not_busy() != 0)
            return -1;
        outb(ATA_REG_DRIVE, (uint8_t)(0xE0 | ((cur >> 24) & 0x0F)));
        outb(ATA_REG_SECCOUNT, 1);
        outb(ATA_REG_LBA0, (uint8_t)(cur & 0xFF));
        outb(ATA_REG_LBA1, (uint8_t)((cur >> 8) & 0xFF));
        outb(ATA_REG_LBA2, (uint8_t)((cur >> 16) & 0xFF));
        outb(ATA_REG_COMMAND, ATA_CMD_READ_PIO);
        ata_io_delay();
        if (ata_wait_drq() != 0)
            return -1;
        for (int i = 0; i < 256; i++)
            wbuf[s * 256 + i] = inw(ATA_REG_DATA);
    }
    return 0;
}

static int ata_pio_write(struct blk_dev *dev, uint64_t lba, uint32_t count, const void *buf)
{
    if (!dev || !buf || count == 0)
        return -1;
    uint64_t abs_lba = dev->lba_offset + lba;
    if (lba + count > dev->sector_count || abs_lba + count > (1ULL << 28))
        return -1;

    const uint16_t *wbuf = (const uint16_t *)buf;
    for (uint32_t s = 0; s < count; s++) {
        uint64_t cur = abs_lba + s;
        if (ata_wait_not_busy() != 0)
            return -1;
        outb(ATA_REG_DRIVE, (uint8_t)(0xE0 | ((cur >> 24) & 0x0F)));
        outb(ATA_REG_SECCOUNT, 1);
        outb(ATA_REG_LBA0, (uint8_t)(cur & 0xFF));
        outb(ATA_REG_LBA1, (uint8_t)((cur >> 8) & 0xFF));
        outb(ATA_REG_LBA2, (uint8_t)((cur >> 16) & 0xFF));
        outb(ATA_REG_COMMAND, ATA_CMD_WRITE_PIO);
        ata_io_delay();
        if (ata_wait_drq() != 0)
            return -1;
        for (int i = 0; i < 256; i++)
            outw(ATA_REG_DATA, wbuf[s * 256 + i]);
        outb(ATA_REG_COMMAND, ATA_CMD_CACHE_FLUSH);
        (void)ata_wait_not_busy();
    }
    return 0;
}

static struct blk_dev *blk_register(const char *name, uint64_t lba_offset,
                                    uint64_t sector_count)
{
    for (int i = 0; i < BLK_MAX_DEVS; i++) {
        if (!g_devs[i].used) {
            memset(&g_devs[i], 0, sizeof(g_devs[i]));
            g_devs[i].used = 1;
            size_t n = 0;
            while (name[n] && n + 1 < sizeof(g_devs[i].name)) {
                g_devs[i].name[n] = name[n];
                n++;
            }
            g_devs[i].name[n] = '\0';
            g_devs[i].sector_size = BLK_SECTOR_SIZE;
            g_devs[i].lba_offset = lba_offset;
            g_devs[i].sector_count = sector_count;
            g_devs[i].read_sectors = ata_pio_read;
            g_devs[i].write_sectors = ata_pio_write;
            return &g_devs[i];
        }
    }
    return NULL;
}

void blk_init(void)
{
    memset(g_devs, 0, sizeof(g_devs));

    /* Disable ATA interrupts (nIEN) and probe primary master. */
    outb(ATA_CTRL_BASE, 0x02);
    outb(ATA_REG_DRIVE, 0xA0);
    ata_io_delay();
    outb(ATA_REG_SECCOUNT, 0);
    outb(ATA_REG_LBA0, 0);
    outb(ATA_REG_LBA1, 0);
    outb(ATA_REG_LBA2, 0);
    outb(ATA_REG_COMMAND, ATA_CMD_IDENTIFY);
    ata_io_delay();

    uint8_t status = inb(ATA_REG_STATUS);
    if (status == 0 || status == 0xFF) {
        serial_write("blk: no primary ATA drive\n");
        return;
    }
    if (ata_wait_drq() != 0) {
        serial_write("blk: ATA identify failed\n");
        return;
    }

    uint16_t id[256];
    for (int i = 0; i < 256; i++)
        id[i] = inw(ATA_REG_DATA);

    uint32_t sectors = ((uint32_t)id[61] << 16) | (uint32_t)id[60];
    if (sectors == 0) {
        serial_write("blk: ATA drive reports 0 sectors\n");
        return;
    }

    struct blk_dev *hda = blk_register("hda", 0, sectors);
    if (!hda)
        return;

    serial_write("blk: hda sectors=");
    serial_write_dec(sectors);
    serial_write("\n");

    /* Parse MBR partition table at LBA 0. */
    uint8_t mbr[BLK_SECTOR_SIZE];
    if (blk_read(hda, 0, 1, mbr) != 0)
        return;
    if (mbr[510] != 0x55 || mbr[511] != 0xAA)
        return;

    const struct mbr_part *parts = (const struct mbr_part *)(mbr + 446);
    for (int p = 0; p < 4; p++) {
        if (parts[p].type == 0 || parts[p].sector_count == 0)
            continue;
        if ((uint64_t)parts[p].lba_start + parts[p].sector_count > sectors)
            continue;
        char pname[16] = "hda1";
        pname[3] = (char)('1' + p);
        (void)blk_register(pname, parts[p].lba_start, parts[p].sector_count);
        serial_write("blk: ");
        serial_write(pname);
        serial_write(" lba=");
        serial_write_dec(parts[p].lba_start);
        serial_write(" count=");
        serial_write_dec(parts[p].sector_count);
        serial_write("\n");
    }
}

struct blk_dev *blk_find(const char *name)
{
    if (!name)
        return NULL;
    for (int i = 0; i < BLK_MAX_DEVS; i++) {
        if (!g_devs[i].used)
            continue;
        const char *a = g_devs[i].name;
        const char *b = name;
        while (*a && *a == *b) {
            a++;
            b++;
        }
        if (*a == '\0' && *b == '\0')
            return &g_devs[i];
    }
    return NULL;
}

int blk_read(struct blk_dev *dev, uint64_t lba, uint32_t count, void *buf)
{
    if (!dev || !dev->read_sectors)
        return -1;
    return dev->read_sectors(dev, lba, count, buf);
}

int blk_write(struct blk_dev *dev, uint64_t lba, uint32_t count, const void *buf)
{
    if (!dev || !dev->write_sectors)
        return -1;
    return dev->write_sectors(dev, lba, count, buf);
}
