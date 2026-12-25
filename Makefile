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
	-ffreestanding -fno-builtin -fno-stack-protector -fno-stack-check -fno-lto \
	$(KERNEL_ARCH_FLAGS) -mno-mmx -mno-sse -mno-sse2 -mno-80387 -mno-avx \
	-fno-asynchronous-unwind-tables -fno-unwind-tables -fno-omit-frame-pointer
LDFLAGS := -nostdlib -static -no-pie \
	-Wl,--build-id=none -Wl,-z,max-page-size=0x1000 \
	-Wl,-T,kernel/linker.ld -Wl,-Map,$(BUILD_DIR)/kernel.map
SELFTEST_LDFLAGS := -nostdlib -static -no-pie \
	-Wl,--build-id=none -Wl,-z,max-page-size=0x1000 \
	-Wl,-T,kernel/linker.ld

KERNEL_ASM_SRCS := $(wildcard kernel/src/*.S)
KERNEL_C_SRCS := $(wildcard kernel/src/*.c)
KERNEL_OBJS := $(patsubst kernel/src/%.S,$(OBJ_DIR)/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(OBJ_DIR)/%.o,$(KERNEL_C_SRCS))

GDB_HOST ?= 127.0.0.1
GDB_PORT ?= 1234
PYTHON ?= .venv/bin/python

SELFTEST_UD_DIR := $(BUILD_DIR)/selftest-ud
SELFTEST_GP_DIR := $(BUILD_DIR)/selftest-gp
SELFTEST_UD_OBJS := $(patsubst kernel/src/%.S,$(SELFTEST_UD_DIR)/obj/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(SELFTEST_UD_DIR)/obj/%.o,$(KERNEL_C_SRCS))
SELFTEST_GP_OBJS := $(patsubst kernel/src/%.S,$(SELFTEST_GP_DIR)/obj/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(SELFTEST_GP_DIR)/obj/%.o,$(KERNEL_C_SRCS))

LIMINE_FILES := $(addprefix $(LIMINE_DIR)/,BOOTX64.EFI limine-bios.sys limine-bios-cd.bin limine-uefi-cd.bin)

.PHONY: all iso run-serial run-debug debugger debug selftest run-selftest test test-integration verify clean

all: iso

iso: $(ISO)

run-serial: $(ISO)
	sh scripts/run_serial.sh "$(ISO)" "$(LOG_DIR)/serial.log" "serial boot OK" 4

# Foreground QEMU with a GDB stub; run `make debugger` in a second terminal.
run-debug: $(ISO)
	@mkdir -p $(LOG_DIR)
	qemu-system-x86_64 -M q35 -m 128M -display none -monitor none -nic none \
		-no-reboot -boot d -cdrom "$(ISO)" -accel tcg,thread=single \
		-serial stdio -gdb "tcp:$(GDB_HOST):$(GDB_PORT)"

debugger: $(KERNEL_ELF)
	PYTHONPATH=debugger $(PYTHON) -m ironcore_debugger --kernel "$(KERNEL_ELF)" \
		--host "$(GDB_HOST)" --port "$(GDB_PORT)"

# One-command wrapper: boot QEMU, run the TUI, clean up QEMU on exit.
debug: $(ISO) $(KERNEL_ELF)
	PYTHON="$(PYTHON)" sh scripts/run_debug.sh "$(ISO)" "$(KERNEL_ELF)" \
		"$(GDB_HOST)" "$(GDB_PORT)"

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

# Exception selftest images live under their own directories and never touch
# build/kernel.elf, build/ironcore.iso, or the normal object/map files.
$(SELFTEST_UD_DIR)/obj/%.o: kernel/src/%.S
	@mkdir -p $(dir $@)
	$(CC) $(ASFLAGS) -MMD -MP -c $< -o $@

$(SELFTEST_UD_DIR)/obj/%.o: kernel/src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DIRONCORE_SELFTEST_UD -MMD -MP -c $< -o $@

$(SELFTEST_UD_DIR)/kernel.elf: $(SELFTEST_UD_OBJS) kernel/linker.ld
	@mkdir -p $(SELFTEST_UD_DIR)
	$(CC) $(SELFTEST_LDFLAGS) -Wl,-Map,$(SELFTEST_UD_DIR)/kernel.map -o $@ $(SELFTEST_UD_OBJS)

$(SELFTEST_UD_DIR)/ironcore.iso: $(SELFTEST_UD_DIR)/kernel.elf kernel/limine.conf scripts/make_iso.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(SELFTEST_UD_DIR)" ISO="$@" KERNEL_ELF="$(SELFTEST_UD_DIR)/kernel.elf" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

$(SELFTEST_GP_DIR)/obj/%.o: kernel/src/%.S
	@mkdir -p $(dir $@)
	$(CC) $(ASFLAGS) -MMD -MP -c $< -o $@

$(SELFTEST_GP_DIR)/obj/%.o: kernel/src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DIRONCORE_SELFTEST_GP -MMD -MP -c $< -o $@

$(SELFTEST_GP_DIR)/kernel.elf: $(SELFTEST_GP_OBJS) kernel/linker.ld
	@mkdir -p $(SELFTEST_GP_DIR)
	$(CC) $(SELFTEST_LDFLAGS) -Wl,-Map,$(SELFTEST_GP_DIR)/kernel.map -o $@ $(SELFTEST_GP_OBJS)

$(SELFTEST_GP_DIR)/ironcore.iso: $(SELFTEST_GP_DIR)/kernel.elf kernel/limine.conf scripts/make_iso.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(SELFTEST_GP_DIR)" ISO="$@" KERNEL_ELF="$(SELFTEST_GP_DIR)/kernel.elf" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

selftest: $(SELFTEST_UD_DIR)/ironcore.iso $(SELFTEST_GP_DIR)/ironcore.iso
	@mkdir -p $(LOG_DIR)
	sh scripts/run_serial.sh "$(SELFTEST_UD_DIR)/ironcore.iso" "$(LOG_DIR)/selftest-ud.log" "EXCEPTION: vector=6" 4
	grep -qF "exception handler halted" "$(LOG_DIR)/selftest-ud.log"
	sh scripts/run_serial.sh "$(SELFTEST_GP_DIR)/ironcore.iso" "$(LOG_DIR)/selftest-gp.log" "EXCEPTION: vector=13" 4
	grep -qF "exception handler halted" "$(LOG_DIR)/selftest-gp.log"
	@echo "selftest PASS: #UD vector 6 and #GP vector 13 halted as expected"

run-selftest: selftest

test:
	$(PYTHON) -m pytest debugger/tests/unit

test-integration: $(ISO)
	$(PYTHON) -m pytest debugger/tests/integration -m integration

verify:
	sh scripts/verify.sh

clean:
	rm -rf $(BUILD_DIR)

-include $(KERNEL_OBJS:.o=.d) $(SELFTEST_UD_OBJS:.o=.d) $(SELFTEST_GP_OBJS:.o=.d)
