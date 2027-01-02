#include "interrupts.hpp"

#include "../include/io.hpp"
#include "fb.hpp"
#include "fd.hpp"
#include "fs.hpp"
#include "heap.hpp"
#include "keyboard.hpp"
#include "mouse.hpp"
#include "syncobj.hpp"
#include "process.hpp"
#include "ring3.hpp"
#include "scheduler.hpp"
#include "task.hpp"
#include "usercopy.hpp"
#include "vga.hpp"
#include "widget.hpp"
#include "window.hpp"

extern "C" void* isr_stub_table[];

namespace {

constexpr uint8_t PIC1_COMMAND = 0x20;
constexpr uint8_t PIC1_DATA = 0x21;
constexpr uint8_t PIC2_COMMAND = 0xA0;
constexpr uint8_t PIC2_DATA = 0xA1;
constexpr uint8_t PIC_EOI = 0x20;
constexpr uint8_t PIC_ICW1_INIT = 0x10;
constexpr uint8_t PIC_ICW1_ICW4 = 0x01;
constexpr uint8_t PIC_ICW4_8086 = 0x01;
constexpr uint8_t IRQ_BASE = 32;
constexpr uint16_t KERNEL_CODE_SELECTOR = 0x18;

constexpr uint64_t VECTOR_NMI = 2;
constexpr uint64_t VECTOR_DOUBLE_FAULT = 8;
constexpr uint64_t VECTOR_GENERAL_PROTECTION_FAULT = 13;
constexpr uint64_t VECTOR_PAGE_FAULT = 14;
constexpr uint64_t VECTOR_MACHINE_CHECK = 18;
constexpr uint64_t VECTOR_SYSCALL = 0x80;

constexpr uint64_t SYS_EXIT  = 0;
constexpr uint64_t SYS_WRITE = 1;
constexpr uint64_t SYS_SLEEP = 2;
constexpr uint64_t SYS_GETPID = 3;     // () -> pid
constexpr uint64_t SYS_GETPPID = 4;    // () -> parent pid
constexpr uint64_t SYS_UPTIME = 5;     // () -> timer ticks since boot
constexpr uint64_t SYS_READ = 6;       // (fd, buf, len<=256) -> bytes read or -1; fd 0 blocks for keyboard
constexpr uint64_t SYS_FILESIZE = 7;   // (path) -> size in bytes, or -1
constexpr uint64_t SYS_READFILE = 8;   // (path, buf, len) -> bytes copied (at most 4096), or -1
constexpr uint64_t SYS_SPAWN = 9;      // (path, argv[], envp[]) -> child pid, or -1.
                                       // argv[]/envp[] are NULL-terminated user
                                       // arrays of C strings (nullptr/0 = empty)
constexpr uint64_t SYS_WAITPID = 10;   // (child_pid, int* exit_code_ptr) -> reaped
                                       // pid, or -1. child_pid 0 = any child.
constexpr uint64_t SYS_OPEN = 11;      // (path, flags) -> fd, or -1. Read-only only (flags must be 0).
constexpr uint64_t SYS_CLOSE = 12;     // (fd) -> 0, or -1. Only descriptors from SYS_OPEN may be closed.
constexpr uint64_t SYS_SYNC_CREATE = 13; // (type, initial) -> handle 0..7, or -1. type 1 = mutex, 2 = semaphore.
constexpr uint64_t SYS_SYNC_LOCK = 14;   // (handle, timeout) -> 1 acquired, 0 busy/timed out, -1 error.
constexpr uint64_t SYS_SYNC_UNLOCK = 15; // (handle) -> 0, or -1.
constexpr uint64_t SYS_SYNC_TAKE = 16;   // (handle, timeout) -> 1 acquired, 0 timed out, -1 error.
constexpr uint64_t SYS_SYNC_RELEASE = 17; // (handle) -> 0, or -1.
constexpr uint64_t SYS_SYNC_CLOSE = 18;  // (handle) -> 0, or -1. Releases this process's reference.
constexpr uint64_t SYS_SYNC_WAIT = 19;   // (cond, mutex, timeout) -> 1 signalled, 0 timed out, -1 error.
constexpr uint64_t SYS_SYNC_SIGNAL = 20; // (handle) -> 0, or -1.
constexpr uint64_t SYS_SYNC_BROADCAST = 21; // (handle) -> 0, or -1.
constexpr uint64_t SYS_SYNC_READLOCK = 22;  // (handle, timeout) -> 1 acquired, 0 timed out, -1 error.
constexpr uint64_t SYS_SYNC_WRITELOCK = 23; // (handle, timeout) -> 1 acquired, 0 timed out, -1 error.
constexpr uint64_t SYS_SYNC_READUNLOCK = 24; // (handle) -> 0, or -1.
constexpr uint64_t SYS_SYNC_WRITEUNLOCK = 25; // (handle) -> 0, or -1.
constexpr uint64_t SYS_SETPRIO = 26; // (pid, 0..15) -> 0, or -1. pid 0 = self.
constexpr uint64_t SYS_GETPRIO = 27; // (pid) -> current priority, or -1. pid 0 = self.
constexpr uint64_t SYS_PUT_PIXEL = 28; // (x, y, color) -> 0, or -1.
constexpr uint64_t SYS_FILL_RECT = 29; // (x, y, w, h=r10, color=r8) -> 0, or -1.
constexpr uint64_t SYS_BLIT = 30;      // (user_pixels, src_w, src_h, dst_x=r10, dst_y=r8) -> 0, or -1.
constexpr uint64_t SYS_DRAW_TEXT = 31; // (x, y, user_str, color=r10) -> 0, or -1.
constexpr uint64_t SYS_MOUSE_GET = 32; // (user uint8_t* buttons_out,
                                       //  user int* x_out=r10, user int* y_out=r8)
                                       // -> 1 if the cursor moved since this caller
                                       // last consumed the event, else 0; -1 error.
constexpr uint64_t SYS_MOUSE_CURSOR = 33; // (visible) -> 0, or -1.
constexpr uint64_t SYS_MOUSE_POLL = 34;   // (user mouse::Event* out) -> 1 event,
                                          // 0 queue empty, or -1 error.
constexpr uint64_t SYS_WIN_CREATE = 35;   // (x, y, w, h=r10) -> window id, or -1.
constexpr uint64_t SYS_WIN_MOVE = 36;     // (id, x, y) -> 0, or -1.
constexpr uint64_t SYS_WIN_CLOSE = 37;    // (id) -> 0, or -1.
constexpr uint64_t SYS_WIN_ACTIVE = 38;   // (id) -> 0, or -1.
constexpr uint64_t SYS_WIN_GET_ACTIVE = 39;  // () -> active id, or 0.
constexpr uint64_t SYS_WIN_INFO = 40;     // (id, user window::Info* out) -> 0, or -1.
constexpr uint64_t SYS_WIDGET_CREATE = 41;  // (user widget::Spec*) -> id, or -1.
constexpr uint64_t SYS_WIDGET_SET_TEXT = 42; // (id, user string) -> 0, or -1.
constexpr uint64_t SYS_WIDGET_CLOSE = 43;   // (id) -> 0, or -1.
constexpr uint64_t SYS_GUI_POLL = 44;       // (user widget::Event* out) -> 1 event, 0 none, or -1.
constexpr uint64_t SYS_WIN_SET_FLAGS = 45;  // (id, flags) -> 0, or -1. FLAG_FIXED = no drag/close.

constexpr uint64_t SYS_WRITE_MAX_LENGTH = 1024ull * 1024ull;

struct [[gnu::packed]] IdtEntry {
    uint16_t offset_low;
    uint16_t selector;
    uint8_t ist;
    uint8_t type_attributes;
    uint16_t offset_middle;
    uint32_t offset_high;
    uint32_t reserved;
};

struct [[gnu::packed]] IdtPointer {
    uint16_t limit;
    uint64_t base;
};

IdtEntry idt[256] = {};
volatile uint64_t timer_ticks = 0;

void set_gate(uint8_t vector, void* handler, uint8_t dpl = 0) {
    const uint64_t address = reinterpret_cast<uint64_t>(handler);
    IdtEntry& entry = idt[vector];
    entry.offset_low = static_cast<uint16_t>(address);
    entry.selector = KERNEL_CODE_SELECTOR;
    entry.ist = 0;
    entry.type_attributes = static_cast<uint8_t>(0x8E | (dpl << 5));
    entry.offset_middle = static_cast<uint16_t>(address >> 16);
    entry.offset_high = static_cast<uint32_t>(address >> 32);
    entry.reserved = 0;
}

void remap_pic() {
    io::outb(PIC1_COMMAND, PIC_ICW1_INIT | PIC_ICW1_ICW4);
    io::outb(PIC2_COMMAND, PIC_ICW1_INIT | PIC_ICW1_ICW4);
    io::outb(PIC1_DATA, IRQ_BASE);
    io::outb(PIC2_DATA, IRQ_BASE + 8);
    io::outb(PIC1_DATA, 0x04);
    io::outb(PIC2_DATA, 0x02);
    io::outb(PIC1_DATA, PIC_ICW4_8086);
    io::outb(PIC2_DATA, PIC_ICW4_8086);

    io::outb(PIC1_DATA, 0xF8);       // unmask IRQ0, IRQ1 and IRQ2 (cascade to slave PIC)
    io::outb(PIC2_DATA, 0xEF);       // unmask IRQ12 (PS/2 mouse) only
}

void send_eoi(uint8_t irq) {
    if (irq >= 8) {
        io::outb(PIC2_COMMAND, PIC_EOI);
    }
    io::outb(PIC1_COMMAND, PIC_EOI);
}

void print_hex(uint64_t value) {
    constexpr char digits[] = "0123456789ABCDEF";
    for (int shift = 60; shift >= 0; shift -= 4) {
        vga::put_char(digits[(value >> shift) & 0xF]);
    }
}

[[noreturn]] void halt_after_exception(uint64_t vector, uint64_t error_code) {
    vga::set_color(vga::Color::LightRed, vga::Color::Black);
    vga::print("\nCPU exception 0x");
    print_hex(vector);
    vga::print(" error 0x");
    print_hex(error_code);
    vga::print(". System halted.\n");
    for (;;) {
        asm volatile("cli; hlt");
    }
}

[[noreturn]] void report_ring3_fault_and_halt(const interrupts::InterruptFrame* frame) {
    vga::set_color(vga::Color::LightGreen, vga::Color::Black);
    vga::print("\n\nRing 3 privilege violation caught by the CPU as a real #GP fault.\n");
    vga::print("Faulting instruction attempted a privileged operation from CS=0x");
    print_hex(frame->cs);
    vga::print(" (RPL=");
    vga::put_char(static_cast<char>('0' + (frame->cs & 0x3)));
    vga::print(") - user mode code cannot execute privileged instructions.\n");
    vga::print("This proves ring 0 / ring 3 separation is genuinely enforced by the CPU.\n\n");
    vga::set_color(vga::Color::Yellow, vga::Color::Black);
    vga::print("Terminating the faulting task and returning control to the scheduler...\n");
    vga::set_color(vga::Color::White, vga::Color::Black);

    task::exit_current(-1);

    for (;;) {
        asm volatile("cli; hlt");
    }
}

[[noreturn]] void report_ring3_page_fault_and_halt(const interrupts::InterruptFrame* frame) {
    uint64_t faulting_addr;
    asm volatile("mov %%cr2, %0" : "=r"(faulting_addr));

    uintptr_t guard_page = faulting_addr & ~static_cast<uint64_t>(0xFFF);
    bool is_stack_guard = (guard_page == process::STACK_GUARD_VIRT) ||
                          (guard_page == ring3::STACK_GUARD_VIRT) ||
                          (guard_page == ring3::STACK_OVERFLOW_GUARD_VIRT);

    vga::set_color(vga::Color::LightRed, vga::Color::Black);
    if (is_stack_guard) {
        vga::print("\n\nStack overflow detected: ring 3 code ran off the bottom of its stack\n");
        vga::print("and hit the unmapped guard page at 0x");
        print_hex(guard_page);
        vga::print(".\n");
    } else {
        vga::print("\n\nRing 3 page fault at address 0x");
        print_hex(faulting_addr);
        vga::print(" (error code 0x");
        print_hex(frame->error_code);
        vga::print(").\n");
    }
    vga::set_color(vga::Color::Yellow, vga::Color::Black);
    vga::print("Terminating the faulting task and returning control to the scheduler...\n");
    vga::set_color(vga::Color::White, vga::Color::Black);

    task::exit_current(-1);

    for (;;) {
        asm volatile("cli; hlt");
    }
}

// Any other exception the ring 3 program caused: report it and end only that task.
[[noreturn]] void report_ring3_exception_and_halt(const interrupts::InterruptFrame* frame) {
    vga::set_color(vga::Color::LightRed, vga::Color::Black);
    vga::print("\n\nRing 3 CPU exception 0x");
    print_hex(frame->vector);
    vga::print(" at RIP 0x");
    print_hex(frame->rip);
    vga::print(".\n");

    vga::set_color(vga::Color::Yellow, vga::Color::Black);
    vga::print("Terminating the faulting task and returning control to the scheduler...\n");
    vga::set_color(vga::Color::White, vga::Color::Black);

    task::exit_current(-1);

    for (;;) {
        asm volatile("cli; hlt");
    }
}

// NMI, double fault and machine check report a broken machine or kernel, not a
// bad instruction in the program, so they still halt even if they hit ring 3.
bool is_recoverable_user_exception(const interrupts::InterruptFrame* frame) {
    return (frame->cs & 0x3) == 3 &&
           frame->vector != VECTOR_NMI &&
           frame->vector != VECTOR_DOUBLE_FAULT &&
           frame->vector != VECTOR_MACHINE_CHECK;
}

constexpr uint64_t SYS_ERROR = static_cast<uint64_t>(-1);
constexpr size_t SYS_READFILE_MAX = 4096;

// Copies a NUL-terminated file name out of user memory, one byte at a time so
// every byte is validated. Fails if it is unmapped, empty or too long.
bool copy_user_path(uintptr_t user_ptr, char* out, size_t capacity) {
    for (size_t i = 0; i < capacity; ++i) {
        char c;
        if (!usercopy::copy_from_user(&c, reinterpret_cast<const void*>(user_ptr + i), 1)) return false;
        out[i] = c;
        if (c == '\0') return i > 0;
    }
    return false;
}

// A user argv/envp array: pointers are validated one by one and the strings
// are copied byte by byte into heap buffers, like copy_user_path. On success
// stores the string count in *out_count.
bool copy_user_string_array(uintptr_t user_array, char** out, int max_entries,
                            size_t max_string, int* out_count) {
    for (int i = 0; i < max_entries; ++i) {
        uint64_t str_ptr = 0;
        if (!usercopy::copy_from_user(&str_ptr,
                reinterpret_cast<const void*>(user_array + static_cast<uintptr_t>(i) * 8), 8)) {
            return false;
        }
        if (str_ptr == 0) {
            *out_count = i;
            return i > 0;   // empty array must still be terminated
        }
        out[i] = nullptr;
        // One byte past capacity so copy_user_path fails instead of
        // silently truncating a too-long string.
        char* copy = static_cast<char*>(heap::kmalloc(max_string + 1));
        if (copy == nullptr) return false;
        if (copy_user_path(static_cast<uintptr_t>(str_ptr), copy, max_string + 1)) {
            out[i] = copy;   // kept until the caller frees it after the spawn
        } else {
            heap::kfree(copy);
            return false;
        }
    }
    return false;   // no terminator inside max_entries
}

void handle_syscall(interrupts::InterruptFrame* frame) {
    switch (frame->rax) {
        case SYS_GETPID: {
            const task::Task* self = task::current();
            frame->rax = self != nullptr ? static_cast<uint64_t>(self->pid) : SYS_ERROR;
            break;
        }
        case SYS_GETPPID: {
            const task::Task* self = task::current();
            frame->rax = self != nullptr ? static_cast<uint64_t>(self->parent_pid) : SYS_ERROR;
            break;
        }
        case SYS_UPTIME: {
            frame->rax = interrupts::ticks();
            break;
        }
        case SYS_READ: {
            const uint64_t descriptor = frame->rdi;
            uintptr_t user_buf = static_cast<uintptr_t>(frame->rsi);
            uint64_t length = frame->rdx;
            if (length > 256) { frame->rax = SYS_ERROR; break; }
            uint8_t chunk[256];
            const int64_t got = fd::read(task::current(), descriptor, chunk, static_cast<size_t>(length));
            if (got < 0) { frame->rax = SYS_ERROR; break; }
            if (got > 0 && !usercopy::copy_to_user(reinterpret_cast<void*>(user_buf), chunk, static_cast<size_t>(got))) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = static_cast<uint64_t>(got);
            break;
        }
        case SYS_OPEN: {
            if (frame->rsi != 0) { frame->rax = SYS_ERROR; break; }
            char name[fs::MAX_FILENAME + 1];
            if (!copy_user_path(static_cast<uintptr_t>(frame->rdi), name, sizeof(name))) { frame->rax = SYS_ERROR; break; }
            const int64_t descriptor = fd::open(task::current(), name);
            frame->rax = descriptor < 0 ? SYS_ERROR : static_cast<uint64_t>(descriptor);
            break;
        }
        case SYS_CLOSE: {
            if (fd::close(task::current(), frame->rdi) < 0) { frame->rax = SYS_ERROR; break; }
            frame->rax = 0;
            break;
        }
        case SYS_SYNC_CREATE: {
            const int64_t handle = syncobj::create(task::current(), frame->rdi, frame->rsi);
            frame->rax = handle < 0 ? SYS_ERROR : static_cast<uint64_t>(handle);
            break;
        }
        case SYS_SYNC_LOCK: {
            frame->rax = static_cast<uint64_t>(
                syncobj::lock(task::current(), frame->rdi, frame->rsi));
            break;
        }
        case SYS_SYNC_UNLOCK: {
            frame->rax = static_cast<uint64_t>(syncobj::unlock(task::current(), frame->rdi));
            break;
        }
        case SYS_SYNC_TAKE: {
            frame->rax = static_cast<uint64_t>(
                syncobj::take(task::current(), frame->rdi, frame->rsi));
            break;
        }
        case SYS_SYNC_RELEASE: {
            frame->rax = static_cast<uint64_t>(syncobj::release(task::current(), frame->rdi));
            break;
        }
        case SYS_SYNC_CLOSE: {
            frame->rax = static_cast<uint64_t>(syncobj::close(task::current(), frame->rdi));
            break;
        }
        case SYS_SYNC_WAIT: {
            frame->rax = static_cast<uint64_t>(syncobj::wait(
                task::current(), frame->rdi, frame->rsi, frame->rdx));
            break;
        }
        case SYS_SYNC_SIGNAL: {
            frame->rax = static_cast<uint64_t>(syncobj::signal(task::current(), frame->rdi));
            break;
        }
        case SYS_SYNC_BROADCAST: {
            frame->rax = static_cast<uint64_t>(syncobj::broadcast(task::current(), frame->rdi));
            break;
        }
        case SYS_SYNC_READLOCK: {
            frame->rax = static_cast<uint64_t>(syncobj::read_lock(
                task::current(), frame->rdi, frame->rsi));
            break;
        }
        case SYS_SYNC_WRITELOCK: {
            frame->rax = static_cast<uint64_t>(syncobj::write_lock(
                task::current(), frame->rdi, frame->rsi));
            break;
        }
        case SYS_SYNC_READUNLOCK: {
            frame->rax = static_cast<uint64_t>(syncobj::read_unlock(task::current(), frame->rdi));
            break;
        }
        case SYS_SYNC_WRITEUNLOCK: {
            frame->rax = static_cast<uint64_t>(syncobj::write_unlock(task::current(), frame->rdi));
            break;
        }
        case SYS_FILESIZE: {
            char name[fs::MAX_FILENAME + 1];
            if (!copy_user_path(static_cast<uintptr_t>(frame->rdi), name, sizeof(name))) { frame->rax = SYS_ERROR; break; }
            const int64_t size = fs::file_size(name);
            frame->rax = size < 0 ? SYS_ERROR : static_cast<uint64_t>(size);
            break;
        }
        case SYS_READFILE: {
            char name[fs::MAX_FILENAME + 1];
            uintptr_t user_buf = static_cast<uintptr_t>(frame->rsi);
            uint64_t length = frame->rdx;
            if (!copy_user_path(static_cast<uintptr_t>(frame->rdi), name, sizeof(name))) { frame->rax = SYS_ERROR; break; }
            if (length > SYS_READFILE_MAX) length = SYS_READFILE_MAX;
            if (!usercopy::validate_user_range(user_buf, static_cast<size_t>(length), true)) { frame->rax = SYS_ERROR; break; }
            static uint8_t file_chunk[SYS_READFILE_MAX];
            size_t got = 0;
            if (!fs::read(name, file_chunk, static_cast<size_t>(length), &got)) { frame->rax = SYS_ERROR; break; }
            if (got > 0 && !usercopy::copy_to_user(reinterpret_cast<void*>(user_buf), file_chunk, got)) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = got;
            break;
        }
        case SYS_SPAWN: {
            char name[fs::MAX_FILENAME + 1];
            const uintptr_t argv_ptr = static_cast<uintptr_t>(frame->rsi);
            const uintptr_t envp_ptr = static_cast<uintptr_t>(frame->rdx);

            // nullptr means "no arguments / no environment". Anything else
            // must point at a NULL-terminated array of user C strings.
            char* argv_ptrs[process::MAX_ARGS] = {};
            char* envp_ptrs[process::MAX_ENVS] = {};
            int argc = 0, envc = 0;
            if (argv_ptr != 0 &&
                    !copy_user_string_array(argv_ptr, argv_ptrs, process::MAX_ARGS,
                                            fs::MAX_FILENAME, &argc)) {
                frame->rax = SYS_ERROR;
                break;
            }
            if (envp_ptr != 0 &&
                    !copy_user_string_array(envp_ptr, envp_ptrs, process::MAX_ENVS,
                                            fs::MAX_FILENAME, &envc)) {
                for (int i = 0; i < argc; ++i) heap::kfree(argv_ptrs[i]);
                frame->rax = SYS_ERROR;
                break;
            }
            if (!copy_user_path(static_cast<uintptr_t>(frame->rdi), name, sizeof(name))) {
                for (int i = 0; i < argc; ++i) heap::kfree(argv_ptrs[i]);
                for (int i = 0; i < envc; ++i) heap::kfree(envp_ptrs[i]);
                frame->rax = SYS_ERROR;
                break;
            }
            const char* argv_strings[process::MAX_ARGS] = {};
            for (int i = 0; i < argc; ++i) argv_strings[i] = argv_ptrs[i];
            const char* envp_strings[process::MAX_ENVS] = {};
            for (int i = 0; i < envc; ++i) envp_strings[i] = envp_ptrs[i];

            task::Pid child_pid = task::NO_PID;
            bool spawned = process::spawn(name, argc, argv_strings, envc, envp_strings, &child_pid);
            for (int i = 0; i < argc; ++i) heap::kfree(argv_ptrs[i]);
            for (int i = 0; i < envc; ++i) heap::kfree(envp_ptrs[i]);
            if (!spawned || child_pid == task::NO_PID) { frame->rax = SYS_ERROR; break; }
            frame->rax = static_cast<uint64_t>(child_pid);
            break;
        }
        case SYS_WAITPID: {
            const uintptr_t status_ptr = static_cast<uintptr_t>(frame->rsi);
            if (status_ptr != 0 &&
                    !usercopy::validate_user_range(status_ptr, sizeof(int), true)) {
                frame->rax = SYS_ERROR;
                break;
            }
            task::Pid reaped = task::NO_PID;
            int exit_code = 0;
            bool reaped_ok = (frame->rdi == 0)
                    ? task::wait_for_child(&reaped, &exit_code)
                    : task::wait_for_child_pid(static_cast<task::Pid>(frame->rdi), &reaped, &exit_code);
            if (!reaped_ok) {
                frame->rax = SYS_ERROR;
                break;
            }
            if (status_ptr != 0 &&
                    !usercopy::copy_to_user(reinterpret_cast<void*>(status_ptr),
                                            &exit_code, sizeof(int))) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = static_cast<uint64_t>(reaped);
            break;
        }
        case SYS_EXIT: {
            int exit_code = static_cast<int>(frame->rdi);
            task::exit_current(exit_code);
            break;
        }
        case SYS_WRITE: {
            uintptr_t user_ptr = static_cast<uintptr_t>(frame->rdi);
            uint64_t length = frame->rsi;

            if (length > SYS_WRITE_MAX_LENGTH) {
                frame->rax = static_cast<uint64_t>(-1);
                break;
            }

            constexpr size_t CHUNK_SIZE = 256;
            uint8_t chunk[CHUNK_SIZE];

            uint64_t written = 0;
            while (written < length) {
                uint64_t remaining = length - written;
                size_t this_chunk = remaining < CHUNK_SIZE ? static_cast<size_t>(remaining) : CHUNK_SIZE;

                if (!usercopy::copy_from_user(chunk, reinterpret_cast<const void*>(user_ptr + written), this_chunk)) {

                    frame->rax = (written > 0) ? written : static_cast<uint64_t>(-1);
                    return;
                }

                for (size_t i = 0; i < this_chunk; ++i) {
                    vga::put_char(static_cast<char>(chunk[i]));
                }
                written += this_chunk;
            }

            frame->rax = written;
            break;
        }
        case SYS_SLEEP: {
            task::sleep_current(frame->rdi);
            frame->rax = 0;
            break;
        }
        case SYS_SETPRIO: {
            task::Pid target = (frame->rdi != 0) ? static_cast<task::Pid>(frame->rdi)
                                                 : static_cast<task::Pid>(task::current()->pid);
            frame->rax = task::set_priority(target, static_cast<uint8_t>(frame->rsi))
                             ? 0
                             : SYS_ERROR;
            break;
        }
        case SYS_GETPRIO: {
            task::Pid target = (frame->rdi != 0) ? static_cast<task::Pid>(frame->rdi)
                                                 : static_cast<task::Pid>(task::current()->pid);
            uint8_t priority = 0;
            frame->rax = task::get_priority(target, &priority)
                             ? static_cast<uint64_t>(priority)
                             : SYS_ERROR;
            break;
        }
        case SYS_PUT_PIXEL: {
            // Rows below safe_first_row are reserved for legacy VGA text/font
            // memory while the text console is active.
            if (!fb::ready() || frame->rdi >= fb::width() ||
                frame->rsi < fb::safe_first_row() || frame->rsi >= fb::height()) {
                frame->rax = SYS_ERROR;
                break;
            }
            fb::put_pixel(static_cast<uint32_t>(frame->rdi),
                          static_cast<uint32_t>(frame->rsi),
                          static_cast<uint32_t>(frame->rdx) & 0x00FFFFFFu);
            fb::present_rect(static_cast<uint32_t>(frame->rdi),
                             static_cast<uint32_t>(frame->rsi), 1, 1);
            frame->rax = 0;
            break;
        }
        case SYS_FILL_RECT: {
            const uint64_t width = fb::width();
            const uint64_t height = fb::height();
            if (!fb::ready() || frame->rdi >= width ||
                frame->rsi < fb::safe_first_row() || frame->rsi >= height ||
                frame->rdx == 0 || frame->r10 == 0) {
                frame->rax = SYS_ERROR;
                break;
            }
            uint64_t w = frame->rdx;
            uint64_t h = frame->r10;
            if (w > width - frame->rdi) w = width - frame->rdi;
            if (h > height - frame->rsi) h = height - frame->rsi;
            fb::fill_rect(static_cast<uint32_t>(frame->rdi),
                          static_cast<uint32_t>(frame->rsi),
                          static_cast<uint32_t>(w),
                          static_cast<uint32_t>(h),
                          static_cast<uint32_t>(frame->r8) & 0x00FFFFFFu);
            fb::present_rect(static_cast<uint32_t>(frame->rdi),
                             static_cast<uint32_t>(frame->rsi),
                             static_cast<uint32_t>(w),
                             static_cast<uint32_t>(h));
            frame->rax = 0;
            break;
        }
        case SYS_BLIT: {
            const uint64_t width = fb::width();
            const uint64_t height = fb::height();
            const uint64_t src_w = frame->rsi;
            const uint64_t src_h = frame->rdx;
            const uint64_t dst_x = frame->r10;
            const uint64_t dst_y = frame->r8;
            if (!fb::ready() || src_w == 0 || src_h == 0 ||
                src_w > width || src_h > height ||
                dst_x >= width || dst_y < fb::safe_first_row() || dst_y >= height) {
                frame->rax = SYS_ERROR;
                break;
            }
            const uintptr_t user_ptr = static_cast<uintptr_t>(frame->rdi);
            if (!usercopy::validate_user_range(
                    user_ptr, static_cast<size_t>(src_w * src_h * 4), false)) {
                frame->rax = SYS_ERROR;
                break;
            }
            uint64_t draw_w = src_w;
            uint64_t draw_h = src_h;
            if (draw_w > width - dst_x) draw_w = width - dst_x;
            if (draw_h > height - dst_y) draw_h = height - dst_y;
            bool ok = true;
            for (uint64_t row = 0; row < draw_h && ok; ++row) {
                for (uint64_t col = 0; col < draw_w; ++col) {
                    uint32_t pixel = 0;
                    const uintptr_t at = user_ptr +
                        static_cast<uintptr_t>((row * src_w + col) * 4);
                    if (!usercopy::copy_from_user(&pixel,
                            reinterpret_cast<const void*>(at), 4)) {
                        ok = false;
                        break;
                    }
                    fb::put_pixel(static_cast<uint32_t>(dst_x + col),
                                  static_cast<uint32_t>(dst_y + row),
                                  pixel & 0x00FFFFFFu);
                }
            }
            if (ok) {
                fb::present_rect(static_cast<uint32_t>(dst_x),
                                 static_cast<uint32_t>(dst_y),
                                 static_cast<uint32_t>(draw_w),
                                 static_cast<uint32_t>(draw_h));
            }
            frame->rax = ok ? 0 : SYS_ERROR;
            break;
        }
        case SYS_DRAW_TEXT: {
            if (!fb::ready() || frame->rdi >= fb::width() ||
                frame->rsi < fb::safe_first_row() || frame->rsi >= fb::height()) {
                frame->rax = SYS_ERROR;
                break;
            }
            const uintptr_t user_str = static_cast<uintptr_t>(frame->rdx);
            char text[257];
            bool terminated = false;
            uint32_t cols = 0, max_cols = 0, lines = 1;
            for (size_t i = 0; i < sizeof(text); ++i) {
                char c;
                if (!usercopy::copy_from_user(&c,
                        reinterpret_cast<const void*>(user_str + i), 1)) {
                    break;
                }
                text[i] = c;
                if (c == '\0') {
                    terminated = true;
                    break;
                }
                if (c == '\n') {
                    if (cols > max_cols) max_cols = cols;
                    cols = 0;
                    ++lines;
                } else {
                    ++cols;
                }
            }
            if (!terminated) {
                frame->rax = SYS_ERROR;
                break;
            }
            fb::draw_text(static_cast<uint32_t>(frame->rdi),
                          static_cast<uint32_t>(frame->rsi),
                          text,
                          static_cast<uint32_t>(frame->r10) & 0x00FFFFFFu);
            if (cols > max_cols) max_cols = cols;
            if (max_cols > 0) {
                fb::present_rect(static_cast<uint32_t>(frame->rdi),
                                 static_cast<uint32_t>(frame->rsi),
                                 max_cols * 8, lines * 8);
            }
            frame->rax = 0;
            break;
        }
        case SYS_MOUSE_GET: {
            const uintptr_t buttons_ptr = static_cast<uintptr_t>(frame->rdi);
            const uintptr_t x_ptr = static_cast<uintptr_t>(frame->r10);
            const uintptr_t y_ptr = static_cast<uintptr_t>(frame->r8);
            if (!mouse::ready() ||
                !usercopy::validate_user_range(buttons_ptr, 1, true) ||
                !usercopy::validate_user_range(x_ptr, 4, true) ||
                !usercopy::validate_user_range(y_ptr, 4, true)) {
                frame->rax = SYS_ERROR;
                break;
            }
            uint8_t buttons = mouse::buttons();
            int32_t x = static_cast<int32_t>(mouse::x());
            int32_t y = static_cast<int32_t>(mouse::y());
            if (!usercopy::copy_to_user(reinterpret_cast<void*>(buttons_ptr),
                    &buttons, 1) ||
                !usercopy::copy_to_user(reinterpret_cast<void*>(x_ptr),
                    &x, 4) ||
                !usercopy::copy_to_user(reinterpret_cast<void*>(y_ptr),
                    &y, 4)) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = mouse::moved() ? 1 : 0;
            mouse::mark_consumed();
            break;
        }
        case SYS_MOUSE_CURSOR: {
            mouse::set_cursor(frame->rdi != 0);
            frame->rax = 0;
            break;
        }
        case SYS_MOUSE_POLL: {
            const uintptr_t event_ptr = static_cast<uintptr_t>(frame->rdi);
            if (!mouse::ready() ||
                !usercopy::validate_user_range(event_ptr, sizeof(mouse::Event), true)) {
                frame->rax = SYS_ERROR;
                break;
            }
            mouse::Event event = {};
            if (!mouse::poll_event(&event)) {
                frame->rax = 0;
                break;
            }
            if (!usercopy::copy_to_user(reinterpret_cast<void*>(event_ptr),
                    &event, sizeof(event))) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = 1;
            break;
        }
        case SYS_WIN_CREATE: {
            const int32_t id = window::create(static_cast<int32_t>(frame->rdi),
                static_cast<int32_t>(frame->rsi),
                static_cast<uint32_t>(frame->rdx),
                static_cast<uint32_t>(frame->r10));
            frame->rax = id > 0 ? static_cast<uint64_t>(id) : SYS_ERROR;
            break;
        }
        case SYS_WIN_MOVE: {
            frame->rax = window::move(static_cast<int32_t>(frame->rdi),
                static_cast<int32_t>(frame->rsi),
                static_cast<int32_t>(frame->rdx)) ? 0 : SYS_ERROR;
            break;
        }
        case SYS_WIN_CLOSE: {
            frame->rax = window::close(static_cast<int32_t>(frame->rdi)) ? 0 : SYS_ERROR;
            break;
        }
        case SYS_WIN_ACTIVE: {
            frame->rax = window::set_active(static_cast<int32_t>(frame->rdi)) ? 0 : SYS_ERROR;
            break;
        }
        case SYS_WIN_GET_ACTIVE: {
            frame->rax = static_cast<uint64_t>(window::active());
            break;
        }
        case SYS_WIN_INFO: {
            const uintptr_t info_ptr = static_cast<uintptr_t>(frame->rsi);
            if (!usercopy::validate_user_range(info_ptr, sizeof(window::Info), true)) {
                frame->rax = SYS_ERROR;
                break;
            }
            window::Info info = {};
            if (!window::info(static_cast<int32_t>(frame->rdi), &info) ||
                !usercopy::copy_to_user(reinterpret_cast<void*>(info_ptr),
                    &info, sizeof(info))) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = 0;
            break;
        }
        case SYS_WIDGET_CREATE: {
            const uintptr_t spec_ptr = static_cast<uintptr_t>(frame->rdi);
            if (!usercopy::validate_user_range(spec_ptr, sizeof(widget::Spec), false)) {
                frame->rax = SYS_ERROR;
                break;
            }
            widget::Spec spec = {};
            if (!usercopy::copy_from_user(&spec,
                    reinterpret_cast<const void*>(spec_ptr), sizeof(spec))) {
                frame->rax = SYS_ERROR;
                break;
            }
            spec.text[widget::TEXT_MAX - 1] = '\0';
            const int32_t id = widget::create(spec.window_id, spec.x, spec.y,
                spec.type, spec.w, spec.h, spec.text);
            frame->rax = id > 0 ? static_cast<uint64_t>(id) : SYS_ERROR;
            break;
        }
        case SYS_WIDGET_SET_TEXT: {
            const uintptr_t str_ptr = static_cast<uintptr_t>(frame->rsi);
            char text[widget::TEXT_MAX];
            bool terminated = false;
            for (size_t i = 0; i < sizeof(text); ++i) {
                char c;
                if (!usercopy::copy_from_user(&c,
                        reinterpret_cast<const void*>(str_ptr + i), 1)) break;
                text[i] = c;
                if (c == '\0') {
                    terminated = true;
                    break;
                }
            }
            if (!terminated) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = widget::set_text(static_cast<int32_t>(frame->rdi), text)
                             ? 0
                             : SYS_ERROR;
            break;
        }
        case SYS_WIDGET_CLOSE: {
            frame->rax = widget::close(static_cast<int32_t>(frame->rdi))
                             ? 0
                             : SYS_ERROR;
            break;
        }
        case SYS_GUI_POLL: {
            const uintptr_t out_ptr = static_cast<uintptr_t>(frame->rdi);
            if (!usercopy::validate_user_range(out_ptr, sizeof(widget::Event), true)) {
                frame->rax = SYS_ERROR;
                break;
            }
            widget::Event event = {};
            if (!widget::poll(&event)) {
                frame->rax = 0;
                break;
            }
            if (!usercopy::copy_to_user(reinterpret_cast<void*>(out_ptr),
                    &event, sizeof(event))) {
                frame->rax = SYS_ERROR;
                break;
            }
            frame->rax = 1;
            break;
        }
        case SYS_WIN_SET_FLAGS: {
            frame->rax = window::set_flags(static_cast<int32_t>(frame->rdi),
                static_cast<uint32_t>(frame->rsi)) ? 0 : SYS_ERROR;
            break;
        }
        default:
            frame->rax = static_cast<uint64_t>(-1);
            break;
    }
}

}

