ASM        := nasm
CXX        := x86_64-elf-g++
LD         := x86_64-elf-ld
OBJCOPY    := x86_64-elf-objcopy

BUILD_DIR  := build
BOOT_DIR   := boot
KERNEL_DIR := kernel
INCLUDE_DIR:= include

STAGE1_SRC := $(BOOT_DIR)/stage1.asm
STAGE2_SRC := $(BOOT_DIR)/stage2.asm

STAGE1_BIN := $(BUILD_DIR)/stage1.bin
STAGE2_BIN := $(BUILD_DIR)/stage2.bin
IMAGE      := $(BUILD_DIR)/venomos.img

QEMU       := qemu-system-x86_64

CXXFLAGS := -ffreestanding -fno-exceptions -fno-rtti \
            -fno-stack-protector -mno-red-zone -mno-mmx -mno-sse -mno-sse2 \
            -nostdlib -Wall -Wextra -std=c++17 -Wa,--noexecstack \
            -I$(INCLUDE_DIR) -I$(KERNEL_DIR)

KERNEL_SECTOR_COUNT := 240
KERNEL_BUDGET_BYTES := $(shell echo $$(( $(KERNEL_SECTOR_COUNT) * 512 )))

KERNEL_OBJS := \
	$(BUILD_DIR)/kernel_entry.o \
	$(BUILD_DIR)/kernel.o \
	$(BUILD_DIR)/vga.o \
	$(BUILD_DIR)/fb.o \
	$(BUILD_DIR)/desktop.o \
	$(BUILD_DIR)/fb_font.o \
	$(BUILD_DIR)/keyboard.o \
	$(BUILD_DIR)/mouse.o \
	$(BUILD_DIR)/window.o \
	$(BUILD_DIR)/widget.o \
	$(BUILD_DIR)/interrupts.o \
	$(BUILD_DIR)/interrupts_asm.o \
	$(BUILD_DIR)/shell.o \
	$(BUILD_DIR)/snake.o \
	$(BUILD_DIR)/pmm.o \
	$(BUILD_DIR)/paging.o \
	$(BUILD_DIR)/heap.o \
	$(BUILD_DIR)/ring3.o \
	$(BUILD_DIR)/user_program_blob.o \
	$(BUILD_DIR)/stack_overflow_program_blob.o \
	$(BUILD_DIR)/process.o \
	$(BUILD_DIR)/demo_hello_blob.o \
	$(BUILD_DIR)/demo_pie_hello_blob.o \
	$(BUILD_DIR)/gui_app_blob.o \
	$(BUILD_DIR)/desktop_app_blob.o \
	$(BUILD_DIR)/task.o \
	$(BUILD_DIR)/sync.o \
	$(BUILD_DIR)/fd.o \
	$(BUILD_DIR)/syncobj.o \
	$(BUILD_DIR)/scheduler.o \
	$(BUILD_DIR)/task_stress.o \
	$(BUILD_DIR)/task_switch_asm.o \
	$(BUILD_DIR)/ata.o \
	$(BUILD_DIR)/fs.o \
	$(BUILD_DIR)/fat32.o \
	$(BUILD_DIR)/elf.o \
	$(BUILD_DIR)/usercopy.o

KERNEL_ELF := $(BUILD_DIR)/kernel.elf
KERNEL_RAW := $(BUILD_DIR)/kernel_raw.bin
KERNEL_BIN := $(BUILD_DIR)/kernel.bin

.PHONY: all clean run run-headless check-clean test-fat32 test-faults test-spawn

all: $(IMAGE)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(STAGE1_BIN): $(STAGE1_SRC) $(BOOT_DIR)/print.asm $(BOOT_DIR)/disk.asm | $(BUILD_DIR)
	$(ASM) -f bin -I $(BOOT_DIR)/ $(STAGE1_SRC) -o $(STAGE1_BIN)
	@size=$$(stat -c%s $(STAGE1_BIN)); \
	if [ "$$size" -ne 512 ]; then \
		echo "ERROR: stage1.bin is $$size bytes"; \
		exit 1; \
	fi
	@echo "[OK] stage1.bin is exactly 512 bytes"

