# VenomOS Architecture

This document describes VenomOS as it is implemented today. For the story of how each piece was built, including bugs found along the way, see [STEP-BY-STEP.md](STEP-BY-STEP.md). For what is not done yet, see [ROADMAP.md](ROADMAP.md).

## Overview

```
BIOS
 │
 ▼
Stage 1 ──► Stage 2 ──► Protected Mode ──► Long Mode
                                              │
                                              ▼
                                        kernel_main()
                                              │
   ┌─────────────┬──────────────┬─────────────┼───────────────┬──────────────┐
   ▼             ▼              ▼             ▼               ▼              ▼
 Drivers      Interrupts      Memory      Tasks and       Storage and     Shell and
 (VGA, PS/2)  (IDT, PIC,      (PMM,       processes       executables     applications
              syscalls)       paging,     (scheduler,     (ATA, VenomFS,  (shell, Snake,
                              heap)       ring 3)         ELF loader)     demo programs)
```

## 1. Boot

| Step | Where | What happens |
|------|-------|--------------|
| 1 | `boot/stage1.asm` | BIOS loads the 512-byte boot sector to `0x7C00`. It sets up segments and a stack, loads Stage 2 from disk, and jumps to it, passing the boot drive in `DL`. |
| 2 | `boot/stage2.asm` | Loads the kernel from disk into a temporary buffer. |
| 3 | `boot/cpu_check.asm` | Checks that the CPU supports CPUID and Long Mode. |
| 4 | `boot/mmap.asm` | Reads the physical memory map with BIOS `INT 15h, EAX=0xE820`. The entry count is stored at `0x8FF8` and the entries at `0x9000` for the kernel's PMM. |
| 5 | `boot/vesa.asm` | Probes VBE (`INT 10h` `4F00`/`4F01`) for a 1024×768×32 linear-framebuffer mode and writes an 18-byte record at `0x8F00` (magic `'VFB1'`, physical address, width, height, pitch, bpp, ok flag, mode number). It does **not** call `4F02`: the display stays in VGA text mode so the text console keeps working; the kernel switches modes later via the VBE DISPI ports. Missing/incompatible VBE simply leaves the ok flag clear. |
| 6 | `boot/a20.asm`, `boot/gdt.asm` | Enables A20 and loads the GDT: 32-bit code and data, 64-bit ring 0 code, ring 3 code and data (selectors `0x23` and `0x2B` with RPL 3), and a 16-byte TSS descriptor. |
| 7 | `boot/stage2.asm` | Switches to Protected Mode and copies the kernel to `0x100000`. Builds identity-mapped page tables for the first 1 GiB using 2 MiB pages. Enables PAE, sets `EFER.LME` and `EFER.NXE`, enables paging, and far-jumps into 64-bit code. |
| 8 | `boot/stage2.asm` | Exports the TSS address, its GDT descriptor address and the TSS selector to a fixed location so the kernel can finish TSS setup at runtime. |
| 9 | `kernel/kernel_entry.asm` | Jumps to `kernel_main()`. |

The disk image is `stage1` (512 bytes) + `stage2` (exactly 3072 bytes) + the kernel padded to a fixed budget of 240 sectors (120 KiB), then extended to 16 MiB; a 34 MiB FAT32 volume (built by `tools/mkfat32.py`) follows at sector 32768. The `Makefile` fails the build if any of these sizes is exceeded.

### `kernel_main()` sequence

1. Initialize VGA, keyboard and interrupts; enable interrupts; keep the real boot log visible for a few seconds.
2. `pmm::init()`, kernel W^X protection and the paging self-test, then `fb::init()` maps the linear framebuffer from the `0x8F00` record, fills it with the background color, self-tests read-back and draws a smoke screen with the 8×8 bitmap font.
3. Self-test for syscall pointer validation, `heap::init()`, `task::init()`, then self-tests for the syscall table, task lifecycle, synchronization primitives and ring 3 stack selection.
4. `ata::init()`. If a drive is found, `fs::init()` mounts (or formats) VenomFS, `hello.elf`, `hellopie.elf` and the Stage 16 `gui.elf` are written to it, and the ELF loader and filesystem error-handling self-tests run.
5. `desktop::startup()` reads the VenomFS `boot.cfg` file (default mode is CLI; the token `gui` selects GUI mode, the token `desktop` selects the Stage 17.2 Desktop Shell). In either graphical mode it requires the mapped framebuffer and the seeded app (`gui.elf` or `desktop.elf`), switches the display to VBE 1024×768×32 via `fb::enter_graphics_mode()`, and launches the app with `process::run()`; any failure (no framebuffer, app missing, DISPI unavailable, launch failure) prints a message and keeps the VGA text console active, so the CLI fallback always remains available.
6. `shell::init()`, then the main loop (`hlt`, poll keyboard, `shell::tick()`, feed characters to the shell unless a ring 3 task is blocked reading the console).

## 2. Interrupts and Exceptions (`kernel/interrupts.*`)

- 256 IDT gates, all pointing at assembly stubs (`interrupts.asm`) that build an `InterruptFrame` and call `interrupt_dispatch()`.
- The 8259 PIC is remapped to vectors 32-47. IRQ0 (timer), IRQ1 (keyboard) and IRQ12 (PS/2 mouse, via the i8042 port 2 IRQ) are unmasked; the main loop also polls the keyboard. The timer runs at the default PIT rate (about 18.2 ticks per second) and drives the scheduler plus the mouse cursor repaint. The ATA driver is polled and uses no IRQ.
- Vector `0x80` is a DPL 3 gate used for system calls.
- A `#GP` or page fault raised from ring 3 is reported, and the offending task is terminated with exit code `-1`. A page fault on a registered stack guard page is reported as a stack overflow. Any other CPU exception raised from ring 3 also terminates only that task. NMI, double fault, machine check and every exception raised in ring 0 halt the machine.