namespace interrupts {

void init() {
    for (uint16_t vector = 0; vector < 256; ++vector) {
        set_gate(static_cast<uint8_t>(vector), isr_stub_table[vector]);
    }

    set_gate(static_cast<uint8_t>(VECTOR_SYSCALL), isr_stub_table[VECTOR_SYSCALL], 3);

    const IdtPointer pointer = {
        static_cast<uint16_t>(sizeof(idt) - 1),
        reinterpret_cast<uint64_t>(&idt[0]),
    };
    asm volatile("lidt %0" : : "m"(pointer));

    remap_pic();
}

uint64_t ticks() {
    return timer_ticks;
}

bool syscall_self_test() {
    InterruptFrame f = {};
    bool ok = true;

    f.rax = SYS_GETPID;
    handle_syscall(&f);
    ok = ok && task::current() != nullptr && f.rax == static_cast<uint64_t>(task::current()->pid);

    f = {};
    f.rax = SYS_GETPPID;
    handle_syscall(&f);
    ok = ok && f.rax == static_cast<uint64_t>(task::current()->parent_pid);

    f = {};
    f.rax = SYS_UPTIME;
    handle_syscall(&f);
    ok = ok && f.rax <= ticks();

    // Unknown syscall numbers and kernel-space pointers are rejected.
    f = {};
    f.rax = 999;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    static const char kernel_path[] = "hello.elf";
    f = {};
    f.rax = SYS_FILESIZE;
    f.rdi = reinterpret_cast<uint64_t>(kernel_path);   // not a user address
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_READ;      // fd 1 is not readable
    f.rdi = 1;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_READ;      // unknown descriptor is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_OPEN;      // kernel-space path pointer is rejected
    f.rdi = reinterpret_cast<uint64_t>(kernel_path);
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_CLOSE;     // standard descriptors cannot be closed
    f.rdi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_CLOSE;     // unused descriptor is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_CREATE;  // unknown sync object type is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_LOCK;    // unknown sync handle is rejected
    f.rdi = 99;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_CLOSE;   // closing an unknown sync handle is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_WAIT;    // unknown condvar handle is rejected
    f.rdi = 99;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_SIGNAL;  // unknown condvar handle is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_BROADCAST;  // unknown condvar handle is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_CREATE;  // condvar creation round-trip
    f.rdi = 3;
    handle_syscall(&f);
    const uint64_t cond_h = f.rax;
    ok = ok && cond_h != SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_SIGNAL;  // empty condvar signal succeeds
    f.rdi = cond_h;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SYNC_BROADCAST;  // empty condvar broadcast succeeds
    f.rdi = cond_h;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SYNC_WAIT;    // mutex argument must be a mutex handle
    f.rdi = cond_h;
    f.rsi = cond_h;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_CLOSE;
    f.rdi = cond_h;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SYNC_READLOCK;  // unknown rwlock handle is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_WRITELOCK;  // unknown rwlock handle is rejected
    f.rdi = 99;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_CREATE;   // rwlock creation round-trip
    f.rdi = 4;
    handle_syscall(&f);
    const uint64_t rw_h = f.rax;
    ok = ok && rw_h != SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_WRITELOCK;
    f.rdi = rw_h;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == 1;

    f = {};
    f.rax = SYS_SYNC_READLOCK;  // writer may not take a read lock
    f.rdi = rw_h;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_READUNLOCK;  // caller holds no read lock
    f.rdi = rw_h;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_WRITEUNLOCK;
    f.rdi = rw_h;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SYNC_READLOCK;
    f.rdi = rw_h;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == 1;

    f = {};
    f.rax = SYS_SYNC_WRITELOCK;  // reader may not upgrade to writer
    f.rdi = rw_h;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SYNC_READUNLOCK;
    f.rdi = rw_h;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SYNC_CLOSE;
    f.rdi = rw_h;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SPAWN;     // kernel-space path pointer is rejected
    f.rdi = reinterpret_cast<uint64_t>(kernel_path);
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SPAWN;     // kernel-space argv/envp pointers are rejected
    f.rdi = reinterpret_cast<uint64_t>(kernel_path);
    f.rsi = reinterpret_cast<uint64_t>(kernel_path);
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_WAITPID;   // kernel-space status pointer is rejected
    f.rdi = 0;
    f.rsi = reinterpret_cast<uint64_t>(kernel_path);
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_WAITPID;   // waiting for a pid that is not our child fails
    f.rdi = task::current() != nullptr ? static_cast<uint64_t>(task::current()->pid) : 0;
    handle_syscall(&f);
    ok = ok && (task::current() == nullptr || f.rax == SYS_ERROR);

    // Priority round-trip on the current task (default priority is 0).
    f = {};
    f.rax = SYS_GETPRIO;
    f.rdi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SETPRIO;   // pid 0 = self, priority 0
    f.rdi = 0;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_SETPRIO;   // pid 0 = self is accepted, 0..15 in width
    f.rdi = 0;
    f.rsi = 15;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_GETPRIO;
    f.rdi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == 15;

    f = {};
    f.rax = SYS_SETPRIO;   // restore the default priority for later tests
    f.rdi = 0;
    f.rsi = 0;
    handle_syscall(&f);
    ok = ok && f.rax == 0;

    f = {};
    f.rax = SYS_GETPRIO;
    f.rdi = 9;             // stale generation for slot 8
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_SETPRIO;   // stale pid: any priority width is rejected
    f.rdi = 9;
    f.rsi = 3;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_PUT_PIXEL; // out-of-bounds pixel is rejected
    f.rdi = 5000;
    f.rsi = 100;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_FILL_RECT; // zero-sized rectangle is rejected
    f.rdi = 10;
    f.rsi = 100;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_BLIT;      // kernel-space pixel buffer is rejected
    f.rdi = reinterpret_cast<uint64_t>(kernel_path);
    f.rsi = 1;
    f.rdx = 1;
    f.r10 = 10;
    f.r8 = 100;
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    f = {};
    f.rax = SYS_DRAW_TEXT; // kernel-space string is rejected
    f.rdi = 8;
    f.rsi = 100;
    f.rdx = reinterpret_cast<uint64_t>(kernel_path);
    handle_syscall(&f);
    ok = ok && f.rax == SYS_ERROR;

    return ok;
}

extern "C" void interrupt_dispatch(InterruptFrame* frame) {
    if (frame->vector == VECTOR_SYSCALL) {
        handle_syscall(frame);
        return;
    }

    if (frame->vector < IRQ_BASE) {
        if (frame->vector == VECTOR_GENERAL_PROTECTION_FAULT && (frame->cs & 0x3) == 3) {
            report_ring3_fault_and_halt(frame);
        }
        if (frame->vector == VECTOR_PAGE_FAULT && (frame->cs & 0x3) == 3) {
            report_ring3_page_fault_and_halt(frame);
        }
        if (is_recoverable_user_exception(frame)) {
            report_ring3_exception_and_halt(frame);
        }
        halt_after_exception(frame->vector, frame->error_code);
    }

    if (frame->vector >= IRQ_BASE && frame->vector < IRQ_BASE + 16) {
        const uint8_t irq = static_cast<uint8_t>(frame->vector - IRQ_BASE);
        if (irq == 0) {
            ++timer_ticks;
            send_eoi(irq);
            scheduler::tick();
            mouse::tick();
            return;
        } else if (irq == 1) {
            keyboard::handle_irq();
        } else if (irq == 12) {
            mouse::handle_irq();
        }
        send_eoi(irq);
    }
}

}
