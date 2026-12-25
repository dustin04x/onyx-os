/* Verified Limine boot information and concise serial summary. */
#ifndef IRONCORE_BOOTINFO_H
#define IRONCORE_BOOTINFO_H

#include <stdint.h>

struct bootinfo {
    int bootloader_available;
    const char *bootloader_name;
    const char *bootloader_version;

    int hhdm_available;
    uint64_t hhdm_offset;

    int executable_available;
    uint64_t executable_physical_base;
    uint64_t executable_virtual_base;

    int memmap_available;
    uint64_t memmap_region_count;
    uint64_t usable_regions;
    uint64_t usable_bytes;
    uint64_t reserved_regions;
    uint64_t reserved_bytes;
};

void bootinfo_collect(struct bootinfo *info);
void bootinfo_print(const struct bootinfo *info);

#endif