## 3. Memory

### Physical memory (`kernel/pmm.*`)

A bitmap allocator over 4 KiB frames. It is initialized from the `E820` map, reserves low memory and the kernel image, and manages only the first 1 GiB (`MANAGED_LIMIT = 0x40000000`). API: `alloc_frame()`, `free_frame()`, and total / used / free counters (shown by `meminfo`).

### Virtual memory (`kernel/paging.*`)

- The boot page tables identity-map the first 1 GiB with 2 MiB pages. Kernel code, data, stacks, heap, page tables and device memory live there and stay reachable from every address space.
- `map_page`, `unmap_page` and `protect_page` operate on the current address space. `map_page_in(pml4, ...)` maps into any PML4. Flags: `PRESENT`, `WRITABLE`, `USER`, `NX`, and a software `OWNED` bit (bit 9) marking frames that belong to the address space and are freed with it. Mapping a 4 KiB page inside a range covered by a huge page is refused.
- **Per-process address spaces**: `create_address_space()` allocates a fresh PML4 and PDPT. PDPT slot 0 shares the kernel's identity-map page directory, and PML4 entries 256..511 are copied from the kernel PML4 so every process can reach kernel high-half mappings (including the framebuffer window); every other slot starts empty and holds process-private mappings. `destroy_address_space()` frees every private frame and never touches the shared kernel mapping.
- **Framebuffer (`kernel/fb.*`, `kernel/fb_font.*`)**: `fb::init()` reads the Stage 2 VBE probe record at `0x8F00`, maps the frame (`pitch * height`, 3 MiB for 1024×768×32) into a kernel-only virtual window at `0xFFFF800000000000` with `PAGE_PRESENT | PAGE_WRITABLE | PAGE_NX` (user code can never map it), fills it with `0x00102040` and draws a bitmap-font smoke screen. Because the display boots in VGA text mode, legacy VGA uses the first 256 KiB of VRAM: the 80×25 text buffer at `0xB8000` at the start and the eight 32 KiB font-bank slots in planar plane 2 that QEMU reads to render glyphs. At the 4096-byte pitch that spans framebuffer rows 0–63; `SAFE_FIRST_ROW = 64` reserves those rows (writes to `y < 64` are ignored/rejected) while the display is in text mode (`fb::safe_first_row()`). `fb::enter_graphics_mode()` (Stage 14.1, called by the `gfx` shell command) switches to VBE 1024×768×32 graphics through the Bochs/QEMU VBE DISPI ports (`0x1CE` index / `0x1CF` data): it validates the DISPI ID (`0xB0C0` family), programs XRES/YRES/BPP/VIRT_WIDTH, enables graphics + linear framebuffer (`0x41`), verifies the read-back, then sets `g_graphics` and lowers `g_safe_first_row` to 0 so the whole frame is drawable. Any failure (no DISPI, rejected mode) disables the VBE enable bit and leaves the display in VGA text mode with the rows 0–63 reservation intact. While `fb::graphics_mode()` is true, `vga` console writes (`clear`/`put_char`/`put_char_at`) are suppressed so hidden legacy text VRAM cannot corrupt the linear frame; the mouse position clamp follows `fb::safe_first_row()`. `fb::draw_text` renders printable ASCII 0x20..0x7E from the 95×8-byte `FONT8X8` table (8×8 cell, `\n` supported). Stage 14.2 adds a 3 MiB off-screen back buffer allocated as PMM frames and mapped page-by-page at `0xFFFF800000400000` (same kernel-only `PAGE_PRESENT | PAGE_WRITABLE | PAGE_NX` flags); all drawing (`put_pixel`, `fill_rect`, `draw_line` Bresenham, `draw_rect` outline, `draw_text`) targets the back buffer and only `present()` / `present_rect()` copy pixels (clamped to `safe_first_row..height`) into the hardware frame. If the back-buffer allocation fails the kernel stays in direct-to-hardware mode and `present*` are no-ops. Drawing syscalls flush their own dirty rectangle; the mouse cursor flushes only its 6×6 old/new rectangles. `tests/fb_doublebuffer_test.py` checks the staging invariant (`fbtest` self-test) and exact line/rect pixels via `pmemsave`.

### Kernel heap (`kernel/heap.*`)

`kmalloc` / `kfree` over a free list with 16-byte alignment, block splitting, and merging of adjacent free blocks. The heap grows by taking frames from the PMM. Blocks carry magic values so double frees and corrupted headers are detected and reported.

## 4. Tasks, Processes and Scheduling (`kernel/task.*`, `kernel/scheduler.*`)

Every task is a `task::Task` control block with a PID (index plus generation, so stale PIDs are detected), parent PID, child links, exit code, saved `rsp`, a 16 KiB kernel stack, a `cr3`, and the user entry point and stack top for processes.

```
NEW -> READY -> RUNNING -> { BLOCKED | SLEEPING } -> READY -> ...
                    │
                    ▼
              ZOMBIE -> DEAD   (straight to DEAD if orphaned)
```

