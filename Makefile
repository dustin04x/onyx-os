SHELL := /bin/sh

BUILD_DIR := build
LOG_DIR := $(BUILD_DIR)/logs
OBJ_DIR := $(BUILD_DIR)/obj
KERNEL_ELF := $(BUILD_DIR)/kernel.elf
ISO := $(BUILD_DIR)/onyx.iso
LIMINE_DIR := third_party/limine
LIMINE_TOOL := $(LIMINE_DIR)/limine

CC := gcc

# Kernel build flags. The kernel is freestanding: no libc, no runtime, no SSE.
KERNEL_INCLUDES := -Ikernel/include
KERNEL_ARCH_FLAGS := -m64 -march=x86-64 -mtune=generic -mcmodel=kernel -mno-red-zone -fno-pic -fno-pie
ASFLAGS := -g $(KERNEL_INCLUDES) $(KERNEL_ARCH_FLAGS)
CFLAGS := -std=gnu11 -g -O2 -Wall -Wextra -Werror \
	-ffreestanding -fno-builtin -fstack-protector-strong -mstack-protector-guard=global \
	-fno-stack-check -fno-lto \
	$(KERNEL_ARCH_FLAGS) -mno-mmx -mno-sse -mno-sse2 -mno-80387 -mno-avx \
	-fno-asynchronous-unwind-tables -fno-unwind-tables -fno-omit-frame-pointer -fcf-protection=none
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