$(STAGE2_BIN): $(STAGE2_SRC) $(BOOT_DIR)/print.asm $(BOOT_DIR)/a20.asm $(BOOT_DIR)/gdt.asm $(BOOT_DIR)/disk.asm $(BOOT_DIR)/mmap.asm $(BOOT_DIR)/vesa.asm | $(BUILD_DIR)
	$(ASM) -f bin -I $(BOOT_DIR)/ $(STAGE2_SRC) -o $(STAGE2_BIN)
	@size=$$(stat -c%s $(STAGE2_BIN)); \
	if [ "$$size" -ne 3072 ]; then \
		echo "ERROR: stage2.bin is $$size bytes"; \
		exit 1; \
	fi
	@echo "[OK] stage2.bin is exactly 3072 bytes"

$(BUILD_DIR)/kernel_entry.o: $(KERNEL_DIR)/kernel_entry.asm | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/kernel_entry.asm -o $(BUILD_DIR)/kernel_entry.o

$(BUILD_DIR)/kernel.o: $(KERNEL_DIR)/kernel.cpp $(KERNEL_DIR)/kernel.hpp $(KERNEL_DIR)/vga.hpp $(KERNEL_DIR)/fb.hpp $(KERNEL_DIR)/desktop.hpp $(KERNEL_DIR)/keyboard.hpp $(KERNEL_DIR)/interrupts.hpp $(KERNEL_DIR)/shell.hpp $(KERNEL_DIR)/pmm.hpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/heap.hpp $(KERNEL_DIR)/task.hpp $(KERNEL_DIR)/sync.hpp $(KERNEL_DIR)/ata.hpp $(KERNEL_DIR)/fs.hpp $(KERNEL_DIR)/process.hpp $(KERNEL_DIR)/usercopy.hpp $(KERNEL_DIR)/ring3.hpp $(KERNEL_DIR)/mouse.hpp $(INCLUDE_DIR)/version.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/kernel.cpp -o $(BUILD_DIR)/kernel.o

$(BUILD_DIR)/vga.o: $(KERNEL_DIR)/vga.cpp $(KERNEL_DIR)/vga.hpp $(INCLUDE_DIR)/io.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/vga.cpp -o $(BUILD_DIR)/vga.o

$(BUILD_DIR)/fb.o: $(KERNEL_DIR)/fb.cpp $(KERNEL_DIR)/fb.hpp $(KERNEL_DIR)/fb_font.hpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/pmm.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/fb.cpp -o $(BUILD_DIR)/fb.o

$(BUILD_DIR)/fb_font.o: $(KERNEL_DIR)/fb_font.cpp $(KERNEL_DIR)/fb_font.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/fb_font.cpp -o $(BUILD_DIR)/fb_font.o

$(BUILD_DIR)/desktop.o: $(KERNEL_DIR)/desktop.cpp $(KERNEL_DIR)/desktop.hpp $(KERNEL_DIR)/fb.hpp $(KERNEL_DIR)/fs.hpp $(KERNEL_DIR)/mouse.hpp $(KERNEL_DIR)/process.hpp $(KERNEL_DIR)/vga.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/desktop.cpp -o $(BUILD_DIR)/desktop.o

$(BUILD_DIR)/keyboard.o: $(KERNEL_DIR)/keyboard.cpp $(KERNEL_DIR)/keyboard.hpp $(INCLUDE_DIR)/io.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/keyboard.cpp -o $(BUILD_DIR)/keyboard.o

$(BUILD_DIR)/mouse.o: $(KERNEL_DIR)/mouse.cpp $(KERNEL_DIR)/mouse.hpp $(KERNEL_DIR)/fb.hpp $(INCLUDE_DIR)/io.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/mouse.cpp -o $(BUILD_DIR)/mouse.o

$(BUILD_DIR)/window.o: $(KERNEL_DIR)/window.cpp $(KERNEL_DIR)/window.hpp $(KERNEL_DIR)/fb.hpp $(KERNEL_DIR)/mouse.hpp $(KERNEL_DIR)/widget.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/window.cpp -o $(BUILD_DIR)/window.o

$(BUILD_DIR)/widget.o: $(KERNEL_DIR)/widget.cpp $(KERNEL_DIR)/widget.hpp $(KERNEL_DIR)/fb.hpp $(KERNEL_DIR)/window.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/widget.cpp -o $(BUILD_DIR)/widget.o

