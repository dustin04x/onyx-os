/* Limine boot information requests and concise serial summary.
 * All responses are checked for NULL before dereferencing. */
#include <stdint.h>

#include "bootinfo.h"
#include "limine.h"
#include "serial.h"

/* Requests must live between the Limine request markers (.limine_requests). */
__attribute__((used, section(".limine_requests")))
static volatile struct limine_bootloader_info_request bootloader_info_request = {
    .id = LIMINE_BOOTLOADER_INFO_REQUEST_ID,
    .revision = 0,
    .response = 0,
};

__attribute__((used, section(".limine_requests")))
static volatile struct limine_hhdm_request hhdm_request = {
    .id = LIMINE_HHDM_REQUEST_ID,
    .revision = 0,
    .response = 0,
};

__attribute__((used, section(".limine_requests")))
static volatile struct limine_memmap_request memmap_request = {
    .id = LIMINE_MEMMAP_REQUEST_ID,
    .revision = 0,
    .response = 0,
};

__attribute__((used, section(".limine_requests")))
static volatile struct limine_executable_address_request executable_address_request = {
    .id = LIMINE_EXECUTABLE_ADDRESS_REQUEST_ID,
    .revision = 0,
    .response = 0,
};

__attribute__((used, section(".limine_requests")))
static volatile struct limine_module_request module_request = {
    .id = LIMINE_MODULE_REQUEST_ID,
    .revision = 0,
    .response = 0,
    .internal_module_count = 0,
    .internal_modules = 0,
};

void bootinfo_collect(struct bootinfo *info)
{
    *info = (struct bootinfo){0};

    struct limine_bootloader_info_response *loader = bootloader_info_request.response;
    if (loader != 0) {
        info->bootloader_available = 1;
        info->bootloader_name = loader->name;
        info->bootloader_version = loader->version;
    }

    struct limine_hhdm_response *hhdm = hhdm_request.response;
    if (hhdm != 0) {
        info->hhdm_available = 1;
        info->hhdm_offset = hhdm->offset;
    }

    struct limine_executable_address_response *exec = executable_address_request.response;
    if (exec != 0) {
        info->executable_available = 1;
        info->executable_physical_base = exec->physical_base;
        info->executable_virtual_base = exec->virtual_base;
    }

    struct limine_module_response *modules = module_request.response;
    if (modules != 0 && modules->modules != 0) {
        info->modules_available = 1;
        info->module_count = modules->module_count;
        info->modules = modules->modules;
    }

    struct limine_memmap_response *memmap = memmap_request.response;
    if (memmap != 0 && memmap->entries != 0) {
        info->memmap_available = 1;
        info->memmap_region_count = memmap->entry_count;
        info->memmap_entries = memmap->entries;

        for (uint64_t i = 0; i < memmap->entry_count; i++) {
            struct limine_memmap_entry *entry = memmap->entries[i];
            if (entry == 0)
                continue;

            if (entry->type == LIMINE_MEMMAP_USABLE) {
                info->usable_regions++;
                info->usable_bytes += entry->length;
            } else if (entry->type == LIMINE_MEMMAP_RESERVED) {
                info->reserved_regions++;
                info->reserved_bytes += entry->length;
            }
        }
    }
}

static void print_field(const char *name, uint64_t value)
{
    serial_write(name);
    serial_write_hex(value);
}

void bootinfo_print(const struct bootinfo *info)
{
    if (info->bootloader_available) {
        serial_write("Limine bootloader: ");
        serial_write(info->bootloader_name ? info->bootloader_name : "?");
        serial_write(" ");
        serial_write(info->bootloader_version ? info->bootloader_version : "?");
        serial_write("\n");
    } else {
        serial_write("Limine bootloader: unavailable\n");
    }

    if (info->hhdm_available) {
        print_field("HHDM offset: ", info->hhdm_offset);
        serial_write("\n");
    } else {
        serial_write("HHDM offset: unavailable\n");
    }

    if (info->executable_available) {
        print_field("Executable physical base: ", info->executable_physical_base);
        serial_write("\n");
        print_field("Executable virtual base: ", info->executable_virtual_base);
        serial_write("\n");
    } else {
        serial_write("Executable address: unavailable\n");
    }

    if (info->memmap_available) {
        serial_write("Memmap regions: ");
        serial_write_dec(info->memmap_region_count);
        serial_write("\n");

        serial_write("Usable memory: regions=");
        serial_write_dec(info->usable_regions);
        print_field(" total=", info->usable_bytes);
        serial_write("\n");

        serial_write("Reserved memory: regions=");
        serial_write_dec(info->reserved_regions);
        print_field(" total=", info->reserved_bytes);
        serial_write("\n");
    } else {
        serial_write("Memmap: unavailable\n");
    }

    serial_write("Modules: ");
    serial_write_dec(info->module_count);
    serial_write("\n");
}