- **Table**: 128 task slots, plus a permanent idle task (`sti; hlt`) that runs when nothing else is ready.
- **Scheduler**: the timer interrupt calls `scheduler::tick()`, which wakes sleeping tasks whose time has come and performs a priority-band round-robin switch every 5 ticks. `yield()` reschedules immediately. Every task carries a 0..15 priority (0 = normal, higher runs first); a running task is never preempted by lower-priority Ready tasks, and within a band the switch is round-robin, so no band member starves. On top of that, scheduling uses each Ready task's *effective* priority: its base plus one step per 10 ticks it has spent Ready and unrun (up to +8 steps, capped at 15 — "aging"), so a low-priority Ready task eventually reaches the top band and is guaranteed to run. The counter is dropped whenever the task runs, blocks, or sleeps (`getprio`/`setprio` still read and write the base), and the always-Ready `idle` task is exempt from aging so it can never age into the top band.
- **Address spaces**: `create()` makes a kernel thread (`cr3 = 0`, shares the kernel address space). `create_process()` takes a private PML4. `switch_to()` reloads `CR3` only when the incoming task's address space differs from the one loaded.
- **Kernel stack on ring 3 entry**: on each switch to a task that has a kernel stack, `TSS.RSP0` is set to the top of that task's own stack.
- **Lifecycle**: `block_current()` / `unblock()`, `sleep_current()`, `exit_current()`, `wait_for_child()` (any child) and `wait_for_child_pid()` (one specific child). On exit a task frees its stack and private address space; if its parent is alive it becomes a Zombie until the parent reaps it, otherwise it goes straight to Dead.

### Synchronization (`kernel/sync.*`)

- `sync::Mutex`: FIFO waiter queue, recursive `lock()` / `unlock()` via an owner PID plus a depth counter. `unlock()` at depth 1 hands ownership to the oldest live waiter and wakes it, or marks the mutex free. Waiter nodes are small heap-allocated entries; a woken waiter frees its own node after observing the grant flag. `try_lock()` acquires without blocking (including recursively for the current owner); `lock_timeout(ticks)` blocks until acquired or until the deadline set in the task's `wait_deadline` expires, then removes its waiter node and returns false.
- `sync::Semaphore`: counting permits plus a FIFO waiter queue. `take()` consumes a banked permit or blocks; `release()` grants directly to the oldest waiter when one is blocked, otherwise increments `count`. `try_take()` and `take_timeout(ticks)` mirror the mutex non-blocking and timed variants.
- `sync::Condvar`: FIFO waiter queue. `wait(mutex, timeout_ticks)` requires the caller to own `mutex`, enqueues before releasing every recursion level (`unlock()` per depth), blocks with `wait_deadline` for timed waits (`~0ull` waits forever, `0` times out immediately), then reacquires the saved depth and returns `true` when signalled or `false` on timeout. `signal()` wakes the oldest live waiter; `broadcast()` wakes all of them.
- `sync::RwLock`: writer-preferring reader/writer lock with recursive readers and one recursive writer. Each task keeps per-lock reader nodes with a count; a queued writer blocks new readers, while a task that is writing cannot take a read lock and a reader cannot upgrade to a writer (`-1` in ring 3). `read_lock()`/`write_lock()` accept timeout ticks (`0` = try, `~0ull` = forever) and report `true` when acquired, `false` on timeout; unlocking releases one hold. Waiters are FIFO heap nodes; a granted reader's queued node becomes its active reader entry (`count = 1`), and `holds_read(pid)` reports active readers.
- All primitives keep interrupts disabled around their state transitions and use the scheduler (`Blocked` + `scheduler::reschedule()`, `unblock()`); a spurious wake just re-checks state and blocks again without double-queuing. The scheduler's per-tick `wake_timed_tasks()` promotes sleeping tasks at `wake_tick` and blocked tasks whose `wait_deadline` is nonzero and reached.
- `task::exit_current()` calls `sync::task_exited(self)` with interrupts still off: any mutex or rwlock write hold owned by the dying task is handed to its oldest live waiter (or marked free if none), the dead PID's active reader holds are dropped from every rwlock and stale waiter nodes are removed, and stale waiter nodes are dropped from every tracked primitive (mutex, semaphore, condvar, rwlock). Live primitives register in a fixed 32-entry registry with a kind tag so this scan is bounded.
- `sync::self_test()` runs at boot and from the shell's `sync` command: recursive depth, a contended counter, FIFO hand-off order, zero-count semaphore hand-off, dead-owner hand-off, try-lock/try-take with contended failures, timed mutex lock timeout and success, timed semaphore take timeout and success, condition variable timed wait/signal/broadcast with recursive depth restoration, read/write lock recursion, concurrent readers, writer preference, writer timeout/acquire and dead-writer hand-off, and a heap reclamation check.
- Ring 3 reaches these primitives through `kernel/syncobj.*`: a global pool of 16 objects (placed into fixed slots with placement new and reference counted) and a per-process table of 8 handles. A handle is the slot index `0-7`; `spawn` children inherit the parent's handle slots and each adds a reference. `sync_close` or process exit releases the caller's references and destroys an object when its last reference is gone. Condvar handles accept `wait` (which also type-checks and ownership-checks the mutex handle) and `signal`/`broadcast`; rwlock handles (`TYPE_RWLOCK = 4`) accept readlock/writelock/readunlock/writeunlock, with read/write locks reporting `1` acquired, `0` timed out, or `-1` error (a writer taking a read lock or a reader upgrading to a writer fails with `-1`).

## 5. User Mode and System Calls (`kernel/ring3.*`, `kernel/usercopy.*`)

- Ring 3 uses selectors `0x23` (code) and `0x2B` (data). `ring3::enter(entry, stack_top)` builds an `IRETQ` frame and drops to CPL 3.
- **Calling convention**: `int 0x80`, syscall number in `rax`, arguments in `rdi`, `rsi` and `rdx` (the drawing calls also use `r10` and `r8`), result in `rax` (`-1` on error).