$(BUILD_DIR)/interrupts.o: $(KERNEL_DIR)/interrupts.cpp $(KERNEL_DIR)/interrupts.hpp $(KERNEL_DIR)/fb.hpp $(KERNEL_DIR)/fd.hpp $(KERNEL_DIR)/fs.hpp $(KERNEL_DIR)/keyboard.hpp $(KERNEL_DIR)/mouse.hpp $(KERNEL_DIR)/widget.hpp $(KERNEL_DIR)/window.hpp $(KERNEL_DIR)/process.hpp $(KERNEL_DIR)/scheduler.hpp $(KERNEL_DIR)/syncobj.hpp $(KERNEL_DIR)/task.hpp $(KERNEL_DIR)/usercopy.hpp $(INCLUDE_DIR)/io.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/interrupts.cpp -o $(BUILD_DIR)/interrupts.o

$(BUILD_DIR)/interrupts_asm.o: $(KERNEL_DIR)/interrupts.asm | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/interrupts.asm -o $(BUILD_DIR)/interrupts_asm.o

$(BUILD_DIR)/shell.o: $(KERNEL_DIR)/shell.cpp $(KERNEL_DIR)/shell.hpp $(KERNEL_DIR)/snake.hpp $(KERNEL_DIR)/sync.hpp $(KERNEL_DIR)/vga.hpp $(KERNEL_DIR)/window.hpp $(KERNEL_DIR)/heap.hpp $(KERNEL_DIR)/pmm.hpp $(KERNEL_DIR)/ring3.hpp $(KERNEL_DIR)/task.hpp $(KERNEL_DIR)/fs.hpp $(KERNEL_DIR)/process.hpp $(INCLUDE_DIR)/version.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/shell.cpp -o $(BUILD_DIR)/shell.o

$(BUILD_DIR)/snake.o: $(KERNEL_DIR)/snake.cpp $(KERNEL_DIR)/snake.hpp $(KERNEL_DIR)/keyboard.hpp $(KERNEL_DIR)/vga.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/snake.cpp -o $(BUILD_DIR)/snake.o

$(BUILD_DIR)/pmm.o: $(KERNEL_DIR)/pmm.cpp $(KERNEL_DIR)/pmm.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/pmm.cpp -o $(BUILD_DIR)/pmm.o

$(BUILD_DIR)/paging.o: $(KERNEL_DIR)/paging.cpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/pmm.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/paging.cpp -o $(BUILD_DIR)/paging.o

$(BUILD_DIR)/heap.o: $(KERNEL_DIR)/heap.cpp $(KERNEL_DIR)/heap.hpp $(KERNEL_DIR)/pmm.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/heap.cpp -o $(BUILD_DIR)/heap.o

$(BUILD_DIR)/ring3.o: $(KERNEL_DIR)/ring3.cpp $(KERNEL_DIR)/ring3.hpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/pmm.hpp $(KERNEL_DIR)/heap.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/ring3.cpp -o $(BUILD_DIR)/ring3.o

$(BUILD_DIR)/task.o: $(KERNEL_DIR)/task.cpp $(KERNEL_DIR)/task.hpp $(KERNEL_DIR)/fd.hpp $(KERNEL_DIR)/syncobj.hpp $(KERNEL_DIR)/heap.hpp $(KERNEL_DIR)/interrupts.hpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/ring3.hpp $(KERNEL_DIR)/scheduler.hpp $(KERNEL_DIR)/sync.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/task.cpp -o $(BUILD_DIR)/task.o

$(BUILD_DIR)/sync.o: $(KERNEL_DIR)/sync.cpp $(KERNEL_DIR)/sync.hpp $(KERNEL_DIR)/task.hpp $(KERNEL_DIR)/heap.hpp $(KERNEL_DIR)/interrupts.hpp $(KERNEL_DIR)/scheduler.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/sync.cpp -o $(BUILD_DIR)/sync.o

$(BUILD_DIR)/fd.o: $(KERNEL_DIR)/fd.cpp $(KERNEL_DIR)/fd.hpp $(KERNEL_DIR)/fs.hpp $(KERNEL_DIR)/keyboard.hpp $(KERNEL_DIR)/task.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/fd.cpp -o $(BUILD_DIR)/fd.o

