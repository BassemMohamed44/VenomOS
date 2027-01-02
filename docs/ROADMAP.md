# Roadmap

The status below reflects the code in the repository. Architecture details are in [ARCHITECTURE.md](ARCHITECTURE.md).

## Completed

- Bootloader (Stage 1 + Stage 2, A20, GDT, Protected Mode, Long Mode, NX enabled)
- CPU feature check and BIOS `E820` memory map detection
- Freestanding C++17 kernel, VGA driver, PS/2 keyboard driver
- Interrupts: IDT, remapped PIC, timer, keyboard, exception handling
- Physical Memory Manager (bitmap, `E820`-driven)
- Paging with page protection, NX, and **per-process address spaces**
- Kernel heap (`kmalloc` / `kfree`, split / merge, corruption detection)
- Preemptive scheduler and multitasking: priority-band round robin (0..15, default 0, higher runs first, round robin within a band)
- Process lifecycle: PID, parent / child, 7-state machine, exit codes, zombie reaping, sleep, idle task
- Kernel synchronization primitives: FIFO recursive `sync::Mutex` with dead-owner hand-off, counting `sync::Semaphore`, `sync::Condvar` (timed wait, signal, broadcast), writer-preferring `sync::RwLock` (recursive readers and writer, timed locks, dead-holder cleanup), try/timed waits, with a boot / shell self-test (`sync`)
- Ring 3 synchronization syscalls (`sync_create`, `sync_lock`, `sync_unlock`, `sync_take`, `sync_release`, `sync_close`, `sync_wait`, `sync_signal`, `sync_broadcast`, `sync_readlock`, `sync_writelock`, `sync_readunlock`, `sync_writeunlock`): 16-object global pool, 8 handles per process, handle inheritance through `spawn`, reference-counted close and exit cleanup
- Ring 3 user mode, TSS with per-task kernel stack, `int 0x80` syscalls (`exit`, `write`, `sleep`, `getpid`, `getppid`, `uptime`, `read`, `filesize`, `readfile`, `spawn`, `waitpid`, `open`, `close`, `sync_create`, `sync_lock`, `sync_unlock`, `sync_take`, `sync_release`, `sync_close`, `sync_wait`, `sync_signal`, `sync_broadcast`, `sync_readlock`, `sync_writelock`, `sync_readunlock`, `sync_writeunlock`, `setprio`, `getprio`)
- Scheduling priorities per task (`setprio`/`getprio` syscalls 26/27)
- Scheduler aging: effective priority rises while a task waits in Ready (bounded, idle task exempt), so low-priority ready tasks cannot starve
- Blocking console input (`SYS_READ` on fd 0 waits for a key; the shell does not steal keys) and per-process read-only file descriptors (`SYS_OPEN` / `SYS_READ` / `SYS_CLOSE`)
- `W^X` memory protection: NX on user data/stack and the kernel heap, kernel image split into R+X / R / RW+NX pages, `CR0.WP`
- System V `argc`/`argv`/`envp` entry stack for ELF processes (`run <file> [args...]`)
- Scheduler stress tests (`stress [full]`) and a clean-build workflow (`make check-clean`)
- GitHub Actions CI (`.github/workflows/build.yml`): builds the `x86_64-elf` cross-compiler (cached), builds the kernel and disk image, then runs `make check-clean` and `make test-fat32`
- Syscall pointer validation (`usercopy`)
- Ring 3 `spawn` syscall (creates a child process in its own address space; child PID returned)
- `spawn` with arguments and environment (`argv[]`/`envp[]` user arrays, validated and copied per string)
- `waitpid` syscall (ring 3 can reap a specific child, or any child with PID 0, and read its exit code)
- ATA PIO driver
- VenomFS persistent filesystem (custom, not FAT) with multi-extent files and automatic formatting
- Read-only FAT32 driver and a host tool (`tools/mkfat32.py`) that builds the volume; host-side tests via `make test-fat32`
- **ELF64 loader** with hardened validation (`W^X`, bounds and overlap checks, user-space range checks) and NX applied to non-executable segments
- **PIE (position-independent) executables**: `ET_DYN` static PIEs are loaded at a fixed 32 GiB base by adding one relocation delta to every `PT_LOAD` segment and the entry point; all bounds/overlap/entry checks run on the post-relocation addresses; metadata `PT_PHDR`/`PT_DYNAMIC` headers are skipped; `PT_INTERP` (genuine dynamic linking) is still rejected
- **Host-side tool to stage programs on the disk image**: `tools/mkvenomfs.py` (run via `make install-programs`) adds or replaces files in the VenomFS area of a built image, mirroring the kernel's on-disk format and allocation policy; host-side test `make test-mkvenomfs`, QEMU end-to-end test `tests/ring3_hosttool_test.py`
- **Framebuffer (Stage 12)**: Stage 2 probes VBE for a 1024×768×32 linear-framebuffer mode without switching the display (the VGA text console stays active), the kernel maps the 3 MiB frame at a kernel-only high-half window (`fb::init()`, boot self-test), fills it with a known background color and draws a smoke screen with an 8×8 bitmap font (`kernel/fb_font.cpp`); ring 3 drawing syscalls `put_pixel`, `fill_rect`, `blit`, `draw_text` (28–31) validate user pointers with `usercopy` and clamp to the screen while leaving the legacy VGA text/font rows 0–63 (first 256 KiB of VRAM) reserved; tests `tests/fb_boot_test.py` and `tests/ring3_fb_test.py`
- **Mouse (Stage 13)**: PS/2 mouse on IRQ 12 (`kernel/mouse.cpp`): stream-mode deltas from the i8042 port 2, absolute cursor position clamped to the safe framebuffer area, and a small white triangle cursor painted by the timer ISR (remembered-background restore so it can move without artifacts); ring 3 syscalls `mouse_get`/`mouse_cursor` (32–33) with user pointer validation; test `tests/ring3_mouse_test.py`
- **Graphics mode (Stage 14.1)**: `gfx` shell command switches the display from VGA text to VBE 1024×768×32 graphics via the Bochs/QEMU VBE DISPI ports (`0x1CE`/`0x1CF`), lifting the rows 0–63 VGA text/font reservation (`fb::safe_first_row()`) and drawing a full-screen welcome screen; if DISPI is unavailable the display stays in VGA text mode with a fallback message. `tests/fb_graphics_test.py` verifies the switch (`screendump` changes from 720×400 to 1024×768 plus pixel checks) and the fallback path (`-vga cirrus`)
- **Framebuffer improvements (Stage 14.2)**: 3 MiB off-screen back buffer allocated from PMM frames and mapped into a kernel-only high-half window; drawing renders off-screen and reaches the display only via `fb::present()`/`present_rect()` (partial rect flushes for drawing syscalls and the 6×6 mouse cursor), with automatic direct-hardware fallback on allocation failure; new Bresenham `draw_line` and outline `draw_rect` primitives; `fbtest` shell command runs the staging self-test and draws a line/rect demo; `tests/fb_doublebuffer_test.py` validates the staging invariant and exact pixels via `pmemsave`
- **Mouse events (Stage 14.3)**: PS/2 IRQ 12 enqueues `EVENT_MOVE` / `EVENT_BUTTON_DOWN` / `EVENT_BUTTON_UP` into a 64-entry ring buffer; `handle_irq()` assembles 3-byte packets across interrupts and decodes 9-bit deltas; new `mouse_poll` syscall (34) dequeues a 20-byte `mouse::Event` (validated user pointer, returns 1/0/-1); standard i8042 port-2 initialization sequence (config IRQ bit + mouse `0xF6`/`0xF4` with ACK, stale-byte drain); PIC masks fixed (`0xF8`/`0xEF`) so master IRQ2 cascade and IRQ12 actually reach the CPU; old `mouse_get`/`mouse_cursor` kept; `tests/ring3_mouse_event_test.py` drives QEMU HMP `mouse_move`/`mouse_button` and checks the syscall end to end
- **Window management (Stage 14.4)**: `kernel/window.*` keeps a fixed pool of 8 windows (ids 1–8, BSS) with x/y/w/h and one active id; new syscalls `win_create` (35), `win_move` (36), `win_close` (37), `win_active` (38), `win_get_active` (39) and `win_info` (40); geometry validation, position clamping to the 1024×768 screen, automatic activation of new windows, highest-remaining-id fallback when the active window closes, validated 24-byte `window::Info` copy via `usercopy`; `tests/ring3_window_test.py` exercises all six syscalls end to end
- **Window compositor (Stage 14.5)**: `window::compose()` renders the desktop and all windows in VBE graphics mode; inactive windows in ascending id order, active window last (focus = Z-order top); 1px borders, 16px title bars (`Window N`), distinct active/inactive colors; recomposition on `create`/`move`/`close`/`active` and on the `gfx` command; mouse cursor rescheduled after present; `tests/window_compositor_test.py` checks initial scene and live recomposition via framebuffer pixels
- **GUI toolkit (Stage 15)**: `kernel/widget.*` adds a fixed 16-widget pool (ids 1–16) attached to windows in client-relative coordinates; label and button creation/update/close through syscalls 41–43 (`widget_create` with a 48-byte `widget::Spec`, `widget_set_text`, `widget_close`), compositor-integrated drawing and live recomposition; syscall 44 (`gui_poll`) drains `mouse::poll_event()`, resolves the topmost window (active first), tracks button pressed state and returns 20-byte click events (`widget::Event`) when the same widget is under the pointer at release; window/widget close clears pending press state; `tests/ring3_widget_test.py` covers creation/validation/rendering/live updates and `tests/ring3_gui_event_test.py` covers overlapping-window click targeting and pressed/unpressed feedback
- **First GUI app (Stage 16)**: `kernel/gui_app.asm` is built into a stripped static PIE (`build/gui.elf`, no relocations) and embedded via `kernel/gui_app_blob.asm`; the kernel seeds it into VenomFS as `gui.elf` at boot. The app creates a 400×220 window with two labels and `Click me`/`Quit` buttons, loops on `gui_poll` (44), increments a stack-based counter (0–99) and updates the label live through `widget_set_text` (42), and closes the window plus exits on `Quit`; it uses only stack state (no `.data`/`.bss`) so the embedded ELF fits the kernel budget. `tests/gui_app_test.py` boots QEMU, runs `run gui.elf` then `gfx`, checks rendering, clicks `Click me` twice verifying pressed feedback and live label changes via framebuffer pixels, and clicks `Quit` verifying the window closes
- **Desktop startup (Stage 17.1)**: a `boot.cfg` file on VenomFS selects the boot mode (`gui` selects GUI mode, anything else or a missing file keeps the default CLI mode). In GUI mode the kernel requires the mapped framebuffer and `gui.elf`, switches the display to VBE 1024A-768A-32 via `fb::enter_graphics_mode()` and launches `gui.elf` via `process::run()`; any failure keeps the VGA text console active (CLI fallback). `kernel/desktop.cpp` implements the mode check and startup, and `tests/desktop_startup_test.py` covers default CLI boot, CLI persistence, automatic GUI boot with interactive `gui.elf`, and the cirrus (`-vga cirrus`) graphics-failure fallback.
- **Desktop Shell (Stage 17.2)**: a standalone ring 3 user-mode application (`kernel/desktop.asm`, built into a stripped static PIE `build/desktop.elf` and embedded via `kernel/desktop_blob.asm`) that the kernel seeds into VenomFS as `desktop.elf` at boot. The `desktop` token in `boot.cfg` triggers it: the kernel enters graphics mode and launches `desktop.elf` with `process::run()`, exactly as it does for `gui.elf`. The shell uses only the Stage 14/15 GUI syscalls: it paints the desktop background via the compositor fill, opens a thin bottom taskbar window (a `VenomOS` label and a `Launcher` button), and `Launcher` opens a launcher window with buttons for the apps the shell knows about (`gui.elf`, `hello.elf`, and a deliberate `missing.elf`). Clicking an app button spawns it with the `spawn` syscall (9); a failed spawn sets that button's caption to `Failed` and the shell keeps running. Window/widget state lives on the user stack only (no `.data`/`.bss`), keeping the embedded ELF small. `tests/desktop_shell_test.py` boots with `desktop`, verifies the taskbar and launcher render, that launching `gui.elf` shows it while the shell stays alive, that a failed `missing.elf` spawn reports `Failed` without killing the shell, and the cirrus graphics-failure fallback.
- **Window management (Stage 17.3)**: interactive window chrome in `kernel/window.cpp`, driven by the shared `gui_poll` event pump (`widget::poll`) from raw mouse events: every regular window draws a 12×12 close button (`X`, with pressed feedback) at the right end of its title bar, pressing a title bar starts a live drag that moves the window with clamping, and releasing on the close button closes the window. A new syscall `win_set_flags` (45, `FLAG_FIXED = 1`) disables both for fixed windows. The desktop shell marks its taskbar fixed (docked, no close button) and, while idle, checks `win_info` for its launcher window so a user-closed launcher can be reopened with `Launcher`. `tests/desktop_window_test.py` verifies the fixed taskbar, close-button rendering/pressed/close, live title-bar dragging, launcher reopen after close, and closing the spawned `gui.elf` window while the shell survives; `tests/ring3_window_test.py` covers syscall 45.
- Interactive shell, including `ps`, `wait`, `sleep`, `run`, `meminfo`, `memtest`
- Snake game (bonus)
- Boot-time self-tests (paging, usercopy, task lifecycle, synchronization primitives, ring 3, ELF loader, filesystem)

## In Progress

- None; the Stage 15–16 graphics roadmap is complete. Near-term candidates are dynamic linking support and VenomFS growth/directories.

## Planned

**Graphics and input**

- Further GUI toolkit/app work is not currently scheduled beyond Stage 17.3 (keyboard focus, per-window client buffers, more widget types).

**Processes and syscalls**

**Executables**

- Dynamic linking support (`PT_INTERP` / the `/lib/ld*` loader — no ELF relocations are processed; only static PIEs execute)

**Storage**

- Directories and chained (non-contiguous) block allocation in VenomFS
- FAT32: long file names, write support, and running programs from it

**Memory**

- Manage more than the first 1 GiB of RAM

**Hardware**

- APIC and SMP
- Networking

## Known Limitations

See [README.md](../README.md#known-limitations) for the full, categorized list.

## Active Issues

Open items are tracked in the GitHub issue tracker. The planned items above that are not obviously covered by an existing issue are good candidates to file.