| Number | Name | Behavior |
|--------|------|----------|
| 0 | `SYS_EXIT` | `rdi` = exit code; terminates the process |
| 1 | `SYS_WRITE` | `rdi` = pointer, `rsi` = length (max 1 MiB); copies from user memory in 256-byte chunks and prints; returns bytes written or `-1` |
| 2 | `SYS_SLEEP` | `rdi` = ticks; sleeps the caller; returns `0` |
| 3 | `SYS_GETPID` | returns the caller's PID |
| 4 | `SYS_GETPPID` | returns the caller's parent PID |
| 5 | `SYS_UPTIME` | returns timer ticks since boot |
| 6 | `SYS_READ` | `rdi` = fd, `rsi` = buffer, `rdx` = length (max 256); fd 0 is the console and blocks until a key arrives (unless length is 0); file descriptors read sequentially from their offset. Returns bytes read, `0` at EOF, or `-1` |
| 7 | `SYS_FILESIZE` | `rdi` = path; returns the size in bytes or `-1` |
| 8 | `SYS_READFILE` | `rdi` = path, `rsi` = buffer, `rdx` = length (max 4096); returns bytes copied or `-1` |
| 9 | `SYS_SPAWN` | `rdi` = path, `rsi` = `argv[]`, `rdx` = `envp[]`; starts the ELF as a child of the caller. Each array is a user pointer to a NULL-terminated array of C strings (at most 16 arguments / 8 environment strings, 31 characters each); `0` means none, and `argv[0]` defaults to `path` when `argc` is 0. Returns the child PID or `-1` |
| 10 | `SYS_WAITPID` | `rdi` = child PID (0 = any child), `rsi` = `int*` exit-code out parameter (0 = none); blocks until the child is a zombie, reaps it, writes its exit code, and returns the reaped PID or `-1`. A PID that is not the caller's child fails immediately |
| 11 | `SYS_OPEN` | `rdi` = path, `rsi` = flags (must be 0 for read-only); opens an existing file in the lowest free descriptor from 3 to 7 and returns it, or `-1` |
| 12 | `SYS_CLOSE` | `rdi` = fd; closes a descriptor from `SYS_OPEN` and returns `0`, or `-1`. Descriptors 0-2 cannot be closed |
| 13 | `SYS_SYNC_CREATE` | `rdi` = type (`1` mutex, `2` semaphore, `3` condvar, `4` rwlock), `rsi` = initial semaphore count; returns the handle `0-7` or `-1`. Rejects other types and semaphore counts over 1,000,000 |
| 14 | `SYS_SYNC_LOCK` | `rdi` = mutex handle, `rsi` = timeout ticks (`0` = try-lock, `~0ull` = wait forever); returns `1` acquired, `0` busy/timed out, or `-1` error |
| 15 | `SYS_SYNC_UNLOCK` | `rdi` = mutex handle; returns `0` or `-1` (the caller must own the mutex) |
| 16 | `SYS_SYNC_TAKE` | `rdi` = semaphore handle, `rsi` = timeout ticks (`0` = try-take, `~0ull` = wait forever); returns `1` acquired, `0` timed out, or `-1` error |
| 17 | `SYS_SYNC_RELEASE` | `rdi` = semaphore handle; returns `0` or `-1` |
| 18 | `SYS_SYNC_CLOSE` | `rdi` = handle; drops the caller's reference and returns `0` or `-1` |
| 19 | `SYS_SYNC_WAIT` | `rdi` = condvar handle, `rsi` = mutex handle, `rdx` = timeout ticks (`0` = immediate, `~0ull` = forever); releases all recursion levels of the caller-owned mutex, waits, and restores that depth. Returns `1` signalled, `0` timed out, or `-1` error |
| 20 | `SYS_SYNC_SIGNAL` | `rdi` = condvar handle; wakes the oldest waiter and returns `0` or `-1` |
| 21 | `SYS_SYNC_BROADCAST` | `rdi` = condvar handle; wakes every waiter and returns `0` or `-1` |
| 22 | `SYS_SYNC_READLOCK` | `rdi` = rwlock handle, `rsi` = timeout ticks (`0` = try, `~0ull` = forever); returns `1` acquired, `0` timed out, or `-1` error (a writer cannot take a read lock) |
| 23 | `SYS_SYNC_WRITELOCK` | `rdi` = rwlock handle, `rsi` = timeout ticks (`0` = try, `~0ull` = forever); returns `1` acquired, `0` timed out, or `-1` error (a reader cannot upgrade) |
| 24 | `SYS_SYNC_READUNLOCK` | `rdi` = rwlock handle; releases one read hold and returns `0`, or `-1` if the caller held none |
| 25 | `SYS_SYNC_WRITEUNLOCK` | `rdi` = rwlock handle; releases one write hold and returns `0`, or `-1` if the caller is not the writer |
| 26 | `SYS_SETPRIO` | `rdi` = target PID (`0` = self), `rsi` = priority `0-15`; sets the task's scheduling priority and re-runs the scheduler selection immediately. Returns `0`, or `-1` for a stale or non-existent PID. Zombies and dead slots are rejected |
| 27 | `SYS_GETPRIO` | `rdi` = target PID (`0` = self); returns the task's current priority, or `-1` for a stale or non-existent PID |
| 28 | `SYS_PUT_PIXEL` | `rdi` = x, `rsi` = y, `rdx` = color (`0x00RRGGBB`); draws one pixel and returns `0`, or `-1` if out of bounds (`y < 64` is reserved for legacy VGA text/font memory) |
| 29 | `SYS_FILL_RECT` | `rdi` = x, `rsi` = y, `rdx` = w, `r10` = h, `r8` = color; fills a rectangle clamped to the screen and returns `0`, or `-1` on zero size/out-of-bounds position |
| 30 | `SYS_BLIT` | `rdi` = pixel buffer, `rsi` = src width, `rdx` = src height, `r10` = dst x, `r8` = dst y; validates the buffer with `usercopy`, copies row-major `0x00RRGGBB` pixels clipped to the screen, and returns `0` or `-1` |
| 31 | `SYS_DRAW_TEXT` | `rdi` = x, `rsi` = y, `rdx` = NUL-terminated string, `r10` = color; copies the string (max 256 chars) with `usercopy` and draws it with the 8×8 font (`\n` supported); returns `0` or `-1` |
| 35 | `SYS_WIN_CREATE` | `rdi` = x, `rsi` = y, `rdx` = w, `r10` = h; requires a ready framebuffer, `w`/`h` non-zero and within the screen, clamps x/y so the rectangle stays on screen, marks the new window active, and returns its id `1-8` or `-1` (pool full/invalid geometry) |
| 36 | `SYS_WIN_MOVE` | `rdi` = id, `rsi` = x, `rdx` = y; clamps to the screen and returns `0`, or `-1` for an unknown id |
| 37 | `SYS_WIN_CLOSE` | `rdi` = id; frees the slot and returns `0`, or `-1`; if it was active, the highest remaining id becomes active (or `0` if none) |
| 38 | `SYS_WIN_ACTIVE` | `rdi` = id; makes an existing window active and returns `0`, or `-1` for an unknown id |
| 39 | `SYS_WIN_GET_ACTIVE` | returns the active window id, or `0` when no window exists |
| 40 | `SYS_WIN_INFO` | `rdi` = id, `rsi` = user `window::Info*` (24 bytes); validates the destination with `usercopy`, fills `id`, `x`, `y` (`int32_t`), `w`, `h`, `active` (`uint32_t`, `active` is `1` for the active window), and returns `0` or `-1` (unknown id/bad pointer) |
| 41 | `SYS_WIDGET_CREATE` | `rdi` = user `widget::Spec*` (48 bytes); validates the spec with `usercopy`, checks the window exists and the widget is at least 8×8 and fits entirely inside its client area, and returns the new id `1-16` or `-1` (bad pointer/spec, full pool) |
| 42 | `SYS_WIDGET_SET_TEXT` | `rdi` = widget id, `rsi` = user NUL-terminated string; copies up to 23 characters with `usercopy`, recomposes, and returns `0` or `-1` (unknown id, bad/unterminated string) |
| 43 | `SYS_WIDGET_CLOSE` | `rdi` = widget id; frees the slot (clearing any pressed state) and recomposes, returning `0`, or `-1` for an unknown id |
| 44 | `SYS_GUI_POLL` | `rdi` = user `widget::Event*` (20 bytes); validates the destination, drains queued mouse events to update hover/pressed state and focus, drives interactive window chrome (title-bar dragging and close button), copies the next completed left-button click event and returns `1`, `0` when no click occurred, or `-1` on a bad pointer |
| 45 | `SYS_WIN_SET_FLAGS` | `rdi` = id, `rsi` = flags; returns `0`, or `-1` for an unknown id. Bit 0 (`FLAG_FIXED = 1`) marks the window fixed (no title-bar dragging and no close button); the window is recomposed |

