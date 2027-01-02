#include "keyboard.hpp"
#include "interrupts.hpp"
#include "kernel.hpp"
#include "mouse.hpp"
#include "paging.hpp"
#include "heap.hpp"
#include "pmm.hpp"
#include "ata.hpp"
#include "fat32.hpp"
#include "fs.hpp"
#include "process.hpp"
#include "ring3.hpp"
#include "shell.hpp"
#include "sync.hpp"
#include "task.hpp"
#include "usercopy.hpp"
#include "vga.hpp"
#include "fb.hpp"
#include "desktop.hpp"
#include "../include/version.hpp"

extern "C" uint8_t demo_hello_start[];
extern "C" uint8_t demo_hello_end[];
extern "C" uint8_t gui_app_start[];
extern "C" uint8_t gui_app_end[];
extern "C" uint8_t desktop_app_start[];
extern "C" uint8_t desktop_app_end[];
extern "C" uint8_t demo_pie_hello_start[];
extern "C" uint8_t demo_pie_hello_end[];

namespace {

void wait_real_ticks(uint64_t ticks_to_wait) {
    const uint64_t start = interrupts::ticks();
    while (interrupts::ticks() - start < ticks_to_wait) {
        asm volatile("hlt" : : : "memory");
    }
}

void print_hex32(uint32_t value) {
    char buf[9];
    const char* digits = "0123456789ABCDEF";
    for (int i = 7; i >= 0; --i) {
        buf[i] = digits[value & 0xF];
        value >>= 4;
    }
    buf[8] = 0;
    vga::print(buf);
}

}

extern "C" void kernel_main()
{
    vga::init();

    keyboard::init();
    interrupts::init();
    mouse::init();  // PS/2 mouse on IRQ 12 (Stage 13); needs interrupts active
    asm volatile("sti");

    wait_real_ticks(54);

    vga::clear(vga::Color::LightGrey, vga::Color::Black);

    vga::set_color(vga::Color::LightGreen, vga::Color::Black);
    vga::print("VenomOS Kernel: kernel_main() running in 64-bit Long Mode.\n\n");

    vga::set_color(vga::Color::White, vga::Color::Black);
    vga::print("Version      : " VENOMOS_VERSION "\n");
    vga::print("Architecture : x86_64\n");
    vga::print("Kernel       : Running\n\n");

    pmm::init();
    vga::print("Memory Manager  : initialized (see 'meminfo' for details)\n");

    vga::print("Kernel W^X        : ");
    if (paging::protect_kernel_image()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("enabled (code R+X, rodata R, data RW+NX, CR0.WP)\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    vga::print("Paging self-test: ");
    if (paging::self_test()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    vga::print("Framebuffer       : ");
    if (fb::init()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS (1024x768x32, phys 0x");
        print_hex32(static_cast<uint32_t>(fb::phys_addr()));
        vga::print(")\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("not enabled (VGA text mode stays active)\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    vga::print("Syscall pointer-validation self-test: ");
    if (usercopy::self_test()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);
    vga::set_color(vga::Color::White, vga::Color::Black);

    heap::init();
    task::init();

    vga::print("Syscall table self-test: ");
    if (interrupts::syscall_self_test()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    vga::print("Task lifecycle self-test: ");
    if (task::self_test()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    vga::print("Sync primitives self-test: ");
    if (sync::self_test()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    vga::print("Ring 3 stack-selection self-test: ");
    if (ring3::self_test()) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    vga::print("\n");

    vga::print("Disk (ATA)      : ");
    bool disk_ok = ata::init();
    if (disk_ok) {
        vga::set_color(vga::Color::LightGreen, vga::Color::Black);
        vga::print("PASS\n");
    } else {
        vga::set_color(vga::Color::LightRed, vga::Color::Black);
        vga::print("FAIL (no drive found - filesystem commands will not work)\n");
    }
    vga::set_color(vga::Color::White, vga::Color::Black);

    if (disk_ok) {

        bool fs_ok = fs::init();
        if (fs_ok) {
            vga::print("Filesystem      : VenomFS ready (see 'ls'/'cat'/'write'/'rm')\n");
        } else {
            vga::set_color(vga::Color::LightRed, vga::Color::Black);
            vga::print("Filesystem      : FAIL (VenomFS could not be mounted/formatted)\n");
            vga::set_color(vga::Color::White, vga::Color::Black);
        }

        vga::print("FAT32 volume   : ");
        if (fat32::mount_disk()) {
            if (fat32::self_test()) {
                vga::set_color(vga::Color::LightGreen, vga::Color::Black);
                vga::print("mounted read-only, self-test PASS (see 'fat ls')\n");
            } else {
                vga::set_color(vga::Color::LightRed, vga::Color::Black);
                vga::print("mounted, but the self-test FAILED\n");
            }
        } else {
            vga::print("not present (this disk image has no FAT32 volume)\n");
        }
        vga::set_color(vga::Color::White, vga::Color::Black);

        size_t demo_hello_size = static_cast<size_t>(demo_hello_end - demo_hello_start);
        if (fs_ok) {
            fs::write("hello.elf", demo_hello_start, demo_hello_size);
        }

        // A position-independent (ET_DYN) twin of the demo, so the shell can
        // run a PIE end to end: the loader must map it at PIE_BASE.
        size_t demo_pie_hello_size = static_cast<size_t>(demo_pie_hello_end - demo_pie_hello_start);
        if (fs_ok) {
            fs::write("hellopie.elf", demo_pie_hello_start, demo_pie_hello_size);
        }

        // Stage 16: first GUI app (window + widgets + click event loop).
        size_t gui_app_size = static_cast<size_t>(gui_app_end - gui_app_start);
        if (fs_ok) {
            fs::write("gui.elf", gui_app_start, gui_app_size);
        }

        // Stage 17.2: Desktop Shell (taskbar + launcher) as a user-mode ELF.
        size_t desktop_app_size = static_cast<size_t>(desktop_app_end - desktop_app_start);
        if (fs_ok) {
            fs::write("desktop.elf", desktop_app_start, desktop_app_size);
        }

        vga::print("ELF loader self-test: ");
        if (process::self_test()) {
            vga::set_color(vga::Color::LightGreen, vga::Color::Black);
            vga::print("PASS\n");
        } else {
            vga::set_color(vga::Color::LightRed, vga::Color::Black);
            vga::print("FAIL\n");
        }
        vga::set_color(vga::Color::White, vga::Color::Black);

        if (fs_ok) {
            vga::print("Filesystem error-handling self-test: ");
            if (fs::self_test()) {
                vga::set_color(vga::Color::LightGreen, vga::Color::Black);
                vga::print("PASS\n");
            } else {
                vga::set_color(vga::Color::LightRed, vga::Color::Black);
                vga::print("FAIL\n");
            }
            vga::set_color(vga::Color::White, vga::Color::Black);
        }
    }
    vga::print("\n");

    desktop::startup();
    shell::init();

    while (true)
    {
        asm volatile("hlt" : : : "memory");

        keyboard::poll();
        shell::tick();
        char shell_char = 0;
        while (keyboard::read_for_shell(&shell_char)) {
            shell::handle_char(shell_char);
        }
    }
}
