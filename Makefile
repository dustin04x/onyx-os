SHELL := /bin/sh

BUILD_DIR := build
LOG_DIR := $(BUILD_DIR)/logs
OBJ_DIR := $(BUILD_DIR)/obj
KERNEL_ELF := $(BUILD_DIR)/kernel.elf
ISO := $(BUILD_DIR)/ironcore.iso
LIMINE_DIR := third_party/limine
LIMINE_TOOL := $(LIMINE_DIR)/limine

CC := gcc

# Kernel build flags. The kernel is freestanding: no libc, no runtime, no SSE.
KERNEL_INCLUDES := -Ikernel/include
KERNEL_ARCH_FLAGS := -m64 -mcmodel=kernel -mno-red-zone -fno-pic -fno-pie
ASFLAGS := -g $(KERNEL_INCLUDES) $(KERNEL_ARCH_FLAGS)
CFLAGS := -std=gnu11 -g -O2 -Wall -Wextra -Werror \
	-ffreestanding -fno-stack-protector -fno-stack-check -fno-lto \
	$(KERNEL_ARCH_FLAGS) -mno-mmx -mno-sse -mno-sse2 -mno-80387 -mno-avx \
	-fno-asynchronous-unwind-tables -fno-unwind-tables -fno-omit-frame-pointer
LDFLAGS := -nostdlib -static -no-pie \
	-Wl,--build-id=none -Wl,-z,max-page-size=0x1000 \
	-Wl,-T,kernel/linker.ld -Wl,-Map,$(BUILD_DIR)/kernel.map

KERNEL_ASM_SRCS := $(wildcard kernel/src/*.S)
KERNEL_C_SRCS := $(wildcard kernel/src/*.c)
KERNEL_OBJS := $(patsubst kernel/src/%.S,$(OBJ_DIR)/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(OBJ_DIR)/%.o,$(KERNEL_C_SRCS))

LIMINE_FILES := $(addprefix $(LIMINE_DIR)/,BOOTX64.EFI limine-bios.sys limine-bios-cd.bin limine-uefi-cd.bin)

.PHONY: all iso clean

all: iso

iso: $(ISO)

$(LIMINE_TOOL): $(LIMINE_DIR)/limine.c $(LIMINE_DIR)/limine-bios-hdd.h $(LIMINE_DIR)/Makefile
	$(MAKE) -C $(LIMINE_DIR) limine

$(OBJ_DIR)/%.o: kernel/src/%.S
	@mkdir -p $(OBJ_DIR)
	$(CC) $(ASFLAGS) -MMD -MP -c $< -o $@

$(OBJ_DIR)/%.o: kernel/src/%.c
	@mkdir -p $(OBJ_DIR)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -MMD -MP -c $< -o $@

$(KERNEL_ELF): $(KERNEL_OBJS) kernel/linker.ld
	@mkdir -p $(BUILD_DIR)
	$(CC) $(LDFLAGS) -o $@ $(KERNEL_OBJS)

$(ISO): $(KERNEL_ELF) kernel/limine.conf scripts/make_iso.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(BUILD_DIR)" ISO="$(ISO)" KERNEL_ELF="$(KERNEL_ELF)" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

clean:
	rm -rf $(BUILD_DIR)

-include $(KERNEL_OBJS:.o=.d)