Unknown numbers return `-1`.

- **Framebuffer syscalls**: syscalls 28–31 are the only path by which user programs can affect the frame; user code passes coordinates, colors and (for `blit`/`draw_text`) user buffers, never frame addresses. The kernel validates every buffer page with `usercopy` and clamps rectangles/blits to `width × height`; rows 0–63 stay reserved for legacy VGA text/font memory while the display is in text mode. The boot syscall self-test rejects an out-of-bounds pixel, a zero-sized rectangle, a kernel-space blit buffer and a kernel-space text string.
- **Mouse events**: IRQ 12 appends a 20-byte `mouse::Event` (`type`, `button`, `buttons`, `reserved`, `x`, `y`, `dx`, `dy`) to a 64-entry ring buffer; `SYS_MOUSE_POLL` (34) validates the user destination with `usercopy`, dequeues at most one event inside a CLI/STI critical section, and returns `1` (event copied), `0` (empty) or `-1` (bad pointer or no mouse). `SYS_MOUSE_GET`/`SYS_MOUSE_CURSOR` (32/33) remain unchanged, and the queue drops the newest event when full.
- **Window management (Stage 14.4)**: `kernel/window.*` owns a fixed BSS pool of 8 `Slot`s (id `1..8`, id `0` = no window) storing `x`, `y`, `w`, `h` (a zero width marks a free slot), plus the active id. `create()` rejects a non-ready framebuffer or zero/oversized geometry and clamps the position into `0..width-w` / `0..height-h`; new windows become active automatically. `close()` frees the slot and, when the active window closes, selects the highest remaining id (or `0`). `info()` fills the fixed 24-byte `window::Info` ABI struct. The shell has no window command; ring 3 programs use syscalls 35–40 (plus `win_set_flags`, 45, in Stage 17.3).
- **Window compositor (Stage 14.5)**: `window::compose()` is a no-op unless the framebuffer is ready and in VBE graphics mode. It fills the desktop with `0x00102040`, draws inactive windows in ascending id order, then draws the active window last (focus is the top of the Z-order), and calls `fb::present()`. Each window is filled with its body color, has a 1px border and a clipped 16px title bar labeled `Window N` when the window is large enough (`w >= 74`, `h >= 10`), using distinct active/inactive border, title, body and text colors. Successful `create`/`move`/`close`/`set_active` calls recompose; the `gfx` shell command calls `compose()` when any window exists (otherwise the welcome screen remains). After presenting, the compositor marks the mouse state dirty via `mouse::mode_changed()` so the timer ISR repaints the cursor above the new frame. This stage draws decorations only; per-window client drawing buffers are deferred.
- **GUI toolkit (Stage 15)**: `kernel/widget.*` owns a fixed BSS pool of 16 `Slot`s (ids `1..16`, id `0` = none) storing owner window id, client-relative `x`/`y`, type (`1` label, `2` button), `w`/`h`, pressed flag and a 24-byte NUL-terminated caption. `create()` validates the owner window through `window::client_rect()` (inside the 1px border, below the 16px title bar), requires both dimensions at least 8 and containment in the client area, and recomposes. `window::draw_window()` calls `widget::draw()` with the client origin; labels draw clipped transparent text in the window text color, buttons fill `0x003A6EA5` (pressed `0x001B3A5C`), outline `0x00D0D7DE` and draw a 4px-inset white caption. Closing a window (`window::close()`) calls `widget::close_window()` to free its widgets and clear pressed state. `poll()` drains `mouse::poll_event()`: on left-button down it picks the topmost window at the pointer (active window first, otherwise highest id), activates it if needed, marks the button under the pointer pressed and recomposes; on left-button up it clears the pressed flag, emits a `widget::Event` (`type=1`, widget/window id, screen x/y) only when the same topmost window still has that button under the pointer, and recomposes. There is no keyboard focus or per-widget drawing callback yet.
- **First GUI app (Stage 16)**: `kernel/gui_app.asm` is a hand-written ring 3 program linked as a stripped static PIE (`build/gui.elf`, no relocations) and embedded into the kernel via `kernel/gui_app_blob.asm`. At boot the kernel seeds it into VenomFS as `gui.elf`. Run with `run gui.elf` and switch with `gfx` (the program starts before graphics mode and its window is composed when `gfx` runs). The app creates a 400×220 window at (100,100) with two labels (`Stage 16 GUI`, `Clicks: 0`) and two buttons (`Click me`, `Quit`), then loops on `gui_poll` (44) with `sleep` while idle. Clicking `Click me` increments a stack counter (0–99), formats it into a stack buffer, calls `widget_set_text` (42) and recomposes live; clicking `Quit` closes the window with `win_close` (37) and exits. All mutable state lives on the user stack (no `.data`/`.bss` segments), keeping the embedded ELF small enough for the 240-sector kernel budget.
- **Window management (Stage 17.3)**: interactive chrome lives in `kernel/window.cpp` and is driven from the shared `widget::poll()` event pump (`SYS_GUI_POLL`, 44) so it works no matter which GUI task polls. Every regular window with a large enough title bar draws a 12×12 close button (`X`, with a pressed fill) at its right end. `chrome_down()` on a title bar (outside the close button) activates the window and starts a drag; `chrome_move()` moves it live with screen clamping; releasing over the same close box closes the window; a missing left-button release cancels the interaction. `win_set_flags` (45, `FLAG_FIXED = 1`) disables dragging and hides the close button for fixed windows (per-slot `flags`, reset on create/close). `window::topmost()` exposes hit-test ordering to `widget.cpp`. The desktop shell marks its taskbar fixed and, while idle, checks `win_info` for its launcher window so a user-closed launcher can be reopened. Closing a window frees its metadata and widgets but does not notify or terminate its owning process, and there is still no close event; per-window client drawing buffers remain deferred.

