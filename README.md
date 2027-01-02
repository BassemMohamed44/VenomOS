<div align="center">
  <img width="260" height="260" src="assets/VenomOS-3.png" alt="Venom-OS-icon"/>
  <h1 align="center">VenomOS 𝐕🕷️🕸️</h1>
  <p align="center"> VenomOS is a 64-bit educational operating system built from scratch using Assembly (NASM) and Modern C++. It boots from a custom BIOS bootloader into a freestanding Long Mode kernel with physical/virtual memory management, a heap, preemptive multitasking, ring 3 user mode with per-process address spaces, a persistent filesystem (VenomFS), an ELF64 loader, system calls, a VBE linear framebuffer with an 8×8 bitmap font and drawing syscalls, an interactive shell, and a built-in Snake game.</p>
</div>

<div align="center">

<div align="center">
  <img src="https://img.shields.io/static/v1?label=Platform&message=x86__64&color=4C0099" alt="platform"/>
  <img src="https://img.shields.io/static/v1?label=C%2B%2B&message=17&color=4C0099" alt="language"/>
  <img src="https://img.shields.io/static/v1?label=Assembly&message=NASM&color=4C0099" alt="assembly"/>
  <br>
  <img src="https://img.shields.io/static/v1?label=Bootloader&message=Custom&color=4C0099" alt="bootloader"/>
  <img src="https://img.shields.io/static/v1?label=Status&message=Active&color=4C0099" alt="status"/>
  <br>
   <img src="https://img.shields.io/static/v1?label=License&message=MIT&color=4C0099" alt="license"/>
</div>
<br>