$(BUILD_DIR)/syncobj.o: $(KERNEL_DIR)/syncobj.cpp $(KERNEL_DIR)/syncobj.hpp $(KERNEL_DIR)/sync.hpp $(KERNEL_DIR)/task.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/syncobj.cpp -o $(BUILD_DIR)/syncobj.o

$(BUILD_DIR)/task_stress.o: $(KERNEL_DIR)/task_stress.cpp $(KERNEL_DIR)/task.hpp $(KERNEL_DIR)/heap.hpp $(KERNEL_DIR)/interrupts.hpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/pmm.hpp $(KERNEL_DIR)/scheduler.hpp $(KERNEL_DIR)/vga.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/task_stress.cpp -o $(BUILD_DIR)/task_stress.o

$(BUILD_DIR)/scheduler.o: $(KERNEL_DIR)/scheduler.cpp $(KERNEL_DIR)/scheduler.hpp $(KERNEL_DIR)/task.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/scheduler.cpp -o $(BUILD_DIR)/scheduler.o

$(BUILD_DIR)/task_switch_asm.o: $(KERNEL_DIR)/task_switch.asm | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/task_switch.asm -o $(BUILD_DIR)/task_switch_asm.o

$(BUILD_DIR)/ata.o: $(KERNEL_DIR)/ata.cpp $(KERNEL_DIR)/ata.hpp $(INCLUDE_DIR)/io.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/ata.cpp -o $(BUILD_DIR)/ata.o

$(BUILD_DIR)/fs.o: $(KERNEL_DIR)/fs.cpp $(KERNEL_DIR)/fs.hpp $(KERNEL_DIR)/ata.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/fs.cpp -o $(BUILD_DIR)/fs.o

$(BUILD_DIR)/fat32.o: $(KERNEL_DIR)/fat32.cpp $(KERNEL_DIR)/fat32.hpp $(KERNEL_DIR)/ata.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/fat32.cpp -o $(BUILD_DIR)/fat32.o

$(BUILD_DIR)/elf.o: $(KERNEL_DIR)/elf.cpp $(KERNEL_DIR)/elf.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/elf.cpp -o $(BUILD_DIR)/elf.o

$(BUILD_DIR)/usercopy.o: $(KERNEL_DIR)/usercopy.cpp $(KERNEL_DIR)/usercopy.hpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/elf.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $(KERNEL_DIR)/usercopy.cpp -o $(BUILD_DIR)/usercopy.o

$(BUILD_DIR)/user_program.bin: $(KERNEL_DIR)/user_program.asm | $(BUILD_DIR)
	$(ASM) -f bin $(KERNEL_DIR)/user_program.asm -o $(BUILD_DIR)/user_program.bin

$(BUILD_DIR)/user_program_blob.o: $(KERNEL_DIR)/user_program_blob.asm $(BUILD_DIR)/user_program.bin | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/user_program_blob.asm -o $(BUILD_DIR)/user_program_blob.o

$(BUILD_DIR)/stack_overflow_program.bin: $(KERNEL_DIR)/stack_overflow_program.asm | $(BUILD_DIR)
	$(ASM) -f bin $(KERNEL_DIR)/stack_overflow_program.asm -o $(BUILD_DIR)/stack_overflow_program.bin

$(BUILD_DIR)/stack_overflow_program_blob.o: $(KERNEL_DIR)/stack_overflow_program_blob.asm $(BUILD_DIR)/stack_overflow_program.bin | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/stack_overflow_program_blob.asm -o $(BUILD_DIR)/stack_overflow_program_blob.o

$(BUILD_DIR)/process.o: $(KERNEL_DIR)/process.cpp $(KERNEL_DIR)/process.hpp $(KERNEL_DIR)/elf.hpp $(KERNEL_DIR)/fs.hpp $(KERNEL_DIR)/heap.hpp $(KERNEL_DIR)/paging.hpp $(KERNEL_DIR)/pmm.hpp $(KERNEL_DIR)/ring3.hpp $(KERNEL_DIR)/task.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Os -c $(KERNEL_DIR)/process.cpp -o $(BUILD_DIR)/process.o

$(BUILD_DIR)/demo_elf_obj.o: $(KERNEL_DIR)/demo_elf.asm | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/demo_elf.asm -o $(BUILD_DIR)/demo_elf_obj.o