- **Blocking console input**: `SYS_READ(0, ...)` registers the task as a keyboard reader, blocks it in the scheduler, and is woken when a key is enqueued. The shell's input drain is suppressed while any ring 3 reader is registered, so keystrokes go to the waiting process.
- **Per-process file descriptors**: each task owns an 8-entry `fd::Entry` table (`kernel/fd.*`) initialized to fd 0 = console input and fd 1/2 = console output. `SYS_OPEN` stores a path and offset; `SYS_READ` on a file descriptor reads from that offset via `fs::read_at()` and advances it; `SYS_CLOSE` frees the slot. Children get a fresh table (no descriptor inheritance), and descriptors are read-only.
- **Ring 3 synchronization handles**: each task owns an 8-entry `sync_handles[]` table (`kernel/syncobj.*`); `SYS_SYNC_CREATE` allocates a global object slot and the lowest free handle slot. Mutex handles accept lock/unlock; semaphore handles accept take/release; condvar handles accept wait/signal/broadcast; rwlock handles accept readlock/writelock/readunlock/writeunlock; every operation type-checks the object. `SYS_SYNC_LOCK`/`SYS_SYNC_TAKE`/`SYS_SYNC_READLOCK`/`SYS_SYNC_WRITELOCK` accept `0` for a non-blocking try and `~0ull` for an indefinite block; `SYS_SYNC_WAIT` also requires the caller to own the mutex handle and returns `-1` otherwise. Handles survive across `spawn` at the same index, so parent and child coordinate through a shared mutex, semaphore, condition variable or read/write lock. The boot syscall self-test rejects an unknown object type, unknown lock/close handles, unknown condvar/rwlock handles, a condvar passed as the wait mutex, a writer taking a read lock and a reader upgrading to a writer, round-trips condvar and rwlock creation/signal/broadcast/read-write lock/unlock/close, and checks the priority path: self read of the default priority, a self set/get `15` round-trip, reset to `0`, and rejection of a stale PID by both `GETPRIO` and `SETPRIO`.
- **Pointer validation**: `usercopy::copy_from_user` / `copy_to_user` walk the current page tables and require every page in the range to be present and user-accessible (and writable for writes) before touching it. A boot self-test exercises the rejection paths.
- **Demos**: `usermode` runs a flat ring 3 program that prints via `SYS_WRITE` and then executes `cli` to trigger a real `#GP`. `stackoverflow` runs one that pushes onto its stack in an endless loop until it hits the unmapped guard page.