<div align="center">
  
  [![Instagram](https://img.shields.io/badge/Instagram-%23E4405F.svg?style=for-the-badge&logo=Instagram&logoColor=white)](https://instagram.com/@bassemmohamed_0)
  [![Reddit](https://img.shields.io/badge/Reddit-%23FF4500.svg?style=for-the-badge&logo=Reddit&logoColor=white)](https://reddit.com/user/00xBassemMohamed)
  [![X](https://img.shields.io/badge/X-black.svg?style=for-the-badge&logo=X&logoColor=white)](https://x.com/@Basem2Mohamed)
  
</div>
<p align="center">Made possible by <a href="https://bassemmohamed.pages.dev/"><strong>BassemMohamed</strong></a></p>

A 64-bit educational operating system built completely from scratch using **Assembly** and **Modern C++**.

No external operating system libraries.  
No GRUB.  
No Limine.  
No UEFI Framework.

Everything boots directly from BIOS.

</div>

# Screenshots
### Booting <br>
<img src="assets/Screenshot-1.png" alt="booting"  width="800">

### VenomOS <br>
<img src="assets/Screenshot-2.png" alt="venomos"  width="800">

### Commands <br>
<img src="assets/Screenshot-3.png" alt="commands"  width="800">

### Snake <br>
<img src="assets/Screenshot-4.png" alt="snake"  width="800">

> The screenshots show the early boot, shell and Snake stages. They predate the memory
> manager, multitasking, filesystem and process features described below, so the boot
> log and the command list in a current build are longer than what is pictured.

---

# Features

**Boot**

- Custom Stage 1 and Stage 2 bootloaders (no GRUB / Limine / UEFI)
- BIOS disk loading, CPU feature check (CPUID / Long Mode support)
- BIOS `E820` physical memory map detection, handed to the kernel
- A20 line enable, Global Descriptor Table, Protected Mode transition
- Long Mode (64-bit) with the NX (no-execute) bit enabled
- Custom linker script, fully bootable 50 MiB disk image (16 MiB VenomFS + 34 MiB FAT32), QEMU ready

**Kernel**

- Freestanding C++17 kernel (no exceptions, no RTTI, no standard library)
- VGA text terminal with colors, scrolling and hardware cursor
- IDT, remapped 8259 PIC, hardware interrupts (timer + PS/2 keyboard) and CPU exception handling
- PS/2 keyboard driver (shift, caps lock, extended scancodes)
- VBE/VESA probe in Stage 2 selects a 1024×768×32 linear framebuffer mode (without switching the display at boot), the kernel maps the 3 MiB frame into a kernel-only high-half window, fills and self-tests it, and exposes an 8×8 bitmap font plus ring 3 drawing syscalls (`put_pixel`, `fill_rect`, `blit`, `draw_text`)
- Double-buffered framebuffer (Stage 14.2): a 3 MiB off-screen back buffer allocated from PMM frames and mapped into a kernel-only virtual window; drawing (including new `draw_line`/`draw_rect` primitives) lands in the back buffer and only `fb::present()`/`present_rect()` flush changes to the display, with an automatic direct-to-hardware fallback if the allocation fails
- Graphics mode (Stage 14.1): the `gfx` shell command switches the display from VGA text to VBE 1024×768×32 graphics through the Bochs/QEMU VBE DISPI ports (`0x1CE`/`0x1CF`), lifting the rows 0–63 VGA reservation and drawing a full-screen welcome screen; if DISPI is unavailable the display stays in VGA text mode (safe fallback)
- Mouse events (Stage 14.3): the PS/2 mouse IRQ 12 handler assembles 3-byte packets (across per-byte interrupts, with 9-bit signed deltas) and enqueues `EVENT_MOVE` / `EVENT_BUTTON_DOWN` / `EVENT_BUTTON_UP` records into a 64-entry kernel ring buffer, drained from ring 3 through the new `mouse_poll` syscall (34); the driver initialization uses the standard i8042 port 2 configuration sequence and the PIC masks now unmask the IRQ2 cascade and IRQ12; the older `mouse_get`/`mouse_cursor` syscalls remain available
- Window management (Stage 14.4): fixed pool of 8 windows (`kernel/window.cpp`, ids 1–8) exposed through `win_create`, `win_move`, `win_close`, `win_active`, `win_get_active` and `win_info` (syscalls 35–40); geometry is validated, positions are clamped to the screen, new windows become active and closing the active window falls back to the highest remaining id. Stage 17.3 adds `win_set_flags` (45) for fixed windows
- Window compositor (Stage 14.5): `window::compose()` redraws the desktop and all windows into the framebuffer back buffer and presents it in graphics mode; inactive windows are drawn in ascending id order and the active window last (focus is the top of the Z-order), each with a 1px border, a 16px title bar labelled `Window N`, and separate active/inactive colors; window syscalls and the `gfx` switch trigger recomposition, while window metadata still works without drawing in VGA text mode
- GUI toolkit (Stage 15): fixed pool of 16 widgets (`kernel/widget.cpp`, ids 1–16) attached to windows in client-relative coordinates and drawn as part of `window::compose()`, exposing label and button types with caption updates through `widget_create`, `widget_set_text` and `widget_close` (syscalls 41–43); `gui_poll` (44) drains mouse events, tracks focus/pressed state across overlapping windows and returns click events with pressed/unpressed button feedback
- First GUI app (Stage 16): `gui.elf` (`kernel/gui_app.asm`, a stripped static PIE seeded into VenomFS at boot) creates a window with two labels and two buttons and runs a `gui_poll` event loop; clicking "Click me" increments a live counter label and clicking "Quit" closes the window and exits, proving the window/widget/event stack end to end
- Desktop startup (Stage 17.1): a `boot.cfg` file on VenomFS selects the boot mode; `gui` switches the display to VBE 1024×768×32 graphics via the DISPI switch and launches the seeded `gui.elf` automatically (no `gfx`/`run` needed); missing or other values keep the default CLI mode, and any graphics/init/launch failure falls back to the VGA text console
- Desktop Shell (Stage 17.2): a standalone ring 3 desktop shell (`kernel/desktop.asm`, a stripped static PIE seeded as `desktop.elf`). The `desktop` token in `boot.cfg` enters graphics mode and runs it; it draws a thin taskbar with a `Launcher` button that opens a launcher window, and launching an app button spawns it (`spawn` syscall) — a failed spawn just marks the button `Failed` and the shell keeps running with the other apps
- Window management (Stage 17.3): interactive window chrome shared by all GUI tasks through the `gui_poll` event pump (`kernel/window.cpp`): every regular window has a 12×12 close button (`X`, with pressed feedback) at the right end of its title bar that closes the window on release, and its title bar can be dragged to move the window live with screen clamping. `win_set_flags` (syscall 45, `FLAG_FIXED = 1`) disables both for a window; the desktop shell marks its taskbar fixed so it stays docked and has no close button, and checks while idle whether its launcher window still exists so a user-closed launcher can be reopened. `tests/desktop_window_test.py` covers the fixed taskbar, title-bar dragging, close buttons, launcher recovery and closing the spawned `gui.elf` window while the shell survives
- Physical Memory Manager (bitmap frame allocator driven by the `E820` map)
- Paging: 4 KiB mappings, page protection, per-process address spaces
- Kernel heap (`kmalloc` / `kfree`) with block splitting, merging, and double-free / corruption detection

**Multitasking and processes**

- Preemptive, timer-driven priority-band round-robin scheduler (0..15, default 0; a running task is never preempted by a lower-priority ready task), with aging so a waiting ready task gains one effective step per 10 ticks (bounded) and can never starve
- Full process control block: PID, parent/child links, 7-state lifecycle, exit codes
- Synchronization primitives: FIFO `sync::Mutex` (recursive ownership, dead-owner hand-off, try-lock, timed lock), counting `sync::Semaphore` (try-take, timed take), `sync::Condvar` (timed wait with full recursion-depth restore, signal, broadcast) and writer-preferring `sync::RwLock` (recursive readers/writers, timed locks, dead-owner cleanup), exposed to ring 3 through a per-process handle table
- Zombie reaping (`wait`), sleeping, blocking, and an always-ready idle task
- Ring 3 user mode with a TSS and a per-task kernel stack (`RSP0`)
- `int 0x80` system call interface (45 syscalls; see [System Calls](#system-calls))
- Validated user-pointer access (`usercopy`) so user code cannot trick the kernel into reading arbitrary memory
- Ring 3 faults (`#GP`, page faults, invalid opcode, divide error, debug traps, stack overflow into a guard page) terminate only the offending process

**Storage and executables**

- ATA PIO disk driver (primary master, polling)
- **VenomFS**: a custom persistent filesystem that self-formats on first boot
- ELF64 loader: validates the executable, maps every `PT_LOAD` segment into a private address space with `W^X` and NX applied, and runs it as a real ring 3 process

**User-facing**

- Interactive command shell
- Built-in Snake game

---

# Boot Process

```text
BIOS
 │
 ▼
Stage 1 Bootloader   (512 bytes at 0x7C00, loads Stage 2)
 │
 ▼
Stage 2 Bootloader
 │
 ├── Check CPU support (CPUID / Long Mode)
 ├── Load the kernel from disk into a temporary buffer
 ├── Detect the physical memory map (BIOS INT 15h, E820)
 ├── Probe VBE for a 1024x768x32 linear framebuffer (INT 10h 4F00/4F01, mode left unchanged)
 ├── Enable A20
 ├── Load GDT (ring 0 + ring 3 segments + TSS descriptor)
 ├── Switch to Protected Mode
 ├── Relocate the kernel to 0x100000
 ├── Build identity-mapped page tables (first 1 GiB, 2 MiB pages)
 ├── Enable PAE, Long Mode and NX, then enable paging
 │
 ▼
64-bit Kernel (kernel_main)
 │
 ├── VGA, keyboard, IDT/PIC, timer
 ├── Physical Memory Manager, paging, heap
 ├── Tasks / scheduler
 ├── ATA driver, VenomFS
 └── Boot self-tests, then the interactive shell
```

For the full picture (memory layout, address spaces, scheduling, syscalls, ELF loading, VenomFS on-disk layout) see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

# Project Structure

```
VenomOS
│
├── boot/
│   ├── stage1.asm        Stage 1 boot sector
│   ├── stage2.asm        Mode switching, kernel relocation, page tables
│   ├── cpu_check.asm     CPUID / Long Mode check
│   ├── mmap.asm          E820 memory map detection
│   ├── a20.asm, gdt.asm, disk.asm, print.asm
│
├── kernel/
│   ├── kernel_entry.asm, kernel.cpp   Entry and boot sequence
│   ├── linker.ld, user_link.ld        Kernel and user-program linker scripts
│   ├── vga.*, keyboard.*              Terminal and input drivers
│   ├── interrupts.*                   IDT, PIC, exceptions, syscalls
│   ├── pmm.*, paging.*, heap.*        Physical, virtual and heap memory
│   ├── task.*, scheduler.*, task_switch.asm   PCBs, lifecycle, scheduling
│   ├── sync.*, syncobj.*              Kernel mutex/semaphore/condvar/rwlock primitives and ring 3 sync handles
│   ├── fd.*                           Per-process file descriptor table
│   ├── ring3.*, usercopy.*            User mode, TSS, safe user-memory access
│   ├── ata.*, fs.*                    Disk driver and VenomFS
│   ├── elf.*, process.*               ELF64 validation and process loading
│   ├── shell.*, snake.*, window.*, widget.*   Shell, Snake, window manager and GUI toolkit
│   └── user_program*.asm, demo_elf.asm, demo_piething.asm, gui_app.asm,
│       demo_hello_blob.asm, gui_app_blob.asm, stack_overflow_program*.asm   Ring 3 demo/GUI programs
│
├── tools/                  Host-side tools: mkvenomfs.py (+ test),
│                           mkfat32.py, fatroot/ (FAT32 seed files)
├── tests/                  QEMU end-to-end and host-side test scripts
├── include/                io.hpp, stdint.hpp, stddef.hpp, version.hpp (version string)
├── docs/                   Architecture, roadmap, step-by-step design notes
├── .github/workflows/      CI workflow (build + host tests)
├── example.github/         Issue / PR templates (not yet enabled)
├── build/                  Generated by make (not committed)
└── Makefile
```

---

# Shell Commands

| Command | Description |
|---------|-------------|
| `help` | Show available commands |
| `clear` | Clear the screen |
| `version` | Show the OS version |
| `whoami` | Display the current user |
| `snake` | Launch the Snake game |
| `meminfo` | Show physical frame usage and kernel heap usage |
| `memtest` | Run a `kmalloc` / `kfree` allocate-write-verify-free test |
| `tasks` | Spawn two preemptively scheduled counter tasks (screen rows 20 and 21); the shell stays usable |
| `sync` | Run the kernel synchronization self-test: recursive mutex, contended counter, FIFO hand-off, zero-count semaphore, dead-owner hand-off, try/timed waits, condition variable wait/signal/broadcast, read/write lock concurrency and heap-leak check |
| `usermode` | Run the ring 3 demo as its own task: prints through a real syscall, then deliberately executes a privileged instruction and is terminated by the resulting `#GP` |
| `stackoverflow` | Run a ring 3 task that overflows its stack into the guard page and is terminated |
| `ls` | List files in VenomFS |
| `cat <file>` | Print a file |
| `write <file> <text>` | Create or overwrite a file |
| `rm <file>` | Delete a file |
| `run <file>` | Load an ELF64 executable from VenomFS into its own address space and run it as a process (try `run hello.elf`) |
| `ps` | List live processes: PID, parent PID, state, name, exit code for zombies |
| `wait` | Block until any child of the shell exits, reap it, and report its exit code |
| `sleep <ticks>` | Put the shell task to sleep (about 18 ticks per second) |
| `gfx` | Switch the display from VGA text mode to VBE 1024×768×32 graphics via the VBE DISPI ports and draw a full-screen welcome screen; falls back to VGA text with a message if DISPI is unavailable |
| `fbtest` | Run the framebuffer double-buffer staging self-test and draw a line/rectangle demo through the back buffer + partial `present_rect` flush |

---

# System Calls

User programs enter the kernel with `int 0x80`. The syscall number goes in `rax`, arguments in `rdi`, `rsi` and `rdx` (some drawing calls also use `r10` and `r8`), and the result comes back in `rax` (`-1` on error; see [System calls](#system-calls) for the full table).

| Number | Name | Arguments | Behavior |
|--------|------|-----------|----------|
| 0 | `SYS_EXIT` | `rdi` = exit code | Terminates the process; the parent can reap the exit code with `wait` |
| 1 | `SYS_WRITE` | `rdi` = pointer, `rsi` = length | Prints to the terminal. The buffer is validated and copied from user memory; returns bytes written, or `-1` on a bad pointer or a length over 1 MiB |
| 2 | `SYS_SLEEP` | `rdi` = ticks | Sleeps the calling task; returns `0` |
| 3 | `SYS_GETPID` | - | Returns the caller's PID |
| 4 | `SYS_GETPPID` | - | Returns the caller's parent PID |
| 5 | `SYS_UPTIME` | - | Returns timer ticks since boot |
| 6 | `SYS_READ` | `rdi` = fd, `rsi` = buffer, `rdx` = length | Reads up to 256 bytes from a descriptor. fd 0 is the console and blocks until at least one key is typed; file descriptors from `SYS_OPEN` read sequentially. Returns bytes read (`0` at EOF), or `-1` |
| 7 | `SYS_FILESIZE` | `rdi` = path | Returns the file size in bytes, or `-1` |
| 8 | `SYS_READFILE` | `rdi` = path, `rsi` = buffer, `rdx` = length | Reads a file (at most 4096 bytes); returns bytes copied, or `-1` |
| 9 | `SYS_SPAWN` | `rdi` = path, `rsi` = `argv[]`, `rdx` = `envp[]` | Starts an ELF file as a child process and returns its PID, or `-1`. `argv[]`/`envp[]` are NULL-terminated user arrays of C strings (16 arguments / 8 environment strings, each at most 31 characters); a `0` pointer means "none" |
| 10 | `SYS_WAITPID` | `rdi` = child PID (0 = any child), `rsi` = `int*` exit-code out (0 = none) | Blocks until the child exits, reaps it, writes its exit code through the pointer, and returns the reaped PID, or `-1` |
| 11 | `SYS_OPEN` | `rdi` = path, `rsi` = flags (must be 0) | Opens an existing file read-only in the lowest free descriptor from 3 to 7 and returns it, or `-1` |
| 12 | `SYS_CLOSE` | `rdi` = fd | Closes a descriptor returned by `SYS_OPEN` and returns `0`, or `-1` (standard descriptors 0-2 cannot be closed) |
| 13 | `SYS_SYNC_CREATE` | `rdi` = type (`1` mutex, `2` semaphore, `3` condvar, `4` rwlock), `rsi` = initial count for a semaphore | Creates a synchronization object and returns its handle (`0-7`), or `-1` |
| 14 | `SYS_SYNC_LOCK` | `rdi` = mutex handle, `rsi` = timeout ticks (`0` = try-lock, `-1` = wait forever) | Locks the mutex; returns `1` when acquired, `0` on busy/timed out, `-1` on error |
| 15 | `SYS_SYNC_UNLOCK` | `rdi` = mutex handle | Unlocks a mutex owned by the caller and returns `0`, or `-1` |
| 16 | `SYS_SYNC_TAKE` | `rdi` = semaphore handle, `rsi` = timeout ticks (`0` = try-take, `-1` = wait forever) | Takes a permit; returns `1` when acquired, `0` on timeout, `-1` on error |
| 17 | `SYS_SYNC_RELEASE` | `rdi` = semaphore handle | Releases a permit and returns `0`, or `-1` |
| 18 | `SYS_SYNC_CLOSE` | `rdi` = handle | Drops the caller's handle reference and returns `0`, or `-1` |
| 19 | `SYS_SYNC_WAIT` | `rdi` = condvar handle, `rsi` = mutex handle, `rdx` = timeout ticks (`0` = immediate check, `-1` = wait forever) | Waits on the condvar while the caller owns the mutex; releases every recursion level and restores it before returning. Returns `1` when signalled, `0` on timeout, `-1` on error |
| 20 | `SYS_SYNC_SIGNAL` | `rdi` = condvar handle | Wakes the oldest waiter and returns `0`, or `-1` |
| 21 | `SYS_SYNC_BROADCAST` | `rdi` = condvar handle | Wakes every waiter and returns `0`, or `-1` |
| 22 | `SYS_SYNC_READLOCK` | `rdi` = rwlock handle, `rsi` = timeout ticks (`0` = try, `-1` = wait forever) | Acquires a shared read lock; returns `1` when acquired, `0` on timeout, `-1` on error (a writer cannot take a read lock) |
| 23 | `SYS_SYNC_WRITELOCK` | `rdi` = rwlock handle, `rsi` = timeout ticks (`0` = try, `-1` = wait forever) | Acquires an exclusive write lock; returns `1` when acquired, `0` on timeout, `-1` on error (a reader cannot upgrade) |
| 24 | `SYS_SYNC_READUNLOCK` | `rdi` = rwlock handle | Releases one read hold and returns `0`, or `-1` if the caller held none |
| 25 | `SYS_SYNC_WRITEUNLOCK` | `rdi` = rwlock handle | Releases one write hold and returns `0`, or `-1` if the caller is not the writer |
| 26 | `SYS_SETPRIO` | `rdi` = target PID (`0` = self), `rsi` = priority `0-15` | Sets the task's scheduling priority (higher runs before lower) and re-runs the scheduler immediately; returns `0`, or `-1` if the PID is stale or gone |
| 27 | `SYS_GETPRIO` | `rdi` = target PID (`0` = self) | Returns the task's current priority, or `-1` if the PID is stale or gone |
| 28 | `SYS_PUT_PIXEL` | `rdi` = x, `rsi` = y, `rdx` = color (`0x00RRGGBB`) | Draws one pixel in the linear framebuffer; returns `0`, or `-1` if out of bounds (rows 0–63 are reserved for legacy VGA text/font VRAM while in text mode) |
| 29 | `SYS_FILL_RECT` | `rdi` = x, `rsi` = y, `rdx` = w, `r10` = h, `r8` = color | Fills a rectangle clamped to the screen; returns `0`, or `-1` on a zero-sized/out-of-bounds rectangle |
| 30 | `SYS_BLIT` | `rdi` = pixel buffer, `rsi` = src width, `rdx` = src height, `r10` = dst x, `r8` = dst y | Copies a row-major buffer of 32-bit `0x00RRGGBB` pixels into the framebuffer (clipped at the screen edge); the buffer is validated with `usercopy`. Returns `0`, or `-1` on bad size/pointer/position |
| 31 | `SYS_DRAW_TEXT` | `rdi` = x, `rsi` = y, `rdx` = string pointer, `r10` = color | Draws a NUL-terminated string (at most 256 characters, `\n` supported) with the 8×8 bitmap font; the string is copied with `usercopy`. Returns `0`, or `-1` on bad pointer/position |
| 32 | `SYS_MOUSE_GET` | `rdi` = `uint8_t*` buttons out, `r10` = `int32_t*` x out, `r8` = `int32_t*` y out | Reads the PS/2 mouse state: absolute cursor position and buttons (`0x1`/`0x2`/`0x4` left/middle/right); returns `1` if the pointer moved since the previous call, `0` otherwise, `-1` on bad pointers or no mouse |
| 33 | `SYS_MOUSE_CURSOR` | `rdi` = `1` show / `0` hide | Shows or hides the on-screen cursor (visible by default); returns `0` |

Any other number returns `-1`.

---

# Build Requirements

- NASM
- x86_64-elf GCC Toolchain (`x86_64-elf-g++`, `x86_64-elf-ld`, `x86_64-elf-objcopy`)
- GNU Make
- QEMU (`qemu-system-x86_64`)

---

# Build

```bash
make
```

This produces `build/venomos.img`, a 50 MiB disk image: the boot sectors, kernel and VenomFS in the first 16 MiB, then a 34 MiB FAT32 volume. Building it needs `python3` (the FAT32 volume is generated by `tools/mkfat32.py` from the files in `tools/fatroot/`). The build fails on purpose if the Stage 1 binary is not exactly 512 bytes, Stage 2 is not exactly 3072 bytes, or the kernel outgrows its 240-sector (120 KiB) budget.

**Clean, reproducible build.** Everything generated lives in `build/`, which is listed in `.gitignore` and must never be committed:

```bash
make clean && make     # rebuild everything from source
make check-clean       # fails if git tracks any generated output (build/, *.o, *.img, *.elf, *.bin)
```

# FAT32 (read-only)

The second part of the disk is a standard FAT32 volume, so files can be prepared on the host. Put files in `tools/fatroot/` (8.3 names) and rebuild; in the shell use `fat ls [path]` and `fat cat <path>`. The driver (`kernel/fat32.cpp`) mounts it at boot and checks `FATTEST.TXT`. Limits: read-only, 8.3 names only (long file names are skipped), 512-byte sectors, no write support, and programs still cannot be started from it (`run` uses VenomFS). `make test-fat32` runs host-side tests, including fragmented files and corrupted volumes, with only `g++` and `python3`.

# Adding your own programs to the disk image

`hello.elf`, `hellopie.elf` and `gui.elf` are seeded into VenomFS by the kernel at every boot, but you can also stage your own programs (or any plain files) onto the built image from the host, with no kernel change or rebuild:

```bash
make                                            # build build/venomos.img
make build/demo_piething_pie.elf                # example: build a static PIE
python3 tools/mkvenomfs.py build/venomos.img \
    myprog.elf=build/demo_piething_pie.elf \
    note.txt=path/to/any/text.txt
make run                                        # boot: `run myprog.elf`, `cat note.txt`, `ls`
```

`tools/mkvenomfs.py` (also `make install-programs FILES=name=src`) writes the kernel's on-disk format directly: up to 64 files, 31-character names, one contiguous run of blocks or up to 4 extents per file, replacing an existing name in place and freeing its old blocks. The FAT32 volume is left byte-identical. `make test-mkvenomfs` runs a host-side structural test, and `tests/ring3_hosttool_test.py` does the full end-to-end check in QEMU.

# Running programs with arguments

`run <file> [args...]` starts an ELF from VenomFS. The process gets the standard System V x86-64 entry stack: at `_start`, `RSP` is 16-byte aligned and points at `argc`, then `argv[0..argc-1]`, a NULL, `envp[...]`, a NULL, and an `AT_NULL` auxv pair. `argv[0]` is the file name; the shell passes `OS=VenomOS` and `SHELL=venomsh` as the environment. Limits: 16 arguments, 8 environment strings, 2 KiB in total. No registers carry arguments. `hello.elf` prints its arguments, e.g. `run hello.elf one two`.

# System calls

User programs call `int 0x80` with the number in `rax` and arguments in `rdi`, `rsi`, `rdx` (drawn rectangles/blits/text also use `r10` and `r8`); the result comes back in `rax` (`-1` on error). User pointers are validated page by page.

| # | Name | Arguments | Result |
|---|------|-----------|--------|
| 0 | exit | code | does not return |
| 1 | write | ptr, len | bytes written |
| 2 | sleep | ticks | 0 |
| 3 | getpid | - | pid |
| 4 | getppid | - | parent pid |
| 5 | uptime | - | timer ticks since boot |
| 6 | read | fd, buf, len (max 256) | bytes read, 0 at EOF, or -1; fd 0 blocks until a key is available unless len is 0 |
| 7 | filesize | path | size in bytes |
| 8 | readfile | path, buf, len (max 4096) | bytes copied |
| 9 | spawn | path, argv[], envp[] | child PID, or -1; each array is a user pointer to a NULL-terminated array of C strings (0 = none). The child gets them verbatim, with `argv[0]` defaulting to `path` when `argc` is 0 |
| 10 | waitpid | child pid (0 = any), int* exit code | reaped child PID, or -1; blocks until the child is reaped and writes its exit code to `*exit_code` |
| 11 | open | path, flags (0 = read-only) | lowest free fd from 3 to 7, or -1 |
| 12 | close | fd | 0, or -1; only descriptors returned by `open` may be closed |
| 13 | sync_create | type (1 mutex, 2 semaphore, 3 condvar, 4 rwlock), initial | handle 0-7, or -1 |
| 14 | sync_lock | handle, timeout ticks (0 = try, -1 = forever) | 1 acquired, 0 busy/timed out, -1 error |
| 15 | sync_unlock | handle | 0, or -1; only the owner may unlock |
| 16 | sync_take | handle, timeout ticks (0 = try, -1 = forever) | 1 acquired, 0 timed out, -1 error |
| 17 | sync_release | handle | 0, or -1 |
| 18 | sync_close | handle | 0, or -1; drops this process's reference to the object |
| 19 | sync_wait | condvar handle, mutex handle, timeout ticks (0 = immediate, -1 = forever) | 1 signalled, 0 timed out, -1 error; caller must own the mutex |
| 20 | sync_signal | condvar handle | 0, or -1; wakes the oldest waiter |
| 21 | sync_broadcast | condvar handle | 0, or -1; wakes every waiter |
| 22 | sync_readlock | rwlock handle, timeout ticks (0 = try, -1 = forever) | 1 acquired, 0 timed out, -1 error |
| 23 | sync_writelock | rwlock handle, timeout ticks (0 = try, -1 = forever) | 1 acquired, 0 timed out, -1 error |
| 24 | sync_readunlock | rwlock handle | 0, or -1; releases one read hold |
| 25 | sync_writeunlock | rwlock handle | 0, or -1; only the writer may unlock |
| 26 | setprio | pid (0 = self), priority 0-15 | 0, or -1; higher priority runs before lower, changes take effect immediately |
| 27 | getprio | pid (0 = self) | current priority, or -1 for a stale or gone pid |
| 28 | put_pixel | x, y, color | 0, or -1 if out of bounds; color is `0x00RRGGBB` |
| 29 | fill_rect | x, y, w, h (r10), color (r8) | 0, or -1; rectangle is clamped to the screen, rows 0–63 are reserved for legacy VGA text/font VRAM in text mode |
| 30 | blit | pixels, src_w, src_h, dst_x (r10), dst_y (r8) | 0, or -1; copies a row-major buffer of 32-bit `0x00RRGGBB` pixels, clipped to the screen, pointer validated with `usercopy` |
| 31 | draw_text | x, y, string, color (r10) | 0, or -1; draws a NUL-terminated string (max 256 chars, `\n` supported) with the 8×8 bitmap font |
| 32 | mouse_get | buttons* (out), x* (r10, out), y* (r8, out) | 1 if the pointer moved since the last call, 0, or -1 on bad pointers/no mouse; position is absolute, buttons are `0x1`/`0x2`/`0x4` |
| 33 | mouse_cursor | show (1) / hide (0) | 0; the small white triangle cursor is visible by default |
| 34 | mouse_poll | Event* out (20 bytes) | 1 if an event was copied, 0 when the queue is empty, or -1 on a bad pointer/no mouse; layout: `uint8_t type, button, buttons, reserved` then `int32_t x, y, dx, dy`; `type` is 1 move, 2 button down, 3 button up; `button` is `0x1`/`0x2`/`0x4` (0 for moves); `buttons` is the live mask after the event |
| 35 | win_create | x, y, w, h (r10) | new window id (1–8) and makes it active, or -1; w/h must be non-zero and fit the screen, and x/y are clamped so the window stays on screen |
| 36 | win_move | id, x, y | 0, or -1 for an unknown id; x/y are clamped to the screen |
| 37 | win_close | id | 0, or -1; closing the active window activates the highest remaining id (or 0 if none) |
| 38 | win_active | id | 0, or -1 for an unknown id; makes that window active |
| 39 | win_get_active | - | active window id, or 0 when no window exists |
| 40 | win_info | id, Info* out (24 bytes) | 0, or -1 on an unknown id/bad pointer; layout: `int32_t id, x, y` then `uint32_t w, h, active` (1 for the active window) |
| 41 | widget_create | Spec* spec (48 bytes) | new widget id (1–16), or -1; layout: `int32_t window_id, x, y` then `uint32_t type, w, h` then `char text[24]` (NUL-terminated, max 23 chars); `type` is 1 label or 2 button; client-relative x/y, w/h at least 8 and fully inside the window client area |
| 42 | widget_set_text | id, string | 0, or -1 for an unknown id, bad pointer or missing NUL; copies up to 23 chars and recomposes |
| 43 | widget_close | id | 0, or -1 for an unknown id; frees the slot and recomposes |
| 44 | gui_poll | Event* out (20 bytes) | 1 if a click event was copied, 0 when none is pending, or -1 on a bad pointer; layout: `uint32_t type` (1 = click), `int32_t widget_id, window_id, x, y` (screen coordinates at release); drains queued mouse events, drives title-bar drag/close-button chrome, updates pressed state and recomposes when focus/state changes |
| 45 | win_set_flags | id, flags | 0, or -1 for an unknown id; `flags` bit 0 (`FLAG_FIXED = 1`) makes the window fixed (no title-bar drag and no close button) and recomposes |

Each process has its own 8-entry descriptor table: `0` console input, `1`/`2` console output, and up to five read-only file descriptors with independent offsets. Descriptors are not inherited by children. Files are still read-only through descriptors; `write` and `readfile` remain path-based.

Synchronization objects live in a global 16-object pool and are referenced through each process's 8-entry handle table. `spawn` children inherit the parent's handle slots (the same handle number refers to the same object across processes) and each holds its own reference; `sync_close` or process exit releases that reference, and the object is destroyed when its last reference goes away. Mutexes are recursive for their owner, have FIFO waiting, and are released to a waiter if the owner exits; semaphores are counting with FIFO waiters and a maximum initial count of 1,000,000. Condition variables have FIFO waiters; `sync_wait` requires the caller to own the mutex, releases all recursion levels, and reacquires the same depth before returning, while `sync_signal` wakes one waiter and `sync_broadcast` wakes all. Read/write locks allow concurrent recursive readers or one recursive writer, prefer a queued writer over new readers, and drop a dead task's read or write hold (handing the lock on); a task cannot take a read lock while writing and a reader cannot upgrade to a writer.

# Run

```bash
make run            # opens the QEMU window
make run-headless   # no display, serial console on stdio
make clean          # remove build/ (this also discards the disk image and every file in VenomFS)
```

The image is booted as an IDE hard disk. On the first boot of a fresh image the kernel formats VenomFS automatically. Files then persist across reboots for as long as you keep the same image. `hello.elf` (static `ET_EXEC`), `hellopie.elf` (static PIE) and `gui.elf` (the Stage 16 GUI app) are all rewritten into VenomFS on every boot; try `run hello.elf`, `run hello.elf one two`, `run hellopie.elf`, or `run gui.elf` followed by `gfx` to launch the GUI app. Other files staged with `tools/mkvenomfs.py` (see [Adding your own programs](#adding-your-own-programs-to-the-disk-image)) stay put across rebuilds and reboots.

---

# Technologies

- NASM Assembly
- C++17
- Freestanding Environment
- Custom Linker Script
- BIOS Boot
- x86_64 Architecture
- QEMU

---

# Project Status

| Phase | Status |
|-------|--------|
| Bootloader (Stage 1 + Stage 2, A20, GDT, Protected Mode, Long Mode) | Complete |
| C++ kernel and VGA terminal | Complete |
| Physical Memory Manager, paging, kernel heap | Complete |
| Interrupts, keyboard, shell | Complete |
| Ring 3 user mode, TSS, `int 0x80` syscalls | Complete |
| Preemptive multitasking (round-robin scheduler) | Complete |
| ATA driver and VenomFS | Complete |
| Per-process address spaces and process loading | Complete |
| ELF64 loader with hardened validation (`W^X`, NX, bounds checks) | Complete |
| Process lifecycle (PID, parent/child, states, exit codes, `wait`) | Complete |
| Kernel synchronization primitives (`sync::Mutex`, `sync::Semaphore`, `sync::Condvar`, `sync::RwLock`) | Complete |
| Synchronization try-lock/timed waits and ring 3 handles (`sync_*` syscalls) | Complete |
| Condition variables (kernel `sync::Condvar`, ring 3 `sync_wait`/`sync_signal`/`sync_broadcast`) | Complete |
| Read/write locks (kernel `sync::RwLock`, ring 3 `sync_readlock`/`sync_writelock`/`sync_readunlock`/`sync_writeunlock`) | Complete |
| Blocking keyboard input and per-process read-only file descriptors | Complete |
| Syscall pointer validation (`usercopy`) | Complete |
| Framebuffer (VBE 1024×768×32, 8×8 font, `put_pixel`/`fill_rect`/`blit`/`draw_text`) | Complete |
| Graphics mode (Stage 14.1: `gfx` command, VBE DISPI `0x1CE`/`0x1CF` switch, rows 0–63 unlocked, safe VGA text fallback) | Complete |
| Framebuffer improvements (Stage 14.2: 3 MiB back buffer, `present`/`present_rect`, `draw_line`/`draw_rect`, partial mouse-cursor flushes, `fbtest` command, direct-write fallback) | Complete |
| PS/2 mouse (IRQ 12, timer-ISR cursor repaint, `mouse_get`/`mouse_cursor`) | Complete |
| Mouse events (Stage 14.3: 64-entry IRQ event queue, `mouse_poll` syscall, standard i8042 init) | Complete |
| Window management (Stage 14.4: 8-window pool, `win_*` syscalls 35–40, screen clamping, active-window tracking) | Complete |
| Window compositor (Stage 14.5: desktop/window redraw, focus Z-order, borders and title bars, live recomposition) | Complete |
| GUI toolkit (Stage 15: 16-widget pool, labels/buttons, `widget_*` + `gui_poll` syscalls 41–44, click event loop) | Complete |
| First GUI app (Stage 16: `gui.elf` window with labels/buttons, live counter, Quit, end-to-end test) | Complete |
| Desktop startup (Stage 17.1: `boot.cfg` boot mode, automatic GUI mode with `gui.elf` launch, CLI fallback) | Complete |
| Desktop Shell (Stage 17.2: ring 3 `desktop.elf`, `desktop` boot.cfg token, taskbar + launcher window, app spawning) | Complete |
| Window management (Stage 17.3: title-bar dragging, close button on windows, `win_set_flags` (45) fixed windows, fixed shell taskbar, launcher close/reopen, `desktop_window_test.py`) | Complete |
| Snake game | Complete (bonus) |

Several items that earlier revisions of this README listed as "Planned" (Physical Memory Manager, Heap Allocator, Virtual Memory Manager, ATA Driver, Process Scheduler, Multitasking, User Mode, ELF Loader, System Calls) are implemented now. VenomFS is a custom filesystem, not FAT.

### Boot-time self-tests

`kernel_main()` runs real checks at boot and prints `PASS` / `FAIL` for each: paging, framebuffer mapping/fill/read-back, syscall pointer validation, the syscall table, task lifecycle, kernel synchronization primitives, ring 3 stack selection, the ATA drive, the ELF loader and filesystem error handling. They run against the real kernel, not hardcoded strings.

---

# Known Limitations

These describe the code as it is today.

**Memory**

- The physical memory manager tracks only the first 1 GiB of RAM, and the boot identity map covers the same 1 GiB.
- ELF executables must be linked at or above `0x40000000` (1 GiB); lower addresses overlap the kernel's identity map and are rejected.

**Processes and scheduling**

- Single CPU core. Priority-band round robin (0..15, higher runs first, default 0) with a switch every 5 timer ticks over 128 task slots; a running task is never preempted by a lower-priority ready task, round-robin within a band prevents any band member from starving, and aging (one effective step per 10 ticks spent ready, up to +8, capped at 15) prevents a low-priority ready task from starving forever. The `idle` task never ages.
- Mutexes support recursive locking, FIFO waiting, try-lock, timed lock and dead-owner hand-off; semaphores are counting with try-take and timed take; condition variables support timed wait, signal and broadcast; read/write locks support concurrent recursive readers, one recursive writer, writer preference, timed locks and dead-holder cleanup (without upgrading a reader to a writer). They are exposed to ring 3 through `sync_create`/`sync_lock`/`sync_unlock`/`sync_take`/`sync_release`/`sync_close`/`sync_wait`/`sync_signal`/`sync_broadcast`/`sync_readlock`/`sync_writelock`/`sync_readunlock`/`sync_writeunlock`; wait timeouts are counted in scheduler ticks.
- Ring 3 programs can pass arguments and environment to `spawn` (16 arguments / 8 strings, 31 characters each) and reap a child with `waitpid`. A child that is never reaped stays a zombie until its parent exits (then `init` reaps it). The shell's `wait` reaps any child rather than a specific PID.
- Forty-five syscalls exist (`exit`, `write`, `sleep`, `getpid`, `getppid`, `uptime`, `read`, `filesize`, `readfile`, `spawn`, `waitpid`, `open`, `close`, `sync_create`, `sync_lock`, `sync_unlock`, `sync_take`, `sync_release`, `sync_close`, `sync_wait`, `sync_signal`, `sync_broadcast`, `sync_readlock`, `sync_writelock`, `sync_readunlock`, `sync_writeunlock`, `setprio`, `getprio`, `put_pixel`, `fill_rect`, `blit`, `draw_text`, `mouse_get`, `mouse_cursor`, `mouse_poll`, `win_create`, `win_move`, `win_close`, `win_active`, `win_get_active`, `win_info`, `widget_create`, `widget_set_text`, `widget_close`, `gui_poll`, `win_set_flags`). Console reads block until a key arrives; shell input consumption pauses while a ring 3 reader is waiting so keys are not stolen. Each process has up to five read-only file descriptors with independent sequential offsets; descriptors are not inherited and there is no write, seek or directory descriptor. Synchronization objects come from a global pool of 16 objects; each process holds up to 8 sync handles, inherited across `spawn`. The window manager keeps metadata for at most 8 windows (ids 1–8) in a single global pool and composites them in graphics mode (active window on top); windows are not owned by processes and have no per-window client drawing buffer yet. Stage 17.3 adds interactive title-bar dragging and a close button, driven by the shared `gui_poll` event pump; `win_set_flags` marks fixed windows (the shell's taskbar). Closing a window frees its metadata and widgets but does not notify or terminate an owning process, and there is still no close event. The GUI toolkit keeps at most 16 widgets (ids 1–16) in a global pool attached to windows in client-relative coordinates; `gui_poll` reports left-button clicks only, and widgets have no keyboard focus or arbitrary per-widget drawing beyond label/button styles.
- Executables must be static ELF64: either `ET_EXEC` or a relocation-free static PIE (`ET_DYN`, loaded at the fixed 32 GiB base). No ELF relocations are processed and dynamically linked files (`PT_INTERP`) are rejected. At most 64 KiB, at most 16 `PT_LOAD` segments, and a fixed 16 KiB user stack with a guard page.
- A fault in ring 3 terminates that process with exit code `-1`. A CPU exception in the kernel itself halts the machine.

**Storage**

- VenomFS is flat (no directories) and limited to 64 files, 31-character names and 4 extents per file, on a fixed 16 MiB area. Files reach it from the shell (`write`), from the kernel at seed time (as `hello.elf` does), or from the host with `tools/mkvenomfs.py`. VenomFS itself is read-only from the shell except through `write` (path-based create/overwrite) and `rm`; there is no write syscall yet. The separate FAT32 volume is read-only, 8.3 names only, and cannot run programs yet.
- The ATA driver is polling PIO on the primary master drive only.

**Hardware**

- 8259 PIC only (no APIC), PS/2 keyboard and mouse only. The PS/2 mouse IRQ enqueues move/button events into a 64-entry kernel ring buffer drained by `mouse_poll`; new events are dropped when the queue is full, and keyboard events are not queued yet. The display boots into VGA text mode: the 1024×768×32 linear framebuffer is probed, mapped and drawable from kernel and ring 3, with framebuffer rows 0–63 (the first 256 KiB of legacy VGA text/font VRAM) reserved while in text mode. Drawing goes through a 3 MiB off-screen back buffer (`present`/`present_rect` flush to the display; if its allocation fails drawing falls back to direct hardware writes). The `gfx` command switches the display to VBE graphics via the VBE DISPI ports (`0x1CE`/`0x1CF`) and unlocks rows 0–63; if DISPI is unavailable it stays in VGA text mode. The switch is one-way for now: while in graphics mode the VGA text console is hidden and shell output is paused (the GUI/window stages render to the framebuffer). Stage 14.4 tracks up to 8 window rectangles and the active window, and the Stage 14.5 compositor draws them in graphics mode with the active window on top of the Z-order (title bars, borders and active/inactive colors; no per-window client content buffer yet). Stage 15 adds a 16-widget toolkit (labels and buttons) drawn by the compositor in client-relative coordinates, with `gui_poll` delivering left-button clicks to the owning window and button pressed feedback; there is no keyboard-focused widget yet. Stage 16 adds the first GUI app (`gui.elf`, seeded into VenomFS at boot) demonstrating a window, live counter label and buttons end to end (`run gui.elf`, then `gfx`). Stage 17.3 adds interactive window chrome (title-bar dragging and a close button, disabled by `win_set_flags` for fixed windows); the desktop shell docks its taskbar and recovers when its launcher window is closed. No USB or networking yet.

**Build and tooling**

---

# Roadmap and Active Work

See [docs/ROADMAP.md](docs/ROADMAP.md) for the full list. Near-term candidates:

- Dynamic linking support under Executables (the last remaining item there)
- Non-contiguous VenomFS growth beyond four extents, and directories

---

# Documentation

| Document | Contents |
|----------|----------|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Current architecture: boot, memory, address spaces, tasks, syscalls, ELF loading, VenomFS layout |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Completed, in-progress and planned work, plus known limitations |
| [docs/STEP-BY-STEP.md](docs/STEP-BY-STEP.md) | Phase-by-phase build log, including bugs found and fixed along the way |
| [CHANGELOG.md](CHANGELOG.md) | Release history |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to contribute |

---

# Purpose

VenomOS is an educational operating system project created to explore low-level software development, operating system internals, bootloaders, CPU architecture, memory management, interrupt handling, and kernel programming from scratch.

---

# License

MIT License

---

<div align="center">

Made with Bassem Mohamed using Assembly and Modern C++

</div>
