/* Verified Limine boot information and concise serial summary. */
#ifndef ONYX_BOOTINFO_H
#define ONYX_BOOTINFO_H

#include <stdint.h>

struct limine_memmap_entry;
struct limine_file;

/* Verified Limine boot information and concise serial summary. */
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
    struct limine_memmap_entry **memmap_entries;
    uint64_t usable_regions;
    uint64_t usable_bytes;
    uint64_t reserved_regions;
    uint64_t reserved_bytes;

    int modules_available;
    uint64_t module_count;
    struct limine_file **modules;
};

void bootinfo_collect(struct bootinfo *info);
void bootinfo_print(const struct bootinfo *info);

#endif