## 6. Storage

### ATA driver (`kernel/ata.*`)

Polling PIO driver for the primary channel's master drive. `init()` issues `IDENTIFY` to confirm a drive exists. 512-byte sectors, LBA addressing.

### VenomFS (`kernel/fs.*`)

A small custom filesystem: flat namespace, up to 64 files, 31-character names, and up to 4 extents (runs of consecutive sectors) per file.

| Region | LBA | Size | Contents |
|--------|-----|------|----------|
| Superblock | 256 | 1 sector | Magic `VNFS`, version 2, layout |
| File table | 257 | 9 sectors | 64 entries of 72 bytes (name, size, extent count, used flag, extents) |
| Free bitmap | 266 | 8 sectors | One bit per data sector |
| Data | 274 onward | to sector 32768 | File contents |

`fs::init()` formats the disk automatically if the superblock magic is missing. The API is `exists`, `file_size`, `read`, `read_at` (byte-offset read used by file descriptors), `write` (create or overwrite), `remove` and `entry_at`.

## 7. Executables and Processes (`kernel/elf.*`, `kernel/process.*`)

`process::run(filename)`:

1. Read the file from VenomFS (at most 64 KiB).
2. `elf::validate()` checks, among other things: ELF magic, 64-bit little-endian x86-64, `ET_EXEC` or static `ET_DYN` (PIE) only (`ET_REL` and any other kind are rejected), program header table bounds and size, at most 16 `PT_LOAD` segments, supported header types only (`PT_LOAD`, `PT_NULL`, `PT_GNU_STACK`, and for PIEs the informational metadata headers `PT_PHDR`/`PT_DYNAMIC` — never mapped or honoured; `PT_INTERP` is always rejected because it would require a dynamic linker), no segment that is both writable and executable, `p_memsz >= p_filesz`, no offset or address overflow, segments inside user space (at or above `0x40000000`, below the canonical limit), valid alignment, no overlapping segments, and an entry point inside a loaded segment. For PIEs every segment and the entry point are first shifted by the fixed load delta `PIE_BASE - USER_SPACE_MIN` (`0x800000000 - 0x400000 00`), and **all** of those address checks run on the post-relocation values, so a malicious PIE cannot escape user space or land inside kernel memory.
3. Create a new address space and map every `PT_LOAD` segment page by page at `p_vaddr + delta` (`delta` is `0` for `ET_EXEC`): frames are zero-filled, `p_filesz` bytes are copied in at their file offsets, the rest is `.bss`, and permissions come from `p_flags` (`USER` + `OWNED`, writable only if `PF_W`, `NX` unless `PF_X`).
4. Map a 16 KiB user stack at `0x7FFFF000`, with an unmapped guard page just below it at `0x7FFFE000`.
5. `task::create_process()` with the ELF's real `e_entry` (plus the same relocation delta for PIEs). When scheduled, the task sets up the TSS and enters ring 3.

Any failure frees what was allocated and reports a specific error message. `process::spawn(filename, argc, argv, envc, envp, &pid)` runs the same path silently for `SYS_SPAWN` and returns the child PID. The syscall layer first copies the user `argv[]`/`envp[]` arrays byte by byte into kernel heap buffers (each pointer validated, like `copy_user_path`), passes the copies to `spawn`, and frees them again on every path. Load buffers are allocated from the kernel heap per call, and interrupts stay off for the whole load, so a ring 3 `spawn` cannot interleave with the shell's `run` through shared static buffers or ATA I/O.

## 8. Drivers and Applications