$(BUILD_DIR)/demo_hello.elf: $(BUILD_DIR)/demo_elf_obj.o $(KERNEL_DIR)/user_link.ld
	$(LD) -m elf_x86_64 -T $(KERNEL_DIR)/user_link.ld -o $(BUILD_DIR)/demo_hello.elf $(BUILD_DIR)/demo_elf_obj.o

$(BUILD_DIR)/demo_hello_blob.o: $(KERNEL_DIR)/demo_hello_blob.asm $(BUILD_DIR)/demo_hello.elf | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/demo_hello_blob.asm -o $(BUILD_DIR)/demo_hello_blob.o

# Static PIE variant of the demo: same position-independent object, linked
# with -pie -static (no relocations, no interpreter) so it is a genuine
# ET_DYN executable the kernel's ELF loader must place at PIE_BASE.
$(BUILD_DIR)/demo_hello_pie.elf: $(BUILD_DIR)/demo_elf_obj.o | $(BUILD_DIR)
	$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack -o $(BUILD_DIR)/demo_hello_pie.elf $(BUILD_DIR)/demo_elf_obj.o

$(BUILD_DIR)/demo_pie_hello_blob.o: $(KERNEL_DIR)/demo_pie_hello_blob.asm $(BUILD_DIR)/demo_hello_pie.elf | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/demo_pie_hello_blob.asm -o $(BUILD_DIR)/demo_pie_hello_blob.o

# Stage 16: the first GUI app. A static PIE (no relocations) staged into
# VenomFS at boot and run with `run gui.elf` (after `gfx`).
$(BUILD_DIR)/gui_app_obj.o: $(KERNEL_DIR)/gui_app.asm | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/gui_app.asm -o $(BUILD_DIR)/gui_app_obj.o

$(BUILD_DIR)/gui.elf: $(BUILD_DIR)/gui_app_obj.o | $(BUILD_DIR)
	$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack -s -o $(BUILD_DIR)/gui.elf $(BUILD_DIR)/gui_app_obj.o

$(BUILD_DIR)/gui_app_blob.o: $(KERNEL_DIR)/gui_app_blob.asm $(BUILD_DIR)/gui.elf | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/gui_app_blob.asm -o $(BUILD_DIR)/gui_app_blob.o

# Stage 17.2: the Desktop Shell. A standalone static PIE ring 3 application
# staged into VenomFS as desktop.elf and launched by the `desktop` boot.cfg
# token (needs graphics mode, active via `gfx` or that token itself).
$(BUILD_DIR)/desktop_app_obj.o: $(KERNEL_DIR)/desktop.asm | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/desktop.asm -o $(BUILD_DIR)/desktop_app_obj.o

$(BUILD_DIR)/desktop.elf: $(BUILD_DIR)/desktop_app_obj.o | $(BUILD_DIR)
	$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack -s -o $(BUILD_DIR)/desktop.elf $(BUILD_DIR)/desktop_app_obj.o

$(BUILD_DIR)/desktop_app_blob.o: $(KERNEL_DIR)/desktop_blob.asm $(BUILD_DIR)/desktop.elf | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/desktop_blob.asm -o $(BUILD_DIR)/desktop_app_blob.o

# A second static PIE used by the host-tooling tests: built from
# demo_piething.asm, which is never embedded in the kernel.
$(BUILD_DIR)/demo_piething.o: $(KERNEL_DIR)/demo_piething.asm | $(BUILD_DIR)
	$(ASM) -f elf64 $(KERNEL_DIR)/demo_piething.asm -o $(BUILD_DIR)/demo_piething.o

$(BUILD_DIR)/demo_piething_pie.elf: $(BUILD_DIR)/demo_piething.o | $(BUILD_DIR)
	$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack \
		-o $(BUILD_DIR)/demo_piething_pie.elf $(BUILD_DIR)/demo_piething.o

.PHONY: install-programs test-mkvenomfs

# Stage user programs into the VenomFS area of the image built by `make`,
# using the host-side tool - no kernel rebuild needed. Each FILES entry is
# NAME=SRC as the tool expects, for example:
#   make install-programs FILES=piething.elf=build/demo_piething_pie.elf
install-programs: $(IMAGE)
	python3 tools/mkvenomfs.py $(IMAGE) $(FILES)

# Host-side test of tools/mkvenomfs.py (needs only python3, no QEMU).
test-mkvenomfs:
	python3 tools/mkvenomfs_test.py