# Freestanding userspace init program built as an ELF at 0x400000.
USER_DIR := user
USER_ELF := $(BUILD_DIR)/user.elf
SHELL_ELF := $(BUILD_DIR)/shell.elf
USER_OBJ_DIR := $(BUILD_DIR)/user-obj
SHELL_OBJ_DIR := $(BUILD_DIR)/shell-obj
USER_ASM_SRCS := $(wildcard user/src/*.S)
USER_C_SRCS := $(filter-out user/src/shell.c,$(wildcard user/src/*.c))
USER_OBJS := $(patsubst user/src/%.S,$(USER_OBJ_DIR)/%.o,$(USER_ASM_SRCS)) \
	$(patsubst user/src/%.c,$(USER_OBJ_DIR)/%.o,$(USER_C_SRCS))
SHELL_ASM_SRCS := user/src/start.S
SHELL_C_SRCS := user/src/shell.c user/src/libc.c
SHELL_OBJS := $(patsubst user/src/%.S,$(SHELL_OBJ_DIR)/%.o,$(SHELL_ASM_SRCS)) \
	$(patsubst user/src/%.c,$(SHELL_OBJ_DIR)/%.o,$(SHELL_C_SRCS))
USER_ASFLAGS := -g -m64 -march=x86-64 -mtune=generic -mno-red-zone -fno-pic -fno-pie
USER_CFLAGS := -std=gnu11 -g -O2 -Wall -Wextra -Werror \
	-ffreestanding -fno-builtin -fstack-protector-strong -mstack-protector-guard=global -fno-stack-check -fno-lto \
	-m64 -march=x86-64 -mtune=generic -mcmodel=small -mno-red-zone -fno-pic -fno-pie \
	-mno-mmx -mno-sse -mno-sse2 -mno-80387 -mno-avx \
	-fno-asynchronous-unwind-tables -fno-unwind-tables -fno-omit-frame-pointer -fcf-protection=none \
	-I$(USER_DIR)/include
USER_LDFLAGS := -nostdlib -static -no-pie \
	-Wl,--build-id=none -Wl,-z,max-page-size=0x1000 \
	-Wl,-T,$(USER_DIR)/user.ld -Wl,-Map,$(BUILD_DIR)/user.map

GDB_HOST ?= 127.0.0.1
GDB_PORT ?= 1234
PYTHON ?= .venv/bin/python
# TCG stays the deterministic default; pass QEMU_ACCEL=kvm or use the *-kvm
# targets for optional KVM acceleration (validated up front, no silent fallback).
QEMU_ACCEL ?= tcg,thread=single
# Bounded QEMU boot checks; UEFI firmware initialization needs a longer margin.
SERIAL_TIMEOUT ?= 8
UEFI_SERIAL_TIMEOUT ?= 15
USB_IMG := $(BUILD_DIR)/onyx-usb.img
export GDB_HOST GDB_PORT ISO

SELFTEST_UD_DIR := $(BUILD_DIR)/selftest-ud
SELFTEST_GP_DIR := $(BUILD_DIR)/selftest-gp
SELFTEST_PF_DIR := $(BUILD_DIR)/selftest-pf
SELFTEST_BIG_DIR := $(BUILD_DIR)/selftest-bigkernel
SELFTEST_UD_OBJS := $(patsubst kernel/src/%.S,$(SELFTEST_UD_DIR)/obj/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(SELFTEST_UD_DIR)/obj/%.o,$(KERNEL_C_SRCS)) \
	$(SELFTEST_UD_DIR)/obj/exceptions.o
SELFTEST_GP_OBJS := $(patsubst kernel/src/%.S,$(SELFTEST_GP_DIR)/obj/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(SELFTEST_GP_DIR)/obj/%.o,$(KERNEL_C_SRCS)) \
	$(SELFTEST_GP_DIR)/obj/exceptions.o
SELFTEST_PF_OBJS := $(patsubst kernel/src/%.S,$(SELFTEST_PF_DIR)/obj/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(SELFTEST_PF_DIR)/obj/%.o,$(KERNEL_C_SRCS)) \
	$(SELFTEST_PF_DIR)/obj/exceptions.o
SELFTEST_BIG_OBJS := $(patsubst kernel/src/%.S,$(SELFTEST_BIG_DIR)/obj/%.o,$(KERNEL_ASM_SRCS)) \
	$(patsubst kernel/src/%.c,$(SELFTEST_BIG_DIR)/obj/%.o,$(KERNEL_C_SRCS)) \
	$(SELFTEST_BIG_DIR)/obj/exceptions.o

LIMINE_FILES := $(addprefix $(LIMINE_DIR)/,BOOTX64.EFI limine-bios.sys limine-bios-cd.bin limine-uefi-cd.bin)

.PHONY: all iso usb run-serial run-serial-kvm run-serial-uefi run-debug run-debug-kvm \
	debugger debug debug-kvm selftest run-selftest test test-property fuzz test-integration test-e2e test-cov \
	lint typecheck static docs-check verify clean

.DELETE_ON_ERROR:

all: iso

iso: $(ISO)

# Raw hybrid BIOS/UEFI image suitable for writing to a USB device/disk.
usb: $(USB_IMG)

run-serial: $(ISO)
	QEMU_ACCEL="$(QEMU_ACCEL)" sh scripts/run_serial.sh "$(ISO)" "$(LOG_DIR)/serial.log" "serial boot OK" "$(SERIAL_TIMEOUT)"

run-serial-kvm: $(ISO)
	QEMU_ACCEL=kvm sh scripts/run_serial.sh "$(ISO)" "$(LOG_DIR)/serial-kvm.log" "serial boot OK" "$(SERIAL_TIMEOUT)"

run-serial-uefi: $(ISO)
	ONYX_BOOT_MODE=uefi QEMU_ACCEL="$(QEMU_ACCEL)" sh scripts/run_serial.sh "$(ISO)" "$(LOG_DIR)/serial-uefi.log" "serial boot OK" "$(UEFI_SERIAL_TIMEOUT)"

# Foreground QEMU with a loopback-only GDB stub by default; run `make debugger` separately.
run-debug: $(ISO)
	QEMU_ACCEL="$(QEMU_ACCEL)" sh scripts/run_qemu_debug.sh

run-debug-kvm: $(ISO)
	QEMU_ACCEL=kvm sh scripts/run_qemu_debug.sh

debugger: $(KERNEL_ELF)
	PYTHONPATH=debugger $(PYTHON) -m baremetal_onyx --kernel "$(KERNEL_ELF)" \
		--host "$(GDB_HOST)" --port "$(GDB_PORT)"

# One-command wrapper: boot QEMU, run the TUI, clean up QEMU on exit.
debug: $(ISO) $(KERNEL_ELF)
	QEMU_ACCEL="$(QEMU_ACCEL)" PYTHON="$(PYTHON)" sh scripts/run_debug.sh "$(ISO)" "$(KERNEL_ELF)" \
		"$(GDB_HOST)" "$(GDB_PORT)"

debug-kvm: $(ISO) $(KERNEL_ELF)
	QEMU_ACCEL=kvm PYTHON="$(PYTHON)" sh scripts/run_debug.sh "$(ISO)" "$(KERNEL_ELF)" \
		"$(GDB_HOST)" "$(GDB_PORT)"

$(LIMINE_TOOL): $(LIMINE_DIR)/limine.c $(LIMINE_DIR)/limine-bios-hdd.h $(LIMINE_DIR)/Makefile scripts/verify_limine.sh
	sh scripts/verify_limine.sh "$(LIMINE_DIR)"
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

$(USER_OBJ_DIR)/%.o: user/src/%.S
	@mkdir -p $(USER_OBJ_DIR)
	$(CC) $(USER_ASFLAGS) -MMD -MP -c $< -o $@

$(USER_OBJ_DIR)/%.o: user/src/%.c
	@mkdir -p $(USER_OBJ_DIR)
	$(CC) $(USER_CFLAGS) -MMD -MP -c $< -o $@

$(USER_ELF): $(USER_OBJS) user/user.ld
	@mkdir -p $(BUILD_DIR)
	$(CC) $(USER_LDFLAGS) -o $@ $(USER_OBJS)

$(SHELL_OBJ_DIR)/%.o: user/src/%.S
	@mkdir -p $(SHELL_OBJ_DIR)
	$(CC) $(USER_ASFLAGS) -MMD -MP -c $< -o $@

$(SHELL_OBJ_DIR)/%.o: user/src/%.c
	@mkdir -p $(SHELL_OBJ_DIR)
	$(CC) $(USER_CFLAGS) -MMD -MP -c $< -o $@

$(SHELL_ELF): $(SHELL_OBJS) user/user.ld
	@mkdir -p $(BUILD_DIR)
	$(CC) $(USER_LDFLAGS) -o $@ $(SHELL_OBJS)

$(ISO): $(KERNEL_ELF) $(USER_ELF) $(SHELL_ELF) kernel/limine.conf user/hello.txt scripts/make_iso.sh scripts/verify_limine.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(BUILD_DIR)" ISO="$(ISO)" KERNEL_ELF="$(KERNEL_ELF)" \
		USER_ELF="$(USER_ELF)" SHELL_ELF="$(SHELL_ELF)" HELLO_TXT="user/hello.txt" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

$(USB_IMG): $(ISO) scripts/make_usb.sh
	ISO="$(ISO)" USB_IMG="$(USB_IMG)" sh scripts/make_usb.sh

# Exception selftest images live under their own directories and never touch
# build/kernel.elf, build/onyx.iso, or the normal object/map files.
$(SELFTEST_UD_DIR)/obj/%.o: kernel/src/%.S
	@mkdir -p $(dir $@)
	$(CC) $(ASFLAGS) -MMD -MP -c $< -o $@

$(SELFTEST_UD_DIR)/obj/%.o: kernel/src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_UD -MMD -MP -c $< -o $@

$(SELFTEST_UD_DIR)/obj/%.o: kernel/selftests/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_UD -MMD -MP -c $< -o $@

$(SELFTEST_UD_DIR)/kernel.elf: $(SELFTEST_UD_OBJS) kernel/linker.ld
	@mkdir -p $(SELFTEST_UD_DIR)
	$(CC) $(SELFTEST_LDFLAGS) -Wl,-Map,$(SELFTEST_UD_DIR)/kernel.map -o $@ $(SELFTEST_UD_OBJS)

$(SELFTEST_UD_DIR)/onyx.iso: $(SELFTEST_UD_DIR)/kernel.elf $(USER_ELF) kernel/limine.conf user/hello.txt scripts/make_iso.sh scripts/verify_limine.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(SELFTEST_UD_DIR)" ISO="$@" KERNEL_ELF="$(SELFTEST_UD_DIR)/kernel.elf" \
		USER_ELF="$(USER_ELF)" SHELL_ELF="$(SHELL_ELF)" HELLO_TXT="user/hello.txt" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

$(SELFTEST_GP_DIR)/obj/%.o: kernel/src/%.S
	@mkdir -p $(dir $@)
	$(CC) $(ASFLAGS) -MMD -MP -c $< -o $@

$(SELFTEST_GP_DIR)/obj/%.o: kernel/src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_GP -MMD -MP -c $< -o $@

$(SELFTEST_GP_DIR)/obj/%.o: kernel/selftests/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_GP -MMD -MP -c $< -o $@

$(SELFTEST_GP_DIR)/kernel.elf: $(SELFTEST_GP_OBJS) kernel/linker.ld
	@mkdir -p $(SELFTEST_GP_DIR)
	$(CC) $(SELFTEST_LDFLAGS) -Wl,-Map,$(SELFTEST_GP_DIR)/kernel.map -o $@ $(SELFTEST_GP_OBJS)

$(SELFTEST_GP_DIR)/onyx.iso: $(SELFTEST_GP_DIR)/kernel.elf $(USER_ELF) kernel/limine.conf user/hello.txt scripts/make_iso.sh scripts/verify_limine.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(SELFTEST_GP_DIR)" ISO="$@" KERNEL_ELF="$(SELFTEST_GP_DIR)/kernel.elf" \
		USER_ELF="$(USER_ELF)" SHELL_ELF="$(SHELL_ELF)" HELLO_TXT="user/hello.txt" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

$(SELFTEST_BIG_DIR)/obj/%.o: kernel/src/%.S
	@mkdir -p $(dir $@)
	$(CC) $(ASFLAGS) -MMD -MP -c $< -o $@

$(SELFTEST_BIG_DIR)/obj/%.o: kernel/src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_BIG_KERNEL -MMD -MP -c $< -o $@

$(SELFTEST_BIG_DIR)/obj/%.o: kernel/selftests/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_BIG_KERNEL -MMD -MP -c $< -o $@

$(SELFTEST_BIG_DIR)/kernel.elf: $(SELFTEST_BIG_OBJS) kernel/linker.ld
	@mkdir -p $(SELFTEST_BIG_DIR)
	$(CC) $(SELFTEST_LDFLAGS) -Wl,-Map,$(SELFTEST_BIG_DIR)/kernel.map -o $@ $(SELFTEST_BIG_OBJS)

$(SELFTEST_BIG_DIR)/onyx.iso: $(SELFTEST_BIG_DIR)/kernel.elf $(USER_ELF) kernel/limine.conf user/hello.txt scripts/make_iso.sh scripts/verify_limine.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(SELFTEST_BIG_DIR)" ISO="$@" KERNEL_ELF="$(SELFTEST_BIG_DIR)/kernel.elf" \
		USER_ELF="$(USER_ELF)" SHELL_ELF="$(SHELL_ELF)" HELLO_TXT="user/hello.txt" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

# Exception selftest images live under their own directories and never touch
# build/kernel.elf, build/onyx.iso, or the normal object/map files.
$(SELFTEST_PF_DIR)/obj/%.o: kernel/src/%.S
	@mkdir -p $(dir $@)
	$(CC) $(ASFLAGS) -MMD -MP -c $< -o $@

$(SELFTEST_PF_DIR)/obj/%.o: kernel/src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_PF -MMD -MP -c $< -o $@

$(SELFTEST_PF_DIR)/obj/%.o: kernel/selftests/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(KERNEL_INCLUDES) -DONYX_SELFTEST_PF -MMD -MP -c $< -o $@

$(SELFTEST_PF_DIR)/kernel.elf: $(SELFTEST_PF_OBJS) kernel/linker.ld
	@mkdir -p $(SELFTEST_PF_DIR)
	$(CC) $(SELFTEST_LDFLAGS) -Wl,-Map,$(SELFTEST_PF_DIR)/kernel.map -o $@ $(SELFTEST_PF_OBJS)

$(SELFTEST_PF_DIR)/onyx.iso: $(SELFTEST_PF_DIR)/kernel.elf $(USER_ELF) kernel/limine.conf user/hello.txt scripts/make_iso.sh scripts/verify_limine.sh $(LIMINE_FILES) $(LIMINE_TOOL)
	BUILD_DIR="$(SELFTEST_PF_DIR)" ISO="$@" KERNEL_ELF="$(SELFTEST_PF_DIR)/kernel.elf" \
		USER_ELF="$(USER_ELF)" SHELL_ELF="$(SHELL_ELF)" HELLO_TXT="user/hello.txt" \
		LIMINE_DIR="$(LIMINE_DIR)" sh scripts/make_iso.sh

selftest: $(SELFTEST_UD_DIR)/onyx.iso $(SELFTEST_GP_DIR)/onyx.iso $(SELFTEST_PF_DIR)/onyx.iso $(SELFTEST_BIG_DIR)/onyx.iso
	@mkdir -p $(LOG_DIR)
	sh scripts/run_serial.sh "$(SELFTEST_UD_DIR)/onyx.iso" "$(LOG_DIR)/selftest-ud.log" "EXCEPTION: vector=6" "$(SERIAL_TIMEOUT)"
	grep -qF "exception handler halted" "$(LOG_DIR)/selftest-ud.log"
	sh scripts/run_serial.sh "$(SELFTEST_GP_DIR)/onyx.iso" "$(LOG_DIR)/selftest-gp.log" "EXCEPTION: vector=13" "$(SERIAL_TIMEOUT)"
	grep -qF "exception handler halted" "$(LOG_DIR)/selftest-gp.log"
	sh scripts/run_serial.sh "$(SELFTEST_PF_DIR)/onyx.iso" "$(LOG_DIR)/selftest-pf.log" "EXCEPTION: vector=14" "$(SERIAL_TIMEOUT)"
	grep -qF "exception handler halted" "$(LOG_DIR)/selftest-pf.log"
	sh scripts/run_serial.sh "$(SELFTEST_BIG_DIR)/onyx.iso" "$(LOG_DIR)/selftest-bigkernel.log" "workload started" "$(SERIAL_TIMEOUT)"
	grep -qF "wx remap ok" "$(LOG_DIR)/selftest-bigkernel.log"
	grep -qF "selftest: adversarial refcounts ok" "$(LOG_DIR)/selftest-bigkernel.log"
	grep -qF "selftest: adversarial alloc-exhaustion ok" "$(LOG_DIR)/selftest-bigkernel.log"
	grep -qF "selftest: adversarial multi-pt-bounds ok" "$(LOG_DIR)/selftest-bigkernel.log"
	grep -qF "selftest: adversarial wx-remap ok" "$(LOG_DIR)/selftest-bigkernel.log"
	grep -qF "selftest: adversarial done" "$(LOG_DIR)/selftest-bigkernel.log"
	@echo "selftest PASS: #UD vector 6, #GP vector 13, #PF vector 14, >2 MiB multi-PT boot, adversarial paging/allocator/mapping/W^X tests"

run-selftest: selftest

test:
	$(PYTHON) -m pytest debugger/tests/unit

# Deterministic property tests (Hypothesis max_examples=200, derandomized).
test-property:
	$(PYTHON) -m pytest debugger/tests/property -m property -q

# Extended nightly fuzz run (Hypothesis max_examples=10000). Failures are kept
# under .hypothesis/examples/ for CI artifact upload.
fuzz:
	ONYX_HYPOTHESIS_PROFILE=onyx-fuzz $(PYTHON) -m pytest debugger/tests/property -m fuzz -q

test-integration: $(ISO)
	$(PYTHON) -m pytest debugger/tests/integration -m integration

# Textual Pilot E2E (fakes only, no QEMU).
test-e2e:
	$(PYTHON) -m pytest debugger/tests/e2e -m e2e

verify:
	sh scripts/verify.sh

lint:
	$(PYTHON) -m ruff check debugger scripts
	$(PYTHON) -m ruff format --check debugger scripts

typecheck:
	$(PYTHON) -m mypy --strict --explicit-package-bases debugger

static: lint typecheck
	@if command -v shellcheck >/dev/null 2>&1; then \
		shellcheck --severity=error scripts/*.sh; \
	else \
		echo "shellcheck not installed; skipping"; \
	fi

test-cov:
	@mkdir -p $(BUILD_DIR)
	$(PYTHON) -m pytest debugger/tests/unit debugger/tests/property \
		--cov=debugger/baremetal_onyx --cov-branch \
		--cov-report=term-missing --cov-report=xml:$(BUILD_DIR)/coverage.xml \
		--cov-fail-under=80

docs-check:
	@echo "docs-check: basic marker validation"
	@test -f README.md && test -f DEVELOPMENT.md && echo "docs present"

clean:
	rm -rf $(BUILD_DIR)

-include $(KERNEL_OBJS:.o=.d) $(USER_OBJS:.o=.d) $(SELFTEST_UD_OBJS:.o=.d) $(SELFTEST_GP_OBJS:.o=.d) \
	$(SELFTEST_PF_OBJS:.o=.d) $(SELFTEST_BIG_OBJS:.o=.d)