| Component | Files | Notes |
|-----------|-------|-------|
| VGA text terminal | `vga.*` | 80x25, colors, scrolling, hardware cursor |
| PS/2 keyboard | `keyboard.*` | Scancode translation, shift, caps lock, extended scancodes, blocking reader registry |
| PS/2 mouse | `mouse.*` | standard i8042 port 2 setup (`0xA8`/config IRQ bit/mouse `0xF6`+`0xF4` with ACK); stream mode on IRQ 12 (PIC masks `0xF8`/`0xEF` unmask the cascade and IRQ12); 3-byte packets assembled across per-byte interrupts with 9-bit signed deltas; PS/2 Y deltas (positive = up) are negated to screen coordinates (positive = down) for both the clamped cursor position and `mouse::Event` `dx`/`dy`; absolute position (clamped to the safe framebuffer area), buttons, and a small triangle cursor painted by the timer ISR with remembered-background restore; IRQ 12 also pushes `EVENT_MOVE`/`EVENT_BUTTON_DOWN`/`EVENT_BUTTON_UP` records into a 64-entry ring buffer drained by `mouse_poll` (34) |
| Window manager | `window.*` | BSS pool of 8 windows (ids 1–8) with x, y, w, h, flags and active tracking; create/move/clamp/close/active/info API backing syscalls 35–40 and `win_set_flags` (45); Stage 14.5 compositor draws desktop, window borders/title bars, close buttons and stacks the active window last; calls `widget::draw()` for client widgets; Stage 17.3 interactive title-bar drag, close button and fixed windows |
| GUI toolkit | `widget.*` | BSS pool of 16 widgets (ids 1–16) attached to windows in client-relative coordinates; labels and buttons drawn by the compositor; Stage 15.2 event loop drains mouse events, updates focus/pressed state and emits click events through syscall 44; Stage 17.3 drives window chrome (drag/close) from the same pump |
| First GUI app | `gui_app.asm`, `gui_app_blob.asm` | Stripped static PIE embedded in the kernel and seeded as `gui.elf`; window with live counter label and `Click me`/`Quit` buttons driven by `gui_poll`, built by the Makefile into `build/gui.elf` |
| Desktop Shell | `desktop.asm`, `desktop_blob.asm` | Stage 17.2: stripped static PIE embedded in the kernel and seeded as `desktop.elf`; launched by the `desktop` boot.cfg token. Runs a thin taskbar window (`VenomOS` label + `Launcher` button) and a launcher window with app buttons; app clicks use the `spawn` syscall (failed spawns mark the button `Failed`). Window/widget state on the user stack only |
| Shell | `shell.*` | Command list in the [README](../README.md#shell-commands) |
| Snake | `snake.*` | Runs inside the shell using the keyboard and VGA drivers |

## 9. Source Map

| Area | Files |
|------|-------|
| Bootloader | `boot/*.asm` |
| Entry and sequence | `kernel/kernel_entry.asm`, `kernel/kernel.cpp` |
| Interrupts and syscalls | `kernel/interrupts.*` |
| Memory | `kernel/pmm.*`, `kernel/paging.*`, `kernel/heap.*` |
| Tasks and scheduling | `kernel/task.*`, `kernel/scheduler.*`, `kernel/task_switch.asm`, `kernel/sync.*`, `kernel/syncobj.*`, `kernel/fd.*` |
| User mode | `kernel/ring3.*`, `kernel/usercopy.*`, `kernel/user_program*.asm`, `kernel/stack_overflow_program*.asm` |
| Storage | `kernel/ata.*`, `kernel/fs.*` |
| Executables | `kernel/elf.*`, `kernel/process.*`, `kernel/demo_elf.asm`, `kernel/gui_app.asm`, `kernel/gui_app_blob.asm`, `kernel/desktop.asm`, `kernel/desktop_blob.asm`, `kernel/user_link.ld` |
| Drivers and apps | `kernel/vga.*`, `kernel/fb.*`, `kernel/fb_font.*`, `kernel/keyboard.*`, `kernel/mouse.*`, `kernel/window.*`, `kernel/widget.*`, `kernel/shell.*`, `kernel/snake.*` |
| Shared headers | `include/io.hpp`, `include/stdint.hpp`, `include/stddef.hpp`, `include/version.hpp` (single version string) |

## 10. Limitations

Summarized from the code; the full list lives in the [README](../README.md#known-limitations).

- Single core, priority-band round robin (0..15, all tasks default to 0). Mutexes, semaphores, condition variables and read/write locks support blocking, timed and non-blocking/notification operations as applicable and are exposed to ring 3 through per-process handles (16-object global pool, up to 8 handles per process, inherited by `spawn` children).
- Memory management covers the first 1 GiB of RAM only.
- Forty-five syscalls; ring 3 can start a child with `spawn` (arguments and environment included), reap one with `waitpid`, block on console input, open up to five read-only file descriptors per process, use mutex/semaphore/condvar/rwlock handles, draw to the framebuffer (`put_pixel`/`fill_rect`/`blit`/`draw_text`), read the PS/2 mouse state and show/hide the cursor (`mouse_get`/`mouse_cursor`), dequeue mouse movement/button events (`mouse_poll`), create/move/close/activate/query/flag and compose up to 8 windows (`win_create`/`win_move`/`win_close`/`win_active`/`win_get_active`/`win_info`/`win_set_flags` plus the graphics-mode compositor), and create/update/close up to 16 widgets with a left-button click event loop (`widget_create`/`widget_set_text`/`widget_close`/`gui_poll`). The shell's `wait` reaps any child.
- Static ELF64 only: `ET_EXEC` or relocational-free static `ET_DYN` (PIE, loaded at the fixed 32 GiB base). No ELF relocations are processed and there is no dynamic linker (`PT_INTERP` is rejected). 64 KiB maximum, fixed 16 KiB stack.
- VenomFS is flat, with 64 files and at most 4 extents per file, on a fixed 16 MiB area. The FAT32 volume after it is mounted read-only by `kernel/fat32.cpp` (8.3 names, no LFN).
- PIC, PS/2 keyboard and mouse, and VGA text mode for the default display; the 1024×768×32 linear framebuffer is mapped and drawable, with rows 0–63 reserved for legacy VGA text/font memory while in text mode. Stage 14.1 adds a one-way VBE DISPI switch (`gfx` shell command, `fb::enter_graphics_mode()`) that unlocks the whole frame with a safe VGA text fallback; Stage 14.4 tracks up to 8 window rectangles and the active window (screen clamping), and the Stage 14.5 compositor renders them in graphics mode with decorations and active-window Z-order; per-window client content buffers are not implemented yet. Stage 15 adds a 16-widget pool (labels and buttons) drawn inside window client areas with `gui_poll` left-button click events and pressed-state feedback; widgets have no keyboard focus or custom drawing callbacks yet. Stage 16 adds the first GUI app (`gui.elf`), a stripped static PIE seeded into VenomFS that drives a window and widgets from `gui_poll` with live counter updates and a Quit button. Stage 17.1 adds `boot.cfg` boot modes (`desktop` for the Stage 17.2 ring 3 shell), and Stage 17.3 adds interactive window chrome (title-bar dragging and a close button, disabled by `win_set_flags` for fixed windows) with a fixed shell taskbar and launcher reopen; closing a window does not notify or terminate its owning process. No USB or networking.