$(KERNEL_ELF): $(KERNEL_OBJS) $(KERNEL_DIR)/linker.ld
	$(LD) -m elf_x86_64 -z noexecstack -T $(KERNEL_DIR)/linker.ld -nostdlib -o $(KERNEL_ELF) $(KERNEL_OBJS)

$(KERNEL_RAW): $(KERNEL_ELF)
	$(OBJCOPY) -O binary $(KERNEL_ELF) $(KERNEL_RAW)

$(KERNEL_BIN): $(KERNEL_RAW)
	@size=$$(stat -c%s $(KERNEL_RAW)); \
	if [ "$$size" -gt $(KERNEL_BUDGET_BYTES) ]; then \
		echo "ERROR: Kernel too large"; \
		exit 1; \
	fi
	cp $(KERNEL_RAW) $(KERNEL_BIN)
	truncate -s $(KERNEL_BUDGET_BYTES) $(KERNEL_BIN)

# The disk holds VenomFS in its first 16 MiB (sectors 0..32767) and a 34 MiB
# FAT32 volume right after it (sector 32768, see fat32::DISK_VOLUME_LBA).
FAT_IMG   := $(BUILD_DIR)/fat32.img
FAT_FILES := $(wildcard tools/fatroot/*)

$(FAT_IMG): tools/mkfat32.py $(FAT_FILES) | $(BUILD_DIR)
	python3 tools/mkfat32.py $(FAT_IMG) 34 $(foreach f,$(FAT_FILES),$(notdir $(f))=$(f))

$(IMAGE): $(STAGE1_BIN) $(STAGE2_BIN) $(KERNEL_BIN) $(FAT_IMG)
	cat $(STAGE1_BIN) $(STAGE2_BIN) $(KERNEL_BIN) > $(IMAGE)
	dd if=/dev/zero bs=1 count=0 seek=16777216 of=$(IMAGE) 2>/dev/null
	cat $(FAT_IMG) >> $(IMAGE)

run: $(IMAGE)
	$(QEMU) -drive format=raw,file=$(IMAGE),if=ide -boot c

run-headless: $(IMAGE)
	$(QEMU) -drive format=raw,file=$(IMAGE),if=ide -boot c -display none -serial mon:stdio

clean:
	rm -rf $(BUILD_DIR)

# Repository hygiene: fails if git tracks any generated build output.
check-clean:
	@bad=$$(git ls-files -- '$(BUILD_DIR)/*' '*.o' '*.img' '*.elf' '*.bin' 2>/dev/null); \
	if [ -n "$$bad" ]; then echo "Generated files are tracked by git:"; echo "$$bad"; exit 1; fi; \
	echo "OK: no build outputs are tracked."

# Host-side test of the FAT32 driver (needs only g++ and python3, no QEMU).
test-fat32:
	@mkdir -p $(BUILD_DIR)/hosttest
	printf 'Hello from a FAT32 volume!\n' > $(BUILD_DIR)/hosttest/FATTEST.TXT
	python3 -c "print('0123456789abcdef'*200)" > $(BUILD_DIR)/hosttest/BIG.TXT
	python3 tools/mkfat32.py $(BUILD_DIR)/hosttest/fat.img 34 --fragment FATTEST.TXT=$(BUILD_DIR)/hosttest/FATTEST.TXT BIG.TXT=$(BUILD_DIR)/hosttest/BIG.TXT DOCS/NOTES.TXT=$(BUILD_DIR)/hosttest/FATTEST.TXT
	g++ -std=c++17 -fno-exceptions -fno-rtti -I $(KERNEL_DIR) -o $(BUILD_DIR)/hosttest/fat32_test tests/fat32_host_test.cpp $(KERNEL_DIR)/fat32.cpp
	$(BUILD_DIR)/hosttest/fat32_test $(BUILD_DIR)/hosttest/fat.img

# Boots QEMU with faulting ring 3 programs (needs qemu and python3).
test-faults:
	python3 tests/ring3_fault_test.py CXX="$(CXX)" LD="$(LD)" OBJCOPY="$(OBJCOPY)"

# Boots QEMU with a ring 3 program that spawns a child (needs qemu and python3).
test-spawn:
	python3 tests/ring3_spawn_test.py CXX="$(CXX)" LD="$(LD)" OBJCOPY="$(OBJCOPY)"
