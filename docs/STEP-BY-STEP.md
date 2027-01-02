# VenomOS

An educational x86-64 operating system, built from absolute scratch
in Assembly (boot stage) and C++ (kernel).

> **How to read this file:** it is a chronological build log. Each
> section describes the project as it was when that phase was written,
> including limitations that later phases removed. Where later work
> superseded a statement, the section carries a **Superseded** note.
> For the current design see [ARCHITECTURE.md](ARCHITECTURE.md), and for
> open work see [ROADMAP.md](ROADMAP.md).

## Status
Phases complete: **1 (Bootloader), 2 (A20/GDT/Protected Mode → extended
to Long Mode), 3 (C++ Kernel/VGA), 4 (Memory Manager), 5 (Interrupts/
Keyboard/Shell), Ring 3 (User Mode), Multitasking (preemptive kernel
threads), Filesystem (VenomFS), Process Loading (isolated address
spaces), ELF Loader (real ELF64 parsing, multi-segment), Phase A
(hardened ELF validation), Phase B (full process lifecycle: PCB, PID/
parent/child, real state machine, exit codes), Phase C (ring 3
`spawn` with arguments/environment + `waitpid`), Phase D (kernel
synchronization primitives: `sync::Mutex` / `sync::Semaphore`), Phase E
(blocking console input and per-process read-only file descriptors), Phase F
(synchronization try-lock/timed waits and ring 3 sync handle syscalls), Phase G
(condition variables: kernel `sync::Condvar` and ring 3 `sync_wait`/`sync_signal`/`sync_broadcast`), Phase H
(read/write locks: kernel `sync::RwLock` and ring 3 `sync_readlock`/`sync_writelock`/`sync_readunlock`/`sync_writeunlock`),
Phase I (scheduling priorities: 0..15 priority bands with
`setprio`/`getprio` syscalls), Phase J (scheduler aging: effective
priority rises while a task waits in Ready, so low-priority ready tasks
cannot starve), Phase K (PIE/`ET_DYN` executables), Phase L (host-side
`tools/mkvenomfs.py` staging tool), Phase M (Stage 12 framebuffer: VBE
probe, mapped 1024×768×32 linear frame, 8×8 bitmap font, ring 3 drawing
syscalls `put_pixel`/`fill_rect`/`blit`/`draw_text`), Phase N
(Stage 13 PS/2 mouse: i8042 port 2 on IRQ 12, timer-ISR cursor
repaint, ring 3 `mouse_get`/`mouse_cursor` syscalls), Phase O
(Stage 14.1 graphics mode: VBE DISPI display switch via `gfx`, rows
0–63 unlocked, safe VGA text fallback), Phase P (Stage 14.2 framebuffer
improvements: 3 MiB off-screen back buffer, `present`/`present_rect`
partial flushes, `draw_line`/`draw_rect` primitives, direct-write
fallback), Phase Q (Stage 14.3 mouse events: 64-entry IRQ event queue
and `mouse_poll` syscall, standard i8042 port-2 initialization),
Phase R (Stage 14.4 window management: fixed 8-window metadata pool with
create/move/close/active/info syscalls 35–40), Phase S (Stage 14.5 window
compositor: desktop/window redraw with borders, title bars and active-window
Z-order in graphics mode), Phase T (Stage 15 GUI toolkit: 16-widget pool,
labels and buttons, widget syscalls 41–43, `gui_poll` click event loop),
Phase U (Stage 16 first GUI app: static PIE `gui.elf` staged in VenomFS with
a window, live counter label, buttons and a `gui_poll` event loop),
Phase V (Stage 17.1 desktop startup: `boot.cfg` boot mode, automatic GUI
mode with `gui.elf` launch and CLI fallback),
Phase W (Stage 17.2 desktop shell: ring 3 `desktop.elf` with taskbar,
launcher window and app spawning),
Phase X (Stage 17.3 window management: interactive title-bar dragging,
close button, `win_set_flags` syscall 45 fixed windows, fixed taskbar and
launcher recovery),
syscall pointer validation (`usercopy`), and NX enforcement for ELF
segments**. Plus a
bonus Snake game built on top of the interrupt/keyboard/VGA stack.

## What each stage/component does

### Stage 1 (`boot/stage1.asm`)
BIOS loads this 512-byte boot sector to `0x7C00`. Sets up segments/
stack, prints a boot message, loads Stage 2 off disk, jumps to it
(passing the boot drive number forward in `DL`).

### Stage 2 (`boot/stage2.asm`)
1. Loads the kernel off disk into a temporary buffer.
2. Detects the real physical memory map via BIOS `int 15h, eax=0xE820`
   (`boot/mmap.asm`), stashing it in low memory for the kernel.
3. Enables A20, builds/loads a GDT (32-bit code, ring-0 data, 64-bit
   ring-0 code, **ring-3 code, ring-3 data, and a TSS descriptor** -
   see the Ring 3 section below).
4. Switches to Protected Mode, relocates the kernel to `0x100000`,
   builds minimal identity-mapped page tables (1GB, 2MB pages).
5. Enables PAE, Long Mode (EFER.LME), paging, far-jumps into true
   64-bit Long Mode.
6. Exports the TSS's address, its GDT descriptor's address, and the
   TSS selector to a fixed memory location for the kernel to read
   (see "Ring 3" below for why this hand-off exists).
7. Jumps to the kernel's entry point.

### Kernel (`kernel/`)
- `kernel_entry.asm`, `vga.cpp`/`.hpp`, `interrupts.*`, `keyboard.*`,
  `shell.*`, `snake.*` - see git history / earlier phases for details;
  unchanged in spirit through this phase, though `interrupts.asm`/
  `.hpp`/`.cpp` were refactored (see below).
- `pmm.cpp`/`.hpp` - Physical Memory Manager: bitmap over the first
  1GB, seeded from the real E820 map, VenomOS's own memory always
  explicitly reserved.
- `paging.cpp`/`.hpp` - dynamic `map_page()`/`unmap_page()`, walking
  and extending Stage 2's boot-time page tables, allocating new
  page-table frames from the PMM as needed. Includes `PAGE_USER` (see
  Ring 3 below) and a genuine `self_test()`.
- `heap.cpp`/`.hpp` - free-list `kmalloc()`/`kfree()` (first-fit,
  splitting, coalescing), growing on demand from the PMM.
- **`ring3.cpp`/`.hpp`** - brings up a TSS and performs a real
  Ring 0 → Ring 3 privilege transition (see below).
- **`user_program.asm`** - a standalone flat binary that runs at
  genuine CPL 3.
- **`user_program_blob.asm`** - embeds that binary into the kernel via
  `incbin`.
- `kernel.cpp`/`.hpp` - `kernel_main()`: interrupts, a real
  timer-measured pause so the genuine boot log is readable, memory
  management init, paging self-test, shell.

## Ring 3 (User Mode) — how it works

1. **GDT** (`boot/gdt.asm`) gained a ring-3 code segment (DPL=3), a
   ring-3 data segment (DPL=3), and a TSS descriptor. In 64-bit mode a
   TSS descriptor is 16 bytes (it needs a full 64-bit base address),
   unlike every other 8-byte descriptor here.
2. **TSS**: its only job in this design is holding `RSP0` - the stack
   pointer the CPU automatically switches to whenever an interrupt or
   exception arrives while running in ring 3. Without a valid TSS
   loaded via `LTR`, entering ring 3 at all would be unsafe (the very
   first timer tick or syscall from ring 3 would have nowhere
   trustworthy to build its stack frame). The TSS structure's base
   address and its descriptor's base-address fields can't be computed
   with NASM's bitwise operators against a label at assembly time in
   flat-binary mode (this was tried; it reliably errors), so both get
   **patched at runtime** by `kernel/ring3.cpp`, using real CPU
   shift/and instructions instead.
3. **`ring3::run_demo()`** sets up the TSS, maps a fresh page beyond
   the 1GB boundary with `PAGE_USER` set, copies `user_program.asm`'s
   machine code into it, maps a second page as its stack, then
   manually builds the 5-word `IRETQ` stack frame (SS, RSP, RFLAGS,
   CS, RIP with `CS`/`SS` selectors that have `RPL=3`) and executes
   `iretq` - a real, CPU-enforced privilege-level transition.
4. **`user_program.asm`** (genuinely running at CPL 3): calls a
   syscall (`int 0x80`, `rax`=1=`SYS_WRITE`) to print a message via
   the kernel, proving the syscall path works - then **deliberately
   executes `cli`**, a privileged instruction ring 3 cannot perform.
   The CPU itself raises `#GP` - this isn't simulated or asserted by
   VenomOS's own code.
5. **`interrupts.cpp`** recognizes a `#GP` whose saved `CS` has
   `RPL=3` as proof privilege separation is real, reports it, and
   halts (VenomOS has no process model yet to resume into - see
   "Honesty notes" below).
   **Superseded:** after the Multitasking and Phase B work, a ring 3
   `#GP` (or page fault) terminates only the faulting task with exit
   code `-1` and returns control to the scheduler. The machine no
   longer halts.

### Two real bugs found and fixed while building this
- **TSS selector**: the 104-byte TSS structure lives *inside* the
  GDT's address range (before its own descriptor), which pushes the
  descriptor's real byte offset well past the naively-assumed `0x30`.
  Fixed by having Stage 2 export the *actual computed* selector rather
  than the kernel assuming one.
- **Alignment**: an `align 16` before the TSS structure aligned its
  *absolute* memory address, not its *offset from `gdt_start`* - which
  is what actually needs to be a multiple of 8 for a selector to be
  valid. This left the TSS descriptor at a non-8-aligned offset, whose
  low bits then got misread as the Table Indicator bit (pointing at a
  nonexistent LDT) - the CPU faulted `LTR` itself. Fixed by removing
  the misguided alignment (unnecessary: 48 preceding bytes + 104-byte
  TSS are both already multiples of 8).
- A third, more subtle bug: `paging::self_test()` (run once at boot)
  and the ring 3 demo's user-code mapping landed in the *same*
  intermediate PML4/PDPT/PD table slots (their virtual addresses are
  only 4KB apart). Since `self_test()` ran first without `PAGE_USER`,
  and `paging::map_page()` only set flags on *newly created* tables,
  the *existing* intermediate entries never gained the USER bit -
  which x86 requires at *every* level of the translation hierarchy,
  not just the final page-table entry. Fixed by having
  `get_or_create_table()` widen (OR in) flags on existing entries too.

All three were caught by actually booting the change in QEMU and
reading real CPU state (`info registers`, `-d int` exception logs, raw
memory dumps) after each attempt - not assumed to work from code
review alone.

## Multitasking — how it works

Kernel-thread multitasking (every task shares the kernel's single
address space - see "scope" below), preemptively switched by the
timer interrupt.

1. **`kernel/task_switch.asm`**'s `switch_context(old_rsp_out, new_rsp)`
   is the one real trick: it saves only the *callee-saved* registers
   (`rbx`, `rbp`, `r12`-`r15`, `rflags` - everything else is already
   the caller's responsibility per the System V ABI, so there's
   nothing else to save), swaps `RSP`, restores the new task's own
   previously-saved registers, and executes a plain `ret`. That `ret`
   doesn't return to whoever *called* `switch_context()` - it resumes
   whatever task owns the *new* stack, exactly where that task was
   when it last called `switch_context()` itself (or, for a brand new
   task, at `task_trampoline` - see below). No interrupt frame, no
   `iretq`, just an ordinary `call`/`ret` pair doing something
   extraordinary.
2. **`kernel/task.cpp`** builds a *fake* initial stack for any new
   task, laid out exactly like what `switch_context()` expects to
   find (zeroed callee-saved registers, `rflags=0x202`, and a "return
   address" of `task_trampoline` instead of a real caller) - so
   switching to it for the first time starts the task running.
   `task_trampoline` calls the task's entry function, and if that
   function ever returns, cleanly tears the task down
   (`task::exit_current()`: mark `Terminated`, free its stack, ask the
   scheduler for something else to run).
3. **`kernel/scheduler.cpp`** is pure policy on top of that mechanism:
   every 5th timer tick (~275ms), round-robin to the next `Ready`
   task. `interrupts.cpp` calls `scheduler::tick()` on every `IRQ0`,
   *after* sending the PIC its EOI (important: a switch might not
   return control here again for a while, so the EOI can't wait).
4. **`kernel_main()`**'s own execution becomes "task 0" (`task::init()`)
   - the shell isn't special-cased, it's just the first task, which
   is what lets the scheduler preempt *it* too and still have
   something to switch back to.
5. **Ring 3 integration**: the `usermode` shell command now spawns
   `ring3::run_demo` as its own task (`task::create(&ring3::run_demo,
   ...)`) instead of calling it inline. When the demo's deliberate
   `#GP` fires, `interrupts.cpp`'s handler calls `task::exit_current()`
   instead of halting forever - cleanly killing *that* task and
   switching back to whatever else is `Ready` (the shell). This is
   exactly the capability the Ring 3 section's original "no process
   model exists yet" note said was missing - confirmed working by
   spawning `usermode`, then immediately queuing a `help` keystroke,
   and watching `help`'s actual output appear *after* the fault
   message, from the shell task resuming normally.

### Scope, stated honestly
*(as of the original Multitasking phase; see the Superseded notes)*
- **Single shared address space**: every task uses the same `CR3` -
  this is kernel-thread multitasking, not process isolation. A bug in
  one task's pointer arithmetic can still corrupt another task's
  memory. Separate per-task address spaces (a real `CR3` per task) is
  the natural next step, not something silently glossed over.
  **Superseded:** Process Loading added a `cr3` field to every task.
  Kernel threads (`task::create`) still share the kernel address
  space, but processes (`task::create_process`) each get a private
  PML4, and `switch_to()` reloads `CR3` when it differs.
- **Single shared `TSS.RSP0`**: every ring 3 → ring 0 transition, from
  any task, currently lands on the same fixed kernel stack. Fine for
  one ring 3 excursion at a time (this demo); would need per-task
  `RSP0` management before multiple tasks could safely run ring 3 code
  concurrently.
  **Superseded:** `switch_to()` now sets `TSS.RSP0` to the top of the
  incoming task's own kernel stack on every switch.
- No task priorities, no sleep/wake, no inter-task synchronization
  primitives (mutexes/semaphores) yet - just round-robin and
  cooperative `yield()`.
  **Superseded in part:** sleep/wake exists (Phase B), and mutexes and
  semaphores exist (Phases D and F); priorities and aging arrived in
   Phases I and J.

## Filesystem (VenomFS) — how it works

1. **Boot medium switch**: Booting from BIOS `int 13h` (Real Mode
   only) worked fine on a 1.44MB floppy, but Long Mode has no BIOS to
   ask for disk access anymore, and a floppy has no room for a real
   filesystem anyway. The disk image grew to 16MB and is now booted
   as an IDE hard disk (`if=ide -boot c` instead of `if=floppy
   -boot a`) - verified this needed **zero changes** to
   `boot/stage1.asm`/`stage2.asm`: QEMU's SeaBIOS answers CHS-style
   `int 13h` reads identically for its emulated IDE disk, and the
   boot drive number in `DL` just becomes `0x80` instead of `0x00`,
   which the existing code already handled generically.
2. **`kernel/ata.cpp`/`.hpp`**: a polling-mode (no IRQ needed) ATA PIO
   driver for the primary channel's master drive - the only way the
   kernel can read/write sectors once Long Mode is active. `init()`
   issues `IDENTIFY` as a real presence/sanity check, not just an
   assumption that a drive exists.
3. **`kernel/fs.cpp`/`.hpp`** ("VenomFS"): a deliberately simple,
   custom filesystem - not FAT/ext/anything standards-based, chosen so
   it's small enough to fully verify end-to-end rather than because
   it's how a production filesystem would be built. Flat namespace (no
   directories), a free bitmap for reuse after delete:
   - **Superblock** (LBA 256) - magic `"VNFS"`, layout info.
   - **File table** (LBA 257, 6 sectors) - 64 fixed-size entries
     (name, size, start LBA, block count, used flag).
   - **Free bitmap** (LBA 263, 8 sectors) - one bit per data block.
   - **Data region** (LBA 271 onward) - file contents.
   - Originally each file was one contiguous run of sectors.

   **Superseded:** the filesystem is now version 2 and the layout
   above changed. Each file has up to 4 extents (runs of consecutive
   sectors), so files no longer need one contiguous run. The file
   table is 9 sectors starting at LBA 257 (64 entries of 72 bytes),
   the free bitmap is 8 sectors at LBA 266, and the data region starts
   at LBA 274 and ends at sector 32768. See the layout table in
   [ARCHITECTURE.md](ARCHITECTURE.md#6-storage).
   - `fs::init()` checks the superblock's magic; if it doesn't match
     (a brand-new disk image), it **self-formats** automatically -
     no separate host-side `mkfs` tool needed.
4. **Shell commands**: `ls`, `cat <file>`, `write <file> <text>`
   (creates or fully overwrites), `rm <file>`.

### Verified, including the test that matters most for a filesystem
Every operation was exercised via actual simulated keystrokes and
confirmed by reading the screen back - `write` followed by `ls`
showing the right size, `cat` reading back byte-for-byte what was
written, `rm` removing a file and `cat`/`ls` afterward correctly
reporting it gone, and attempting to `rm`/`cat` a name that was never
created correctly reporting "File not found" rather than silently
succeeding or reading garbage.

**Persistence was verified across a full reboot**, not just within one
boot session (which alone wouldn't rule out an in-memory-only fake): a
file was created, the QEMU VM was fully quit and restarted from the
*same* disk image (not rebuilt/reformatted), and `ls`/`cat` after the
fresh boot showed the file with its exact original content still
there - proof this genuinely persists to disk rather than just living
in a RAM cache that happened to survive within one run.

## Process Loading & ELF — the convergence point

Everything from Filesystem, Ring 3, Multitasking, and Paging comes
together here: `run <file>` loads a flat binary **from VenomFS** and
runs it as a genuinely isolated process - not a kernel-shared-address-
space thread like the `tasks` demo, and not an embedded-in-the-kernel
binary like the original `usermode` demo.

1. **`kernel/paging.cpp` gained per-address-space operations**:
   - `map_page_in(pml4, ...)` - the same table-walking logic as
     `map_page()`, but against an explicitly given PML4 instead of
     always "whatever CR3 is right now" (`map_page()` is now just
     `map_page_in()` using the current CR3).
   - `create_address_space()` - allocates a fresh PML4 and PDPT, whose
     slot 0 **borrows** (shares the same physical PD, not a copy) the
     kernel's own boot-time 1GB identity map, so kernel code/data/
     interrupt handlers/heap stay reachable no matter whose address
     space is loaded - every other PDPT slot starts empty, ready for
     process-private mappings.
   - `destroy_address_space()` - frees every frame private to a given
     address space (walking PDPT slots 1+ down through PD/PT/data
     frames) without ever touching the shared kernel PD in slot 0.
2. **`kernel/task.cpp` gained a `cr3` field**: `create()` (kernel
   threads - the shell, the counter demo tasks) leaves it 0, meaning
   "share the kernel's own address space". `create_process()` sets it
   to a real, isolated PML4. `switch_to()` only issues `mov cr3`
   (which flushes the whole TLB) when the incoming task's target
   address space actually differs from what's physically loaded.
   `exit_current()` calls `destroy_address_space()` for any task that
   had a private one, so process memory doesn't leak on exit.
3. **`kernel/ring3.cpp` was refactored**: `setup_tss()` and the new
   `enter(entry_virt, stack_top)` are now reusable primitives, used by
   both the original embedded `usermode` demo and the new process
   loader - instead of duplicating the TSS/IRETQ logic in two places.
4. **`kernel/elf.hpp`/`.cpp`**: real ELF64 structures (`Elf64_Ehdr`,
   `Elf64_Phdr`) and `is_valid_executable()`, which checks the magic
   bytes, 64-bit/little-endian class, `ET_EXEC` type, and
   `EM_X86_64` machine - rejecting anything that isn't a genuine,
   statically-linked x86-64 executable rather than assuming.
5. **`kernel/process.cpp`**: `run(filename)` reads the file from
   VenomFS, validates its ELF header, then walks **every** `PT_LOAD`
   program header (not just one hardcoded segment) - for each one,
   allocates the pages it needs, copies exactly `p_filesz` bytes from
   the right file offset (zero-filling the rest, which is how `.bss`
   works without taking any space in the file), and maps each page
   into the process's isolated address space with permissions
   translated from the segment's `p_flags`. The process's entry point
   is the ELF header's real `e_entry` - not a fixed constant - stashed
   on its `Task` (`task.cpp` gained `user_entry`/`user_stack_top`
   fields) so `process_entry()` can hand off to `ring3::enter()`
   correctly regardless of what the ELF file actually specified.
6. **`kernel/demo_elf.asm`**: unlike `user_program.asm` (a flat
   `-f bin` binary with a hardcoded `ORG`), this is assembled as a
   relocatable object (`-f elf64`) and linked with the new
   **`kernel/user_link.ld`** into a genuine `ET_EXEC` ELF64
   executable, based at `0x40000000` - real `readelf -l` output shows
   two separate `PT_LOAD` segments (`.text`, R+E; `.rodata`, R-only),
   confirming this is a real multi-segment executable, not a
   single-blob binary wearing an ELF header. Prints a message via
   `SYS_WRITE`, then calls the `SYS_EXIT` syscall
   (`interrupts.cpp` → `task::exit_current()`) for a clean, voluntary
   termination - unlike `user_program.asm`'s deliberate crash. Written
   to VenomFS as `hello.elf` automatically at every boot
   (`kernel.cpp`), since there's no external tool in this environment
   to place a binary onto the disk image from outside the kernel.

### A real bug this uncovered: the 1GB boundary
The very first version of `user_link.ld` based the demo executable at
the traditional `0x400000` (4MB) - and every `PT_LOAD` segment failed
to map, because every process's address space **shares** (borrows)
the kernel's boot-time identity map for the whole first 1GB (built out
of 2MB huge pages), and `paging::map_page_in()` correctly *refuses* to
map a 4KB page inside a range a huge page already covers rather than
silently corrupting it. Fixed by basing user executables at `0x40000000`
(1GB) instead - solidly inside each process's own, private address
range. A genuine example of the kind of bug only running the actual
code in QEMU catches, not something visible from reading the linker
script alone.

Scope limit, documented rather than hidden: no dynamic linking/PIE
(`ET_EXEC` only), no NX enforcement (an executable and a non-executable
segment are mapped identically permission-wise, since `paging.cpp`
doesn't implement the no-execute bit yet - **superseded:** Stage 2 now
sets `EFER.NXE`, `paging.hpp` has `PAGE_NX`, and the loader maps every
segment without `PF_X` as non-executable; Phase A also rejects
writable+executable segments), and a 64KB cap on the ELF
file itself.

## Phase A — Hardened ELF validation

Requested explicitly, before adding any more loader features: every
item on this list is a real, separately-checked failure mode in
`elf::validate()` (`kernel/elf.cpp`), not a single generic "looks
okay" pass.

- **`p_memsz >= p_filesz`** - rejected explicitly; a segment can't
  claim to occupy less memory than the file data being copied into it.
- **Overflow checks** - every offset/size addition that feeds into a
  bounds comparison (`p_offset+p_filesz`, `p_vaddr+p_memsz`,
  `e_phoff+`the program header table's total size) is checked with an
  `add_overflows()` helper *before* the addition, not after - an
  attacker-controlled file with, say, `p_vaddr` near `UINT64_MAX`
  can't wrap a bounds check around to "pass".
- **`p_align` validated** - must be `0` or a genuine power of two, and
  (per the ELF spec) `p_vaddr` and `p_offset` must agree modulo
  `p_align`.
- **Entry point validated** - `e_entry` must land inside the virtual
  address range of some segment that's actually being loaded, or the
  CPU would jump straight into unmapped memory the instant the
  process starts.
- **User virtual-address range validated** - every segment (and the
  entry point) must fall entirely within `[0x40000000, 2^47)` -
  VenomOS's user-space window (see "prevent kernel-space mappings"
  below for why the lower bound matters, and canonical-address rules
  for the upper one).
- **Overlapping segments detected** - every `PT_LOAD` segment's
  page-aligned range is checked against every previously-validated
  one; any overlap is rejected.
- **Kernel-space mappings prevented** - the same lower bound as
  above: every process address space *shares* the kernel's boot-time
  identity map for the first 1GB (see `paging::create_address_space()`),
  so a segment placed there would either silently alias kernel memory
  or (correctly, thanks to `paging::map_page_in()`'s own huge-page
  check) simply fail to map - `elf::validate()` catches it earlier,
  with a clear reason, before any mapping is even attempted.
- **Unsupported types/flags rejected** - `e_type` must be `ET_EXEC`
  (no PIE/shared objects), `e_machine` must be `EM_X86_64`, a
  `PT_LOAD` segment's `p_flags` must be non-zero and contain no bits
  outside `PF_READ|PF_WRITE|PF_EXEC`, and **`p_type` uses an
  allowlist**: `PT_LOAD`, `PT_NULL` (spec-defined "ignore this"), and
  `PT_GNU_STACK` (VenomOS's own toolchain always emits one - confirmed
  via `readelf -l` on the built demo) are tolerated; anything else
  (`PT_DYNAMIC`, `PT_INTERP`, `PT_NOTE`, ...) is explicitly
  **rejected**, not silently skipped.
- **Cleanup on failure** - restructured so validation happens
  *entirely* before `paging::create_address_space()` is ever called:
  a malformed file is rejected with zero allocations made and nothing
  to clean up. Once validation passes, every subsequent failure path
  (PMM out of frames, a mapping call failing) calls
  `paging::destroy_address_space()` before returning - **and** (see
  "Three follow-up fixes" below) any individual frame that was
  allocated but never successfully mapped is freed explicitly first,
  since `destroy_address_space()` can only find frames that actually
  made it into the page tables.
- **Tested against malformed files** - `process::self_test()`
  (`kernel/process.cpp`) builds **16** deliberately malformed variants
  of the real embedded demo executable (bad magic, truncated below the
  header size, wrong `e_type`/`e_machine`, `p_memsz < p_filesz`, a
  kernel-space `p_vaddr`, a non-power-of-two `p_align`, zero flags,
  unrecognized flag bits, segment data running past EOF, integer
  overflow in `p_offset+p_filesz`, an alignment *mismatch* between
  `p_vaddr` and `p_offset` with a valid power-of-two align, a segment
  above `USER_SPACE_MAX`, an unsupported `p_type`, an out-of-segment
  entry point, two overlapping segments) plus the unmodified original,
  and confirms every single one is accepted or rejected exactly as
  expected. Runs automatically at boot
  ("`ELF loader self-test: PASS`"), the same pattern as
  `paging::self_test()`.

### Three follow-up fixes (a second hardening pass)
- 🔴 **Allocation leak fixed** - in both `load_segments()` and the
  stack-mapping code in `process::run()`, if `pmm::alloc_frame()`
  succeeded but the immediately-following `paging::map_page_in()`
  call then failed (the realistic case: a huge-page collision
  `paging.cpp` correctly refuses), the frame was never freed. Since
  it never made it into any page table, `paging::destroy_address_space()`
  has no way to discover and free it on its own - both call sites now
  explicitly `pmm::free_frame()` it before returning.
- 🟠 **`p_type` handling made explicit** - previously any `p_type !=
  PT_LOAD` was silently skipped (fine for `PT_GNU_STACK`, but would
  have silently ignored, say, a `PT_DYNAMIC` segment instead of
  refusing to run a file this loader can't actually satisfy). Now an
  explicit allowlist (`PT_LOAD`/`PT_NULL`/`PT_GNU_STACK`) - anything
  else is a hard rejection with a clear reason.
- 🟡 **Self-test coverage extended** - added the four edge cases that
  were missing: integer overflow, an alignment *mismatch* (as opposed
  to an invalid alignment value), a segment above `USER_SPACE_MAX`,
  and an unsupported segment type - bringing the suite from 12 cases
  to 16.

### Verified interactively too
Wrote a plain-text file, named it `notreal.elf`, and ran it - the
loader correctly reported `"Rejected: File too small to contain an
ELF header."` (39 bytes, below `sizeof(Elf64_Ehdr)` = 64) instead of
crashing or silently doing nothing, and the shell immediately went on
to run the real `hello.elf` correctly right after - proof a rejected
file doesn't leave anything in a bad state. Also ran `hello.elf`
several times in a row and watched `meminfo`: physical frame usage
only grew by the expected one-time cost of `ring3::setup_tss()`'s
persistent RSP0 stack (a documented, intentional allocation made once
ever, not a leak) - each individual successful run's own frames were
correctly reclaimed on exit.

## Phase B — Process Lifecycle

`task::Task` (`kernel/task.hpp`/`.cpp`) is now a genuine PCB, not just a
scheduler entry: a PID, a parent PID, a real 7-state machine, and an
exit code. Every state is actually reachable and exercised, not just
declared:

```
NEW -> READY -> RUNNING -> { BLOCKED | SLEEPING } -> READY -> ...
                    |
                    v
              ZOMBIE -> DEAD   (or straight to DEAD if orphaned)
```

- **PID / Parent / Children** - `create()`/`create_process()`
  auto-assign `parent_pid = task::current()->pid` (whichever task
  called them). "Children" isn't a stored list - it's a query:
  `wait_for_child()` and the shell's `ps` command both scan the task
  table for `parent_pid == X`, keeping the PCB itself small.
- **BLOCKED** - `task::block_current()`/`unblock(pid)` are the
  general primitives; the concrete use case wiring them together is
  `wait_for_child()` (below).
- **SLEEPING** - `task::sleep_current(ticks)` sets a `wake_tick` and
  blocks; `scheduler::tick()` now scans every timer interrupt (not
  just its round-robin switch boundary) for any Sleeping task whose
  time has come and promotes it back to Ready. Exposed as `SYS_SLEEP`
  for ring 3 code, and directly as the shell's `sleep <ticks>` command
  for testing.
- **ZOMBIE / exit codes / reaping** - `SYS_EXIT` now takes a real exit
  code (`rdi`). `exit_current(exit_code)` frees the task's stack and
  (if it had one) its private address space, then - if it still has a
  *live* parent - becomes a **Zombie** (PCB kept, resources gone) and
  wakes that parent if it's Blocked in `wait_for_child()`. An orphan
  (no parent, or the parent's already gone) skips Zombie entirely and
  goes straight to **Dead**, since nothing could ever reap it.
  `wait_for_child()` scans for a Zombie child, captures its PID/exit
  code, marks it Dead (slot freed for reuse), and returns - or blocks
  first if no Zombie child exists yet but the caller does have at
  least one child. The ring 3 fault path (`usermode`'s deliberate
  crash) now calls `exit_current(-1)`, a sentinel distinct from any
  real program's own chosen code.
- **Idle task** - `task::init()` now also creates a permanent,
  always-Ready `idle` task (`sti; hlt` in a loop) - the safe fallback
  the scheduler switches to whenever something blocks/sleeps/exits
  and nothing else happens to be Ready.
- **Shell commands**: `ps` (lists every live PCB: PID, PPID, state,
  name, and exit code for zombies), `wait` (blocks until any child of
  the shell exits, reaping it), `sleep <ticks>`.

### A real bug found while verifying this
The idle task, created from inside `task::init()` while the shell is
`current()`, would otherwise inherit `parent_pid = 1` (the shell) -
making `wait` see it as an eternal "child" that never exits, and
**block forever** the very first time `wait` was called with nothing
actually spawned yet. Caught by literally running `wait` with no
children and watching the shell hang instead of returning immediately.
Fixed by explicitly clearing idle's `parent_pid` to `NO_PID` right
after creating it - it's a system task, not part of the process tree.

### Verified end-to-end
```
ps                    -> PID 1 shell (RUNNING), PID 2 idle (READY, PPID 0)
run hello.elf          -> spawns PID 3, parented to the shell (PID 1)
ps                     -> PID 3 now ZOMBIE (exit code 42) - the exact
                           code kernel/demo_elf.asm passed to SYS_EXIT
wait                   -> "PID 3 exited with code 42"
ps                     -> PID 3 is gone entirely (reaped -> Dead)
wait (nothing spawned) -> returns immediately: "No child processes..."
sleep 36               -> shell pauses for ~2 seconds, then "Awake."
                          on its own, no input needed
```
`memtest`, `usermode` (now exercising the `-1` fault exit code path),
and `whoami` regression-tested again afterward to confirm nothing else
broke.

## Phase C — Ring 3 `spawn` with arguments + `waitpid`

Two new ring 3 capabilities:

- **`SYS_SPAWN` (9) now takes arguments and environment**:
  `rdi` = path, `rsi` = user pointer to a NULL-terminated array of
  C strings (`argv`), `rdx` = the same for `envp` (`0`/`nullptr`
  means "none"). Each pointer in the arrays is validated one by one
  with the existing page-walk, and every string is copied byte by
  byte into a kernel heap buffer (`copy_user_string_array()` in
  `kernel/interrupts.cpp`) - the same per-string discipline as
  `copy_user_path`, so a hostile array can't smuggle a kernel-space
  pointer through one entry and a user-space pointer through the
  next, and a too-long string can't overflow its copy buffer.
  Limits: 16 arguments, 8 environment strings, 31 characters each
  (the `MAX_ARG_BYTES` budget of `process::build_initial_stack()`
  still applies on top). The syscall layer frees every copied string
  on *every* exit path, including the ones where `spawn` itself
  fails.
- **`SYS_WAITPID` (10)**: `rdi` = child PID (0 = any child),
  `rsi` = user pointer to an `int` to receive the exit code (0 =
  "not interested"). The kernel adds
  `task::wait_for_child_pid(pid, ...)` - `wait_for_child()` with an
  exact-PID filter - which fails fast (no blocking) for a PID that
  doesn't exist or isn't the caller's child, and otherwise blocks
  until that child becomes a Zombie, then reaps the exact same way
  `wait_for_child()` does (shared `collect_zombie_child()` helper,
  so the one child list, one reaping rule).

### Verified end-to-end
`tests/ring3_spawn_test.py` boots the real disk image, runs
`hello.elf` from the shell, and the shell-started copy (detected
via `SYS_GETPPID`) does the whole sequence in ring 3:
`spawn("hello.elf", {"", "venom-ar"}, {})` ->
`waitpid(child, 0x1000)` must fail (a below-user-space pointer is
not a valid status buffer) -> `waitpid(child, &status)` must return
the child's exact PID with `status == 42` -> `waitpid(0, ...)` must
fail (no children left). Meanwhile the child itself prints its own
argv, so the screen shows `venom-ar` coming back from the child's
own stack - proof the argument actually crossed into the child's
address space, not just that `spawn` "succeeded". Boot self-tests
add: `spawn` with a kernel-space argv pointer is rejected, and
`waitpid` with a kernel-space status pointer (or a PID that isn't
the caller's child) is rejected.

## Phase D — Kernel Synchronization Primitives

`kernel/sync.hpp` / `kernel/sync.cpp` add kernel-only `sync::Mutex` and
`sync::Semaphore` on top of the existing Blocked state and scheduler:

- `Mutex`: FIFO waiter queue; recursive `lock()` / `unlock()` via owner
  PID + depth counter; `unlock()` at depth 1 hands ownership to the
  oldest live waiter and wakes it; waiters allocate small heap nodes
  with a `granted` flag and free them after waking.
- `Semaphore`: counting permits + FIFO waiter queue; `release()` grants
  directly to the oldest waiter or banks a permit; `take()` consumes a
  banked permit or blocks.
- Spurious wakes (e.g. from unrelated unblocks) are harmless: a woken
  waiter that was not granted re-checks state and blocks again without
  duplicating its queue node.
- Dead-owner safety: `task::exit_current()` calls
  `sync::task_exited()` with interrupts still off; tracked mutexes (a
  fixed 16-entry registry of live primitives) owned by the dying task
  are handed to the oldest live waiter or marked free, and its stale
  waiter nodes are dropped.
- `sync::self_test()` runs at boot and from the new `sync` shell
  command: recursive depth, contended counter (2 workers + shell,
  4 increments each => 12), FIFO hand-off order, zero-count semaphore
  hand-off, dead-owner hand-off, and a heap-leak check after reaping
  every worker.
- **Superseded:** the primitives are no longer kernel-only. Phase F added
  try-lock/timed wait variants, raised the tracked-object registry from
  16 to 32 entries, and exposed mutexes and semaphores to ring 3 through
  `kernel/syncobj.*` and syscalls 13-18.

### Verified end-to-end
`tests/ring3_sync_test.py` boots the image in QEMU, waits for the shell
prompt, clears the screen so the boot-time self-test line cannot be
mistaken for the command result, types `sync`, and requires
`Sync primitives self-test: PASS`; it passed against the real image.
The existing `tests/ring3_spawn_test.py` and
`tests/ring3_fault_test.py` were rerun as regressions. The kernel raw
binary is 110,744 of 114,688 bytes after the change (`sync.cpp` is
compiled with `-Os` to fit the 120 KiB boot budget).

## Phase E — Blocking Input and Per-Process File Descriptors

Implemented as two sub-stages so each piece was verified on its own.

### Phase E.1 — Blocking keyboard input

- `SYS_READ(0, buf, len)` now blocks the calling task until at least one
  key is available, then consumes up to `len` buffered characters. A
  zero-length read returns `0` immediately without blocking.
- `keyboard::read_blocking()` registers the caller in a PID reader set
  (128 entries), sleeps via `task::block_current()` and re-checks the
  keyboard queue; `keyboard::enqueue()` wakes every registered reader.
  `keyboard::read_for_shell()` returns false while any ring 3 reader is
  registered, so the kernel main loop cannot steal keystrokes from a
  blocked process.
- `tests/ring3_input_test.py` injects a ring 3 program that checks a
  zero-length read, prints `INPUTREADY`, blocks in `SYS_READ(0, buf, 8)`,
  and after the harness types `q` prints `INPUTGOT:q`. It passed in QEMU.

### Phase E.2 — Per-process read-only file descriptors

- New `kernel/fd.hpp` / `kernel/fd.cpp`: each task owns an 8-entry
  descriptor table (`fd::Entry`: up to 31-character path, byte offset,
  type). `fd::init()` installs fd 0 as console input and fd 1/2 as
  console output; `fd::open()` finds an existing VenomFS file and uses
  the lowest free slot from 3 to 7; `fd::read()` dispatches console input
  to `keyboard::read_blocking()` or files to `fs::read_at()` and advances
  the file offset; `fd::close()` only closes file descriptors from 3 up.
- `fs::read_at()` performs offset-aware sequential reads across extents
  and sectors, returning 0 bytes at or past EOF and failing only on ATA
  errors.
- Syscalls added: `SYS_OPEN` (11: path, flags must be 0 for read-only)
  and `SYS_CLOSE` (12: fd). `SYS_READ` (6) now dispatches through the
  caller's descriptor table. Descriptors are not inherited by `spawn`
  children, since every task starts with a fresh standard table.
- The boot syscall self-test adds rejection cases for `SYS_OPEN` with a
  kernel-space path, `SYS_READ` on an unknown descriptor, and
  `SYS_CLOSE` on fd 0 or an unused descriptor.
- `tests/ring3_fd_test.py` uses the shell to create `t.txt`, then runs an
  injected ring 3 program covering open/missing file/nonzero flags,
  partial reads, EOF, zero-length read, close/double-close/read-after-close,
  reopening descriptor reuse, bad descriptors, and a full 256-byte chunked
  read of `hello.elf` whose total matches `SYS_FILESIZE` (also checking the
  ELF magic on the first chunk). It passed in QEMU.
- `fd.cpp` and `fs.cpp` are compiled with `-Os`; the kernel raw binary is
  110,744 of 114,688 bytes.

### Verified end-to-end
`tests/ring3_fd_test.py` passed in QEMU, and the existing
`tests/ring3_input_test.py`, `tests/ring3_sync_test.py`,
`tests/ring3_spawn_test.py` and `tests/ring3_fault_test.py` (7/7 cases)
were rerun as regressions and all passed.

## Phase F — Synchronization Try-Lock/Timed Waits and Ring 3 Sync Handles

Implemented as two sub-stages so each piece was verified on its own.

### Phase F.1 — Kernel try-lock and timed waits

- `sync::Mutex` gained `try_lock()` (non-blocking, still recursive for the
  owner) and `lock_timeout(ticks)`. `sync::Semaphore` gained `try_take()`
  and `take_timeout(ticks)`. A timeout of `0` delegates to the try variant;
  a timed wait returns `false` after removing and freeing its waiter node,
  or `true` once the object is acquired/handed over.
- `task::Task` gained `uint64_t wait_deadline` (0 = no timed wait, cleared
  on block/unblock/sleep and on sync returns). `scheduler.cpp`'s
  `wake_timed_tasks()` promotes sleeping tasks at `wake_tick` and blocked
  tasks whose nonzero `wait_deadline` has been reached.
- `sync::self_test()` was extended with: try-lock/try-take and contended
  try failures; timed mutex lock timeout (8 ticks) and success (200 ticks);
  timed semaphore take timeout and success; and the final heap recovery
  check renumbered to (i). The tracked-primitive registry was raised from
  16 to 32 entries.
- `tests/ring3_sync_test.py` passed in QEMU (the boot self-test line shows
  `Sync primitives self-test: PASS`).

### Phase F.2 — Ring 3 sync syscalls and handle layer

- New `kernel/syncobj.hpp` / `kernel/syncobj.cpp`: a global pool of 16
  synchronization objects in fixed 64-byte slots (placement-new of
  `sync::Mutex` / `sync::Semaphore`, explicit destructor on destroy) with
  reference counts, and a per-task `sync_handles[8]` table
  (`EMPTY_REF = 0xFFFFFFFF`). A handle is the table index `0-7`; `create`
  picks the lowest free object slot and handle slot. `spawn` children
  inherit the parent's handle slots in `task::init_common_slot()` (each
  object's refcount is incremented); `exit_current()` calls
  `syncobj::task_exited()` after `sync::task_exited()`, dropping the dead
  task's references and destroying objects at refcount zero.
- Six syscalls added: `SYS_SYNC_CREATE` (13: type `1` mutex / `2`
  semaphore, initial count -> handle or -1; rejects other types and
  semaphore initial counts over 1,000,000), `SYS_SYNC_LOCK` (14: handle,
  timeout ticks -> `1` acquired, `0` busy/timed out, `-1` error),
  `SYS_SYNC_UNLOCK` (15: handle -> `0` or `-1`; caller must own the
  mutex), `SYS_SYNC_TAKE` (16: handle, timeout ticks -> `1`/`0`/`-1`),
  `SYS_SYNC_RELEASE` (17: handle -> `0` or `-1`), `SYS_SYNC_CLOSE` (18:
  handle -> `0` or `-1`). Timeout `0` is no-wait and `~0ull` is wait
  forever; other values wait that many timer ticks.
- The boot syscall self-test adds rejection cases for `SYS_SYNC_CREATE`
  with an unknown type, `SYS_SYNC_LOCK` with an unknown handle, and
  `SYS_SYNC_CLOSE` with an unknown handle.
- New `tests/ring3_sync_api_test.py` injects a parent/child program into
  `demo_elf.asm` (in the temp build only). The parent creates handles 0
  (mutex), 1 (ready semaphore), and 2 (data semaphore), checks recursive
  try-lock/unlock and rejecting a third unlock, checks empty semaphore
  no-wait/timed take and release/take, then holds the mutex and spawns a
  child with argument `m`. The child verifies try/timed lock failures,
  signals the ready semaphore, blocks forever on the mutex; the parent
  unlocks it and reaps exit code 42. A second child (`s`) verifies
  semaphore try/timed failures, signals ready, blocks forever on the data
  semaphore; the parent releases it and reaps exit code 42. Finally it
  closes all handles and checks double-close and out-of-range close fail,
  printing `SYNCAPIPASS`. The test passed in QEMU.
- Test-injection note: the injected strings are placed in `.rodata`.
  The pre-existing VenomFS boot self-test deliberately writes a 1 KiB
  fragmented test file into blocks 10 and 20, which overlaps one sector of
  the larger `hello.elf` once the injected `.text` passes file offset
  `0x1400`; keeping the printed strings in `.rodata` avoids relying on
  that sector without changing the filesystem code. **Superseded in Phase
  G.1:** the VenomFS self-test now picks two free non-adjacent blocks from
  the real allocation bitmap instead of hard-coding blocks 10 and 20, so it
  no longer overwrites existing files; the test strings remain in `.rodata`.
- `task.cpp`, `interrupts.cpp`, `sync.cpp`, `fd.cpp`, `fs.cpp` and
  `syncobj.cpp` are compiled with `-Os` to stay inside the 120 KiB kernel
  budget. The repository build's raw kernel is 110,744 of 114,688 bytes.

### Verified end-to-end
`tests/ring3_sync_api_test.py` passed in QEMU with `SYNCAPIPASS`, and the
existing `tests/ring3_fd_test.py`, `tests/ring3_input_test.py`,
`tests/ring3_sync_test.py`, `tests/ring3_spawn_test.py` and
`tests/ring3_fault_test.py` (7/7 cases) were rerun as regressions and all
passed.

## Phase G — Condition Variables

Implemented as two sub-stages and verified in QEMU.

### Phase G.1 — Kernel `sync::Condvar` and filesystem self-test fix

- `sync::Condvar` added in `kernel/sync.hpp` / `kernel/sync.cpp`: FIFO waiter
  queue. `wait(mutex, timeout_ticks)` requires the caller to own `mutex`,
  enqueues the waiter before releasing every recursion level, blocks with
  `wait_deadline` (timed waits), then reacquires the saved recursion depth;
  it returns `true` when signalled and `false` on timeout. `timeout_ticks`
  `~0ull` waits forever, `0` times out immediately, otherwise waits that many
  ticks. `signal()` wakes the oldest live waiter; `broadcast()` wakes all.
- The tracked-primitive registry now records a `TrackedKind` (`MUTEX`,
  `SEMAPHORE`, `CONDVAR`); `task_exited()` also drops stale condvar waiter
  nodes of a dying task.
- `sync::self_test()` gained section (i): condition variable timed wait
  (mutex released while blocked, depth 2 restored), signal, broadcast of two
  waiters, and the heap check moved to (j). Passed at boot and in QEMU.
- **Filesystem self-test bug fix** (`kernel/fs.cpp`): the fragmented-write
  self-test used to clear the free bitmap and hard-code blocks 10 and 20,
  which could overwrite a real file (for example one sector of an injected
  `hello.elf`). It now scans the real `bitmap_backup` and chooses two free,
  non-adjacent blocks, then restores and rebuilds the bitmap as before.

### Phase G.2 — Ring 3 condvar handles and syscalls

- `kernel/syncobj.*`: `TYPE_CONDVAR = 3`; placement-new/destroy of
  `sync::Condvar` in the existing 16-object slot pool. New API:
  `wait(owner, cond_handle, mutex_handle, timeout_ticks)` (validates both
  handles and their types, requires the caller to own the mutex, returns
  `1` signalled / `0` timeout / `-1` error), `signal(owner, handle)` and
  `broadcast(owner, handle)` (`0` / `-1`).
- Three syscalls added in `kernel/interrupts.cpp`: `SYS_SYNC_WAIT` (19:
  `rdi` condvar handle, `rsi` mutex handle, `rdx` timeout), `SYS_SYNC_SIGNAL`
  (20: `rdi` handle), `SYS_SYNC_BROADCAST` (21: `rdi` handle). The boot
  syscall self-test adds rejected unknown condvar handles, a condvar passed
  as the wait mutex, and a creation/signal/broadcast/close round-trip.
- New `tests/ring3_condvar_test.py` injects a parent/child program:
  - parent creates mutex 0, condvar 1, ready semaphore 2;
  - rejects bad handles, wrong object types, and `wait` without owning the
    mutex;
  - waits 4 ticks while holding the mutex at depth 2, confirms timeout `0`
    and that exactly two unlocks succeed (depth restored), and confirms a
    zero timeout returns `0`;
  - holds mutex 0, spawns child `c`, waits until signalled; child locks the
    mutex, signals the condvar while holding it, unlocks and exits 42; parent
    checks one unlock succeeds and reaps 42;
  - spawns two children `b` that lock the mutex, release ready, then wait
    forever on the condvar; after taking ready twice the parent locks the
    mutex (guaranteeing both children are queued), broadcasts, unlocks, and
    reaps both with exit code 42;
  - closes all handles and checks double-close and out-of-range close fail,
    printing `CONDVARPASS`.
- The test passed in QEMU (`CONDVARPASS`).

### Verified end-to-end
`tests/ring3_condvar_test.py` passed with `CONDVARPASS`; regression runs
`tests/ring3_sync_api_test.py`, `tests/ring3_fd_test.py`,
`tests/ring3_input_test.py`, `tests/ring3_sync_test.py` (rerun once after a
dropped synthetic keystroke), `tests/ring3_spawn_test.py` and
`tests/ring3_fault_test.py` (7/7) all passed. Raw kernel is 110,744 of
114,688 bytes (`.text` ends at 0x113a77 before `.rodata` at 0x114000).

## Phase H — Read/Write Locks

Implemented as two sub-stages and verified in QEMU.

### Phase H.1 — Kernel `sync::RwLock`

- `sync::RwLock` added in `kernel/sync.hpp` / `kernel/sync.cpp`: a
  writer-preferring reader/writer lock. Readers are recursive per task:
  each task has a heap-allocated reader entry with a recursion count and the
  lock tracks an active `readers` total; one writer is allowed and its
  `write_depth` is recursive. A queued writer blocks new readers; a writer
  cannot take a read lock and a reader cannot upgrade to a writer.
- API: `read_lock()`, `read_try_lock()`, `read_lock_timeout(ticks)`,
  `read_unlock()`, `write_lock()`, `write_try_lock()`,
  `write_lock_timeout(ticks)`, `write_unlock()`, and `holds_read(pid)`.
  Timeouts are scheduler ticks, `0` tries without blocking and `~0ull`
  blocks forever. `read_waiters` / `write_waiters` are FIFO waiter lists;
  when a reader is granted, its queued `WaitNode` becomes its active reader
  entry (`count = 1`), avoiding a second allocation.
- `sync::task_exited()` drops a dead task's queued read/write waiters,
  active reader hold (subtracting its count) and writer ownership, then
  grants eligible waiters to live tasks. The locked-primitive registry gained
  `TRACKED_RWLOCK`.
- `sync::self_test()` gained section (k): recursive read and write
  acquisition, try-lock contention, two concurrent reader tasks, writer
  timeout while a reader holds the lock, writer hand-off after the reader
  unlocks, and dead-writer hand-off; the heap check moved to (l).
- **Build size**: adding the rwlock code pushed `.text` past the `.rodata`
  page, so `kernel/paging.cpp` is now compiled with `-Os` in the `Makefile`.
  Raw kernel is 110,744 of 114,688 bytes (`.text` ends at 0x113b37 before
  `.rodata` at 0x114000).

### Phase H.2 — Ring 3 rwlock handles and syscalls

- `kernel/syncobj.*`: `TYPE_RWLOCK = 4`; placement-new/destroy of
  `sync::RwLock` in the existing 64-byte, 16-slot object pool. New API:
  `read_lock(owner, handle, timeout_ticks)`, `write_lock(...)`,
  `read_unlock(owner, handle)`, `write_unlock(owner, handle)`. Lock calls
  return `1` acquired, `0` timed out, `-1` error; a writer taking a read
  lock or a reader upgrading to a writer fails with `-1`. Unlocks return
  `0` or `-1`.
- Four syscalls added in `kernel/interrupts.cpp`: `SYS_SYNC_READLOCK` (22:
  `rdi` handle, `rsi` timeout), `SYS_SYNC_WRITELOCK` (23),
  `SYS_SYNC_READUNLOCK` (24: `rdi` handle), `SYS_SYNC_WRITEUNLOCK` (25).
  The boot syscall self-test adds rejected unknown rwlock handles, a
  writer taking a read lock, a reader holding no read lock, a reader
  upgrading to a writer, and a create/write-lock/read-reject/close round-trip.
- New `tests/ring3_rwlock_test.py` injects a parent/child program:
  - parent creates rwlock handle 0 and read/gate semaphores handles 1/2;
    rejects unknown handles, wrong object types, unlock without holding a
    lock, and double unlock;
  - checks recursive read and writer locks, rejected reader-to-writer
    upgrade and writer-to-reader downgrade;
  - holds a read lock, spawns writer child `w` and waits on a ready semaphore
    until the writer has timed out (4 ticks) against the read lock, then
    releases the read lock and reaps exit code 42;
  - takes a write lock, spawns two reader children `h` (blocked while the
    write lock is held), releases it, confirms a try write-lock fails while
    both readers hold read locks, joins as a reader itself, then opens the
    gate semaphore for both children and reaps them with exit code 42;
  - confirms the write lock succeeds once all readers are gone, closes all
    handles and checks double-close/out-of-range errors, printing
    `RWLOCKPASS`.
- The test passed in QEMU (`PASS  ring3-rwlock`).

### Verified end-to-end
`tests/ring3_rwlock_test.py` passed with `RWLOCKPASS`; regression runs
`tests/ring3_condvar_test.py`, `tests/ring3_sync_api_test.py`,
`tests/ring3_fd_test.py`, `tests/ring3_input_test.py`,
`tests/ring3_sync_test.py`, `tests/ring3_spawn_test.py` and
`tests/ring3_fault_test.py` all passed. Raw kernel is 110,744 of 114,688
bytes (`.text` ends at 0x113b37 before `.rodata` at 0x114000).

## Phase I — Scheduling priorities

### I.1 — Priority-band scheduler (kernel)

- `kernel/task.hpp`: every `Task` carries `uint8_t priority` (0 =
  normal/default .. 15, higher runs first). `kernel/task.cpp` adds
  `set_priority(Pid, uint8_t)` (re-runs the scheduler selection immediately
  so a raised task is not kept waiting for the next 5-tick quantum) and
  `get_priority(Pid, uint8_t*)`; both return `false` for stale, dead or
  zombie PIDs. `init_common_slot()` resets `priority` to 0 so a reused
  slot never inherits its previous occupant's priority.
- `kernel/scheduler.cpp`: `reschedule()` now selects by **priority band**.
  `best_ready()` takes the maximum of the running task's priority (the
  band floor: a running task is never preempted by lower-priority Ready
  tasks) and the highest Ready priority; within that band it is plain
  round robin, so no band member starves. When the current task is no
  longer Running (it just blocked, slept, exited, or a zombie is
  reaped), the floor is dropped and only Ready tasks are considered, so a
  lower-priority task can never keep the CPU while a higher-priority Ready
  task waits. All tasks default to priority 0, so the existing all-p0
  workload (boot, shell, stress suite) sees the exact same schedule.

### I.2 — Ring 3 `setprio`/`getprio` syscalls and test

- `kernel/interrupts.cpp`: `SYS_SETPRIO` (26: `rdi` pid, `rsi` 0..15;
  pid 0 = self) and `SYS_GETPRIO` (27: `rdi` pid; pid 0 = self). Stale or
  non-existent PIDs return `-1` for both. The boot syscall self-test adds
  a self priority round-trip (default 0, set 15 / read 15 / restore 0)
  and rejected stale-PID reads and writes.
- New `tests/ring3_prio_test.py` (same injection pattern as the other ring
  3 tests). The parent (shell-started `hello.elf`) checks its default
  priority, a 0..15 self round-trip, the shell's priority, and a stale
  PID; spawns a child, raises the child to 5 from outside while the
  child sleeps, reads 5 back, reaps exit code 42, then confirms the
  reaped child's PID is rejected. The child verifies it was raised to 5,
  round-trips its own priority, and exits 42.

### Verified end-to-end
`tests/ring3_prio_test.py` passed (`PASS  ring3-prio`); `stress [full]`
still passes from the shell (all tasks at priority 0, schedule
unchanged); boot self-tests, including the extended syscall table
self-test, all PASS. Raw kernel is 110,744 of 114,688 bytes.

## Phase J — Scheduler aging (dynamic priority)

Phase I proved the band-safety rules, but it also exposed the honest limit:
a p15 task that is Ready at all times starves every p0 Ready task forever
(band 15 never empties). That is correct as *policy* but not as a
safety net — and it can happen without any user choosing priorities at
all, once tasks of different base priorities wait at the same time.

### J.1 — Effective priority with a wait counter (kernel)

- `kernel/task.hpp`: `Task` gains `uint16_t wait_ticks` — the ticks the
  task has spent Ready. Zeroed in `init_common_slot()` (a reused slot never
  inherits its occupant's wait) and in `block_current()` /
  `sleep_current()` (blocking and sleeping are not "waiting for the CPU").
- `kernel/scheduler.cpp`:
  - `wake_timed_tasks()` (called on every timer tick) increments
    `wait_ticks` for every non-idle Ready task. The idle task is exempt:
    it is Ready at all times as a last resort, and if it could age it would
    sit in the top band forever and starve everything.
  - New `effective_priority(t)` = base priority + `wait_ticks / AGING_TICKS`
    steps (one step per 10 ticks), capped at +8 steps and at 15. A task
    that has just run (or just woke) reads exactly its base, so this is
    scheduling-only: `SYS_GETPRIO` still reports the base and
    `init_common_slot()`/`set_priority()` are untouched.
  - `best_ready()` now computes the band and the round-robin scan over
    *effective* priorities. The floor stays the running task's base
    priority, which is fine because `switch_to()` resets its
    `wait_ticks` to 0 — its effective priority *is* the base.
- `kernel/task.cpp`: `switch_to()` zeroes `next->wait_ticks` when a task
  becomes Running.

Why it is safe:

- **All-p0 workload is unchanged.** Every Ready task ages identically, so
  all effective priorities stay equal and the scan behaves exactly like
  plain round robin. The stress suite (all p0) passes untouched.
- **A base-priority task behind a higher-priority Ready sibling catches up
  in bounded time**: 10 ticks per step, at most 8 steps, so a p0 behind a
  p15 reaches the top band within at most ~80 ticks of being Ready (a
  p0 behind a p14 in 140 ticks, and so on — one extra 10-tick step per
  level of base-priority gap).
- **No band can regress.** Aging only ever raises, never lowers, and a
  task that leaves Ready forgets its bonus, so the guarantee is: any
  task that keeps staying Ready eventually runs.

### J.2 — Ring 3 aging test

- New `tests/ring3_aging_test.py` (same injection pattern as
  `ring3_prio_test.py`). The parent (shell-started `hello.elf`) sets its
  own priority to 15, spawns the child (which stays at base 0), then spins
  in 1-tick sleeps — always Ready, always outranking the child by base
  priority. Without aging the child could never run. With aging the child
  reaches band 15 within ~150 ticks, prints `aging-child-ran`, and exits
  42; the parent reaps 42 and exits 42 itself.

### Verified end-to-end
`tests/ring3_aging_test.py` passed (`PASS  ring3-aging`); `stress [full]`
still passes from the shell (all tasks at priority 0, schedule
unchanged); the full ring 3 regression (10 tests) passed. Boot self-tests
all PASS.
## Phase K — PIE (position-independent) executables

The ELF loader from Phase G only ran fixed-address ET_EXEC files. The
Executables roadmap item asks for PIE / dynamic-linking support. What
VenomOS can honestly deliver is the static half: relocational-free
ET_DYN executables (ld -pie -static) can be loaded at a fixed base, and
the loader's existing hardening must keep working on the relocated
addresses. Dynamic linking (PT_INTERP + a dynamic linker) stays out of
scope.

### K.1 - Relocated loading and validation (kernel)

- kernel/elf.hpp: ET_DYN, the metadata header kinds PT_INTERP /
  PT_PHDR / PT_DYNAMIC, a fixed load base PIE_BASE = 0x800000000
  (32 GiB - page aligned, far from the fixed 16 KiB user stack at
  0x7FFFF000), and elf::relocation_delta(header) =
  PIE_BASE - USER_SPACE_MIN for ET_DYN and 0 for ET_EXEC. One
  function, shared by validate() and the loader, so the two can never
  disagree about where a file lands.
- kernel/elf.cpp validate(): accepts ET_EXEC or ET_DYN (ET_REL stays
  rejected). For ET_DYN every address check - user-space range, entry
  in segment, page-aligned overlaps - runs on p_vaddr + delta: a PIE
  cannot escape user space or land in kernel memory by linking near a
  hostile address. PT_PHDR and PT_DYNAMIC (informational metadata ld
  emits even for static PIEs) are skipped - never mapped, never
  honoured. PT_INTERP is deliberately still rejected: it would demand
  the /lib/ld* dynamic linker, which VenomOS does not have.
- kernel/process.cpp load_segments(): maps each PT_LOAD at
  p_vaddr + delta (file offsets untouched) and passes
  e_entry + delta to task::create_process().
- kernel/process.cpp self-test(): now also checks that an ET_DYN image
  validates, that ET_REL still does not, that a PIE whose entry point
  (after relocation) leaves every segment is rejected, and that a PIE
  segment that relocates past USER_SPACE_MAX is rejected.

### K.2 - PIE demo in the image and shell

- Makefile: an extra rule links the same demo_elf_obj.o with
  ld -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack
  into build/demo_hello_pie.elf - a genuine ET_DYN with no relocations
  and no interpreter. kernel/demo_pie_hello_blob.asm incbin's it and
  kernel/kernel.cpp writes it to VenomFS as hellopie.elf on every
  boot, next to hello.elf.
- The kernel budget moved from 224 to 240 sectors (112 to 120 KiB):
  the PIE validation code plus the second embedded demo no longer fit
  in 112 KiB. Both the Makefile and the KERNEL_SECTOR_COUNT in
  boot/stage2.asm were changed together - stage2 loads exactly that
  many sectors - and the image still leaves the 16 MiB VenomFS area
  untouched.

### K.3 - Verification

- QEMU boot: ELF loader self-test PASS (now including the four new
  PIE cases). run hello.elf (ET_EXEC regression) and
  run hellopie.elf (the relocated entry runs at the 32 GiB base)
  both print the demo message; wait reports exited with code 42
  for both.
- New tests/ring3_pie_test.py boots QEMU, runs hellopie.elf through
  the shell and expects the demo message plus exit code 42.
- The full ring 3 regression passed with the loader change in place.
The raw kernel is 118,936 of the new 122,880-byte (120 KiB) budget.

## Phase L — Host-side tool for staging programs on disk

The kernel seeds `hello.elf` and `hellopie.elf` at boot (Phases G and
K), so there was no way to put *your own* program on the disk. This
phase adds `tools/mkvenomfs.py`, a host-side tool that adds (or
replaces) files inside the VenomFS area of a built image - no kernel
change, no rebuild. It is written against the kernel's on-disk format
in `kernel/fs.cpp` as the source of truth and mirrors its allocation
policy.

### L.1 - Format mirror (tools/mkvenomfs.py)

- The superblock at sector 256 (magic "VNFS", version 2); a fresh
  image without one gets the whole VenomFS area stamped the same way
  the kernel's first-boot `format()` stamps it.
- 64 packed 72-byte `FileEntry`s in sectors 257..265 (32-byte
  NUL-terminated name, u32 size, u8 extent count, u8 used, u16
  reserved, four extents). The eight extent fields are interleaved
  `start0,count0,start1,count1,...` exactly as C lays out
  `Extent{start_lba; block_count} extents[4]`.
- An 8-sector bitmap in 266..273 over the 32,494 data blocks from
  sector 274, rebuilt from the file table (bit set = in use), the way
  `fs::init` rebuilds it at mount time.
- Allocation uses the same policy as `fs::write`: one contiguous run
  (`find_free_run`), else up to four runs from the front of the free
  list (`find_free_extents`). A name over 31 characters, a full
  table, or no space is refused before the image is touched - every
  file is staged in memory and the image is written only if all of
  them fit.
- Replace-or-create reuses the freed table slot, exactly like the
  kernel does, and the FAT32 volume at sector 32768 is left
  byte-identical.
- Makefile: `install-programs` runs the tool on `build/venomos.img`
  (e.g. `make install-programs
  FILES=piething.elf=build/demo_piething_pie.elf`) and
  `test-mkvenomfs` runs the host-side test.

### L.2 - A program that was never inside the kernel

- `kernel/demo_piething.asm`: a second position-independent demo that
  prints a unique message and exits 7, linked by new Makefile rules
  into `build/demo_piething_pie.elf` (`ld -pie -static`, a true
  ET_DYN). It is deliberately NOT embedded in the kernel and takes no
  kernel budget; the only road it takes onto VenomFS is the host tool.
- The kernel itself is untouched: `hello.elf` and `hellopie.elf` are
  still seeded from the embedded blobs at boot.

### L.3 - Verification

- `tools/mkvenomfs_test.py` (`make test-mkvenomfs`, python3 only, no
  QEMU): re-parses the on-disk structures with struct code written
  independently of the tool. Covers fresh-format plus write, replace
  (same slot, old blocks freed, other file undamaged), a 32-char-name
  refusal, and a four-isolated-1-block-islands scenario where a
  4-block file must land as four 1-block extents while a 20-block
  file is refused - plus the byte-identical FAT tail and a
  too-small-image refusal.
- `tests/ring3_hosttool_test.py` (QEMU end-to-end): builds the image,
  links `build/demo_piething_pie.elf`, stages `piething.elf` plus a
  plain text file `hostnote.txt` with the tool, boots, and expects
  `run piething.elf` to print the tool-only message with `wait`
  reporting exit code 7, `cat hostnote.txt` to print the host-written
  text, and `ls` to list both tool-staged files next to the
  kernel-seeded `hello.elf` and `hellopie.elf`.
- The full ring 3 regression passed with the tool in place.

## Phase M — Framebuffer (Stage 12)

Stage 12 adds a real graphics surface without breaking the VGA text
console that the shell and every ring 3 regression test read back through
QEMU's `pmemsave 0xB8000`.

### M.1 - VBE probe and mapped linear framebuffer (12.1)

- `boot/vesa.asm` (included by `boot/stage2.asm`): uses BIOS `INT 10h`
  `4F00`/`4F01` to enumerate VBE modes and finds a supported graphics
  mode with a linear framebuffer, 1024×768, 32 bpp. It stores an 18-byte
  record at `0x8F00`: magic `'VFB1'`, physical framebuffer address,
  width, height, pitch, bpp, ok flag and VBE mode number.
- **Deliberate design finding:** calling VBE `4F02` at boot switches the
  display to graphics mode but makes the legacy VGA text aperture at
  `0xB8000` read back as `0xFF` in QEMU, breaking all text-buffer tests.
  Stage 2 therefore only *probes* the mode and leaves the display in VGA
  text mode; switching modes through the VBE DISPI ports is deferred to
  the GUI stages.
- `kernel/fb.*`: reads the record, maps the frame (`pitch * height`,
  3 MiB) into the kernel-only high-half window `0xFFFF800000000000`
  with `PAGE_PRESENT | PAGE_WRITABLE | PAGE_NX` (never user-accessible),
  fills the frame with the background color `0x00102040` and self-tests
  pixel read-back. `paging::create_address_space()` now copies the
  kernel PML4 entries 256..511 so every process address space can reach
  the kernel window during syscalls.
- **Text-console overlap:** in text mode legacy VGA uses the first
  256 KiB of VRAM: the 80×25 text buffer at the start and the eight
  32 KiB font-bank slots in planar plane 2 that QEMU reads to render
  glyphs (overwriting them garbles every character on screen). At the
  4096-byte pitch that is framebuffer rows 0–63, so those rows are
  reserved (`SAFE_FIRST_ROW = 64`); the kernel fills rows 64..height-1
  and rejects or skips writes at `y < 64` until the display is switched.
- Boot line: `Framebuffer : PASS (1024x768x32, phys 0xFD000000)` (or a
  clear "not enabled" fallback if VBE is absent).
- `tests/fb_boot_test.py`: boots QEMU, finds the physical address in the
  boot line, reads it with `pmemsave`, and checks the background color
  at row 64, absence of text-buffer '@' corruption, and the rendered
  smoke-text pixels in rows 64..71.

### M.2 - Bitmap font and `draw_text` (12.2)

- `kernel/fb_font.*`: a compact 95-character 8×8 bitmap font (760 bytes
  of glyph data) covering printable ASCII `0x20..0x7E`, one byte per
  row with bit 7 as the leftmost pixel.
- `fb::draw_text(x, y, string, color)` renders glyphs into the frame,
  advances 8 pixels per character, handles `\n`, and clips through
  `put_pixel`. `fb::init()` draws a two-line smoke screen at `(8, 64)`
  and `(8, 80)`, checked by `fb_boot_test.py`.

### M.3 - Ring 3 drawing syscalls (12.3)

- `kernel/interrupts.cpp`: four new syscalls, numbers 28–31:
  - `SYS_PUT_PIXEL` — `(x, y, color)` in `rdi/rsi/rdx` -> `0` or `-1`.
  - `SYS_FILL_RECT` — `(x, y, w, h, color)` in `rdi/rsi/rdx/r10/r8`,
    clamped to the screen -> `0` or `-1`.
  - `SYS_BLIT` — `(pixels, src_w, src_h, dst_x, dst_y)` with row-major
    `0x00RRGGBB` pixels; the buffer is sized/checked with `usercopy`,
    copied pixel by pixel and clipped at the screen edges.
  - `SYS_DRAW_TEXT` — `(x, y, string, color)` in `rdi/rsi/rdx/r10`;
    the NUL-terminated string (max 256 characters) is copied with
    `usercopy` and rendered with `fb::draw_text`.
- W^X stays intact: user programs never receive a pointer into the
  frame; they pass coordinates, colors and user buffers only.
- The boot syscall self-test adds rejection checks (out-of-bounds pixel,
  zero-sized rectangle, kernel-space blit buffer, kernel-space text
  string).
- `tests/ring3_fb_test.py`: injects a ring 3 program into `hello.elf`
  that calls all four syscalls and their error paths, prints `FBPASS`,
  then reads the boot record at `0x8F00` and verifies the actual pixels
  in the linear frame with `pmemsave` (single pixel, filled rectangle,
  clamped rectangle at the right edge, 2×2 blit, text pixels, and the
  reserved-text-rows (0–63) / bad-pointer rejections).
- `fb_boot_test.py` and `ring3_fb_test.py` pass, as does the full
  14-test QEMU suite (the 13 `ring3_*` tests plus `fb_boot_test.py`);
  `ring3_spawn_test.py` needed one standalone re-run after the batch's
  `sendkey` typed an extra character (`hello.elff`). A QEMU `screendump`
  after the 256 KiB reservation shows readable text-mode glyphs. Sizes
  stay within budget: stage 1 is 512 bytes, stage 2 is 3072 bytes, and
  `kernel_raw.bin` is 118,936 bytes (limit 122,880).

## Phase N — Mouse (Stage 13)

Stage 13 adds a real input device with an interrupt: the PS/2 mouse,
wired to the display through the Stage 12 framebuffer and exposed to
ring 3 through two syscalls.

### N.1 — i8042 setup and IRQ 12 (13.1)

- `kernel/mouse.cpp`: full i8042 port 2 initialization, run from
  `kernel_main()` right after `interrupts::init()` and before `sti`:
  1. `0xFF` diagnostics on the closed port (expects a baud-rate ACK).
  2. `0xA9` — re-open port 2, which resets the mouse to stream mode
     (1:1, signed 3-byte packets) and enables its output.
  3. Read-modify-write the controller configuration byte to set bit 5
     (controller interrupt on port 2 activity).
  4. Drain stale bytes emitted by the reset, then arm the state:
     visible cursor at the default position (160, 200).
- `kernel/interrupts.cpp`: IRQ 12 is unmasked in the slave PIC and
  routed to `mouse::handle_irq()`, which reads the 3-byte packet,
  caches the button flags, drops packets with the Y-overflow flag, and
  applies signed `dx`/`dy` deltas to the absolute position (clamped to
  the safe framebuffer area, rows `SAFE_FIRST_ROW..height`). A non-zero
  delta sets `g_moved`, which `SYS_MOUSE_GET` clears on read
  (`mouse::mark_consumed()`).
- The PIC layout is unchanged: master base 32, slave base 40, so
  IRQ 12 is vector 52 (0x34).

### N.2 — Cursor repaint from the timer ISR (13.2)

- The cursor is a 6×6 white triangle (`CURSOR_FG`), top-left pixel is
  the pointer tip so the reported `(x, y)` is exactly the aimed pixel.
- All pixel work happens in `mouse::tick()`, called from the timer
  ISR. Moving = restore the pixels remembered under the old position,
  paint the glyph at the new one, and remember what is now underneath
  (remembered-background restore — artifact-free without any
  offscreen buffer).
- Show/hide works from any context (including ring 3) because only the
  visibility flag and a dirty flag are touched there; the actual pixel
  writes always run on a timer tick, so there is exactly one repaint
  context.
- **A real bug found while building this:** `mouse::init()` runs
  before `fb::init()`, and the first tick used to clear the dirty flag
  even while the framebuffer was not mapped yet — the flag was consumed
  before the frame existed and the cursor never painted. Fix:
  `tick()` keeps the dirty flag set until `fb::ready()`.

### N.3 — Ring 3 syscalls 32–33 (13.3)

- `SYS_MOUSE_GET` (32) — `(buttons, x, y)` in `rdi`/`r10`/`r8`; copies
  the current button mask and position into user space with pointer
  validation (any kernel-space pointer returns −1) and clears the
  moved flag on success.
- `SYS_MOUSE_CURSOR` (33) — `(visible)` in `rdi`; shows or hides the
  cursor (the pixel work still happens on the next timer tick).
- W^X stays intact: user programs exchange positions and masks, never
  pointers into the frame.

### N.4 — Verified

- `tests/ring3_mouse_test.py`: boots the system, waits for the prompt,
  lets the timer ISR paint the default cursor, then reads the linear
  frame (boot record at `0x8F00` + `pmemsave`) and asserts the 6×6
  glyph pixel by pixel at the default position. It then runs an
  injected ring 3 program (against `hello.elf`) that exercises the
  good and bad-pointer paths of both syscalls and prints `MPASS`, and
  re-checks the glyph after the program ends.
- The headless QEMU environment has no PS/2 motion source, so motion
  itself is verified by construction (stream mode 1:1 signed deltas,
  overflow-flag drop, clamped absolute position); position, buttons,
  visibility and the framebuffer pixels are asserted for real.
- Kernel sizes: `kernel_raw.bin` is 114,840 bytes (limit 122,880) —
  `mouse.o` costs about 1.4 KiB of `.text` and the IRQ/syscall wiring
  is absorbed by the packed link (`.rodata` directly after `.text`)
  without touching the 240-sector budget.
- Budget fix found while wiring the mouse: the embedded demo ELFs
  incbin'd into kernel `.rodata` carried a 4 KiB gap per section
  (`user_link.ld` page-aligned `.rodata`/`.data`), so the large
  condvar/rwlock test injections pushed `.rodata` past the `.data`
  page boundary and the linked kernel grew past 122,880 bytes.
  `kernel/user_link.ld` now packs `.rodata` at 32-byte alignment
  right after `.text` (the kernel's ELF loader maps whole pages
  itself and its validator only checks `p_vaddr % p_align ==
  p_offset % p_align`, so that section gap was pure slack), while
  `.data`/`.bss` stay page-aligned in their own writable segment:
  packing them into the text section would produce one RWE segment
  and the loader's W^X check rejects it. `demo_hello.elf`
  shrank from 9112 to about 5144 bytes, the raw kernel dropped
  118,936 → 114,840, and the condvar/rwlock injections build again
  with headroom to spare. The PIE demo keeps its default link
  (linking the PIE with a custom -T script changed its file type and
  broke W^X); its layout was already near-minimal.

## Phase O — Graphics mode (Stage 14.1)

- `fb::enter_graphics_mode()` (called by the new `gfx` shell command)
  switches the active display from the VGA text console to the
  1024×768×32 VBE mode probed by Stage 2, using the Bochs/QEMU VBE
  DISPI register interface (index port `0x1CE`, data port `0x1CF`).
  It checks the DISPI ID (`0xB0C0` family), programs XRES/YRES/BPP/
  VIRT_WIDTH, enables graphics + linear framebuffer (`ENABLE = 0x41`),
  and verifies the read-back before touching any framebuffer pixel.
- On success the frame is cleared to the background color and rows
  0–63 become drawable: `fb::safe_first_row()` returns 0 in graphics
  mode and `SAFE_FIRST_ROW` (64) while the display is still in VGA
  text mode, so `put_pixel` and the ring 3 drawing syscalls unlock the
  whole 1024×768 frame. `fb::init()` still boots in VGA text mode
  (all existing tests read the `0xB8000` text console), so the switch
  is explicit through `gfx` and `fb::graphics_mode()` reports the state.
- Because legacy VGA text/font VRAM overlaps the top of the frame,
  `vga::clear` / `put_char` / `put_char_at` are suppressed while
  `fb::graphics_mode()` is true, preventing stale text writes from
  corrupting the linear frame. `mouse::mode_changed()` re-clamps the
  cursor to the new safe area and forgets its remembered background;
  `clamp_position()` now uses `fb::safe_first_row()`.
- Safe fallback: if the adapter has no Bochs VBE DISPI interface (ID
  mismatch) or rejects the mode/read-back, the enable bit is cleared
  and the display stays in VGA text mode with rows 0–63 still
  reserved; `gfx` prints a red "VBE graphics mode unavailable -
  staying in VGA text mode" message in the text console.
- The graphics welcome screen draws a full-width top bar (rows 0–23),
  white title text at (8,8) and yellow text at (8,40), which lives
  entirely in the formerly reserved rows 0–63.
- `tests/fb_graphics_test.py` boots the image, waits for `VenomOS>`,
  reads the boot framebuffer record at `0x8F00`, checks row 64 holds
  the background color, types `gfx`, and verifies:
  - QEMU `screendump` changes from a 720×400 VGA text PPM to a
    1024×768 PPM (the display really switched, not just guest memory),
  - the frame pixels (bar color at rows 0/23, background at row 24
    and bottom, white title pixels, yellow second-line pixels) and that
    shell output in graphics mode does not corrupt rows 24–47.
  A second case boots with `-vga cirrus` (no Bochs DISPI): `gfx` must
  print the fallback message in the VGA text console and the shell must
  keep working (`version`). Both cases PASS.
- Kernel size: `kernel_raw.bin` is 114,872 bytes (limit 122,880; +32
  bytes over Stage 13 due to the packed `.rodata` link and `-Os` on
  `fb.cpp`/`mouse.cpp`).
- Known limitation for now: the switch is one-way; while in graphics
  mode the VGA text console is hidden and shell output is paused until
  the framebuffer/window stages render a console/GUI into the frame.

## Phase P — Framebuffer improvements (Stage 14.2)

- `fb::init()` allocates a 3 MiB off-screen back buffer (`pitch * height`)
  frame-by-frame from the PMM and maps it page-by-page at
  `0xFFFF800000400000` with `PAGE_PRESENT | PAGE_WRITABLE | PAGE_NX`
  (kernel-only, shared through the same high-half page tables as the
  hardware frame). Every drawing call (`put_pixel`, `fill_rect`,
  `draw_line`, `draw_rect`, `draw_text`) renders into the back buffer.
  `fb::present()` / `fb::present_rect()` copy pixels from the back
  buffer into the hardware linear frame, clamped to
  `safe_first_row..height` so rows 0–63 are never touched while the
  VGA text console is active. If the allocation or mapping fails the
  kernel falls back safely to direct hardware writes and `present*` are
  no-ops (`fb::double_buffered()` reports the active mode).
- New drawing primitives: `fb::draw_line` (integer Bresenham with
  clipping through `put_pixel`) and `fb::draw_rect` (clamped four-edge
  outline). Ring 3 drawing syscalls now check `fb::safe_first_row()`
  (so rows 0–63 are allowed in graphics mode, still rejected in text
  mode) and flush only their own dirty rectangle via `present_rect`.
- The mouse cursor is painted/restored in the back buffer and flushes
  only its old and new 6×6 rectangles; the background-restore order was
  fixed (save background before painting the glyph) and the cursor
  erase uses the saved old position.
- `fb::init()` keeps `g_ready` false until the back buffer is allocated
  and the background fill is complete, so the timer ISR cannot paint
  (and consume its dirty flag) the mouse cursor before the frame is
  initialized.
- `fb::self_test()` (boot) verifies that a pixel written through
  `put_pixel` stays in the back buffer (hardware unchanged) until
  `present_rect` flushes it; `fb::double_buffer_self_test()` performs
  the same staging/restore check on demand from the new **`fbtest`**
  shell command, which also draws a red line, green diagonal line, blue
  rectangle outline and yellow filled rectangle into the back buffer
  and flushes only the 240×100 demo region.
- `tests/fb_doublebuffer_test.py` boots the image, verifies the demo
  region is background, types `fbtest`, requires the self-test PASS
  line, dumps the hardware framebuffer region with `pmemsave` and
  compares every pixel against the expected Bresenham line/rectangle
  drawing, and checks that pixels outside the partial `present_rect`
  stayed untouched.
- Kernel size: `kernel_raw.bin` is 118,968 bytes (limit 122,880; +4,096
  bytes over Stage 14.1). Existing `fb_graphics_test.py` still passes
  for both the DISPI switch and the `-vga cirrus` fallback.

## Phase Q — Mouse events (Stage 14.3)

- `kernel/mouse.hpp`: adds the fixed 20-byte `mouse::Event` ABI record
  (`uint8_t type, button, buttons, reserved` then `int32_t x, y, dx, dy`,
  checked with `static_assert`) and the event type constants
  `EVENT_MOVE = 1`, `EVENT_BUTTON_DOWN = 2`, `EVENT_BUTTON_UP = 3`, plus
  `poll_event(Event*)`.
- `kernel/mouse.cpp`: adds a 64-entry ring buffer (`event_queue`) filled
  only by IRQ 12 (`enqueue_event`, drops the newest event when full).
  `handle_irq()` now assembles the 3-byte PS/2 packet across interrupts
  (QEMU raises IRQ 12 once per byte; the first byte is resynchronized on
  its always-1 bit 3), checks both overflow bits (0x40/0x80) and decodes
  the 9-bit signed deltas from the sign bits in byte 1. Each packet
  appends an `EVENT_MOVE` with its deltas and new clamped position; every
  button bit that changed appends an `EVENT_BUTTON_DOWN`/
  `EVENT_BUTTON_UP` with the `BUTTON_*` bit, the live post-event mask and
  zero deltas. `poll_event()` dequeues the oldest record inside a brief
  CLI/STI critical section (restoring IF only if it was set).
- `kernel/interrupts.cpp` PIC masks: `remap_pic()` previously wrote
  `0xFC`/`0xFD`, which masked the master IRQ2 cascade and only unmasked
  slave IRQ9 - IRQ12 never reached the CPU, so mouse bytes were being
  consumed by the keyboard poll path as scancodes. It now writes `0xF8`
  (IRQ0, IRQ1 and IRQ2 cascade) to the master and `0xEF` (IRQ12 only)
  to the slave.
- `mouse::init()` now uses the standard i8042 port 2 sequence instead of
  the earlier `0xFF`/`0xA9` diagnostics: enable port 2 (`0xA8`), read
  the controller config (`0x20`), set bit 1 (port 2 IRQ) and clear bit 5
  (port 2 clock disable), write it back (`0x60`), then send mouse
  `0xF6` (set defaults: stream mode, 1:1, 3-byte packets) and `0xF4`
  (enable reporting) through `0xD4` and wait for each `0xFA` ACK. Stale
  bytes are drained before config reads and mouse commands so the ACK
  left by `keyboard::init()`'s enable-scanning command is not mistaken
  for the controller config byte (which previously disabled keyboard
  IRQ1).
- `kernel/interrupts.cpp`: adds `SYS_MOUSE_POLL = 34`: `(user Event*
  out)` -> `1` when an event was copied, `0` when the queue is empty,
  `-1` when the mouse is not ready or `usercopy` rejects the 20-byte
  destination. `SYS_MOUSE_GET` (32) and `SYS_MOUSE_CURSOR` (33) are
  unchanged.
- `tests/ring3_mouse_event_test.py`: injects a ring 3 program into
  `hello.elf` that checks `mouse_poll` rejects NULL and an unmapped
  pointer with `-1`, then polls until QEMU HMP `mouse_move 20 10`,
  `mouse_button 1` and `mouse_button 0` arrive: it verifies the
  `EVENT_MOVE` has a non-zero delta and that `mouse_get` agrees the
  cursor moved, then checks the left-button down (`buttons` bit set) and
  up (bit clear) events, prints `EPASS` and continues into the demo.
  The host waits for the shell's `Loading hello.elf` line and `EPASS`
  rather than the program's `EPROG` banner because shell and process
  console writes may interleave on the VGA text console; mouse events
  are safe to send before the process polls because the kernel queue
  buffers them.
- Kernel size: `kernel_raw.bin` is 118,968 bytes (limit 122,880; same
  raw size as Stage 14.2).

## Phase R — Window management (Stage 14.4)

- `kernel/window.hpp` / `kernel/window.cpp`: fixed pool `MAX_WINDOWS = 8`
  (BSS, slots 1..8; 0 means none), `window::Info` fixed 24-byte ABI
  (`id, x, y, w, h, active`), `create`, `move`, `close`, `set_active`,
  `active` and `info`. Creation requires `fb::ready()`, non-zero fitting
  geometry, clamps the position into the framebuffer, and auto-activates
  the new window. `move` clamps the position. Closing the active window
  falls back to the highest remaining id (0 if none). Closed slots are
  reused inside the pool.
- `kernel/interrupts.cpp`: syscalls 35..40: `SYS_WIN_CREATE` (35),
  `SYS_WIN_MOVE` (36), `SYS_WIN_CLOSE` (37), `SYS_WIN_ACTIVE` (38),
  `SYS_WIN_GET_ACTIVE` (39), `SYS_WIN_INFO` (40). `win_info` validates
  the 24-byte user destination with `usercopy::validate_user_range` and
  copies the record with `copy_to_user`.
- No drawing, Z-order or shell command yet (deferred to Stage 14.5).
- `tests/ring3_window_test.py`: injects a ring 3 program into
  `hello.elf` and checks all six syscalls: invalid ids, geometry
  rejection, clamping, pool full, slot reuse, active fallback, the
  24-byte `Info` layout and pointer validation. The temporary build tree
  keeps the PIE demo uninjected and zeroes the embedded PIE demo blob
  (`demo_pie_hello_blob.asm`) so the injected ET_EXEC blob fits in the
  kernel `.rodata` page.
- Other injection tests in `tests/ring3_*_test.py` also zero the embedded
  PIE demo blob (`demo_pie_hello_blob.asm`) in their temporary build
  trees so their injected `hello.elf` programs stay within the kernel
  budget; PIE loading itself is still covered by
  `tests/ring3_pie_test.py`.
- Kernel size: `kernel_raw.bin` is 118,968 bytes (limit 122,880);
  `.rodata` ends at `0x11c92c` and page-aligned `.data` starts at
  `0x11d000`, so the window code fits in the existing raw image.

## Phase S — Window compositor (Stage 14.5)

- `kernel/window.hpp` / `kernel/window.cpp`: new `window::compose()` (no-op
  unless the framebuffer is ready and in VBE graphics mode) and internal
  `draw_window()`. `compose()` fills the desktop (`0x00102040`), draws
  inactive windows in ascending id order, draws the active window last so
  focus is the top of the Z-order, calls `fb::present()`, then marks the
  mouse state dirty with `mouse::mode_changed()` so the timer ISR repaints
  the cursor above the new frame.
- Each window is filled with its body color and, when at least 2×2, gets a
  1px border and a clipped 16px title bar labeled `Window N` (text drawn
  when the title area is at least 72px wide). Active and inactive windows
  use distinct border, title, body and text colors.
- Successful `create`, `move`, `close` and `set_active` calls recompose;
  `kernel/shell.cpp` `gfx` calls `compose()` when a window exists, otherwise
  keeps the Stage 14.1 welcome screen. No new syscalls; the six `win_*`
  syscalls are unchanged, and window metadata still works without drawing in
  VGA text mode.
- `tests/window_compositor_test.py`: injects a ring 3 program that hides
  the cursor, creates two overlapping windows and makes window 1 active,
  then verifies (via framebuffer physical memory) that nothing was drawn in
  text mode, that the active window covers the inactive one, the palette
  and active title text, and a second run of the program exercises live
  recomposition after `move`, `active` and `close` in graphics mode.
- Kernel size: `kernel_raw.bin` is still 118,968 bytes (limit 122,880).

## Phase T — GUI toolkit (Stage 15)

- `kernel/widget.hpp` / `kernel/widget.cpp`: fixed BSS pool of 16 widgets
  (ids 1–16, id 0 = none) attached to windows. A widget stores owner window
  id, client-relative `x`/`y` (inside the 1px border and below the 16px
  title bar), type (`1` = label, `2` = button), `w`/`h`, pressed flag and a
  24-byte NUL-terminated caption. Fixed ABI structs: 48-byte `widget::Spec`
  for creation and 20-byte `widget::Event` for clicks.
- Validation: `create()` requires an existing window, a valid type, `x`/`y`
  non-negative, `w`/`h` at least 8, and the widget rectangle fully inside the
  window's client area (`window::client_rect()`). Closing a window calls
  `widget::close_window()` to free its widgets and clear pressed state.
- Drawing: `window::draw_window()` calls `widget::draw()` at the client
  origin, so widgets recompose in the same pass as window decorations.
  Labels draw clipped text using the active/inactive window text color
  (transparent background); buttons fill `0x003A6EA5` (pressed
  `0x001B3A5C`), outline `0x00D0D7DE`, and draw a white caption inset 4px.
  `create`, `set_text`, `close` and mouse-driven state changes call
  `window::compose()`.
- New syscalls: `SYS_WIDGET_CREATE` (41), `SYS_WIDGET_SET_TEXT` (42),
  `SYS_WIDGET_CLOSE` (43) and `SYS_GUI_POLL` (44) in
  `kernel/interrupts.cpp`; pointer arguments are validated and copied with
  `usercopy`, captions are truncated to 23 characters and forced
  NUL-terminated.
- Event loop (Stage 15.2): `widget::poll()` drains `mouse::poll_event()`.
  On left-button down it finds the topmost window at the pointer (active
  window first, otherwise highest id), activates it if needed, marks any
  button under the pointer pressed and recomposes. On left-button up it
  clears pressed state, emits a click event only if the same window is still
  topmost and the same button is under the pointer, and recomposes. Right
  and middle buttons are ignored.
- `kernel/shell.cpp` is now compiled with `-Os`, and `window.cpp` /
  `widget.cpp` use `-Os`, keeping the kernel inside the 122,880-byte budget.
- Tests: `tests/ring3_widget_test.py` injects a ring 3 program that exercises
  widget creation, validation rejections, slot reuse, rendering, caption
  updates and live recomposition after a window move;
  `tests/ring3_gui_event_test.py` injects overlapping windows with buttons,
  clicks through QEMU HMP, and checks topmost-window targeting, pressed and
  released pixels, event fields `(type=1, widget/window id, screen x/y)` and
  live caption/label updates.
- Kernel size: `kernel_raw.bin` is 118,968 bytes (limit 122,880), unchanged
  from Stage 14.5 after the `-Os` adjustments.

## Phase U — First GUI app (Stage 16)

- `kernel/gui_app.asm`: hand-written ring 3 program linked as a stripped
  static PIE (`build/gui.elf`, 1,792 bytes, linked with `-pie -static
  --no-dynamic-linker -z noexecstack -s`, no relocations) and embedded into
  the kernel with `kernel/gui_app_blob.asm`. The kernel seeds it into
  VenomFS as `gui.elf` on every boot. All mutable state lives on the user
  stack (no `.data`/`.bss`), keeping the blob within the kernel `.rodata`
  page and the 240-sector budget.
- The app creates a window at (100,100) size 400×220 through syscall 35,
  builds widget specs on the stack from `.rodata` templates (patching the
  created window id) and calls `widget_create` (41) for two labels
  (`Stage 16 GUI`, `Clicks: 0`) and two buttons (`Click me`, `Quit`). The
  window placement puts the increment button under the default pointer
  position (160,200).
- Event loop: calls `gui_poll` (44), sleeps one tick when idle, ignores
  non-click events and routes click events by widget id. Clicking
  `Click me` increments a stack counter (0–99), formats it into a 24-byte
  stack string buffer ("Clicks: N") and calls `widget_set_text` (42), which
  recomposes live. Clicking `Quit` calls `win_close` (37) and exits with
  code 0; creation failures close any created window and exit with code 1.
- `Makefile` builds `build/gui.elf` and `build/gui_app_blob.o`; the blob
  object is linked into the kernel image. `kernel/kernel.cpp` writes
  `gui.elf` into VenomFS next to `hello.elf` and `hellopie.elf`.
- `tests/gui_app_test.py`: boots QEMU with the normal build, runs
  `run gui.elf` then `gfx`, verifies the window/labels/buttons via
  framebuffer pixels, clicks `Click me` twice (pressed color while held,
  released color and changed label rows after each click), moves the pointer
  to `Quit`, checks its pressed state, and verifies the window closes to the
  desktop background after release.
- Kernel size: `kernel_raw.bin` is still 118,968 bytes (limit 122,880);
  `.rodata` ends 224 bytes before the page-aligned `.data` boundary.

## Phase V — Desktop startup (Stage 17.1)

- `kernel/desktop.cpp/.hpp`: boot-mode selection. The first token of the
  VenomFS `boot.cfg` file selects the mode; only `gui` (case-insensitive,
  followed by whitespace or end of file) selects GUI mode. A missing
  `boot.cfg`, an unreadable file, an empty file or any other token keeps
  the default CLI mode.
- `kernel_main()` calls `desktop::startup()` right before `shell::init()`.
  In GUI mode the kernel requires the mapped framebuffer and the seeded
  `gui.elf`, calls `fb::enter_graphics_mode()` (one-way VBE DISPI switch;
  unavailable adapters fail cleanly), then launches `gui.elf` with
  `process::run()` so the app runs as a normal ring 3 child while the
  kernel loop, shell and multitasking continue.
- Any failure (framebuffer unavailable, `gui.elf` missing, VBE mode switch
  failed, launch failed) prints a message on the VGA text console and the
  system stays in CLI mode, so CLI recovery is always available.
- `Makefile`: `kernel/desktop.o` is built with `-Os`; `kernel.cpp` is
  now also compiled with `-Os` (it previously had no `-Os` flag) to keep
  the kernel inside the 122,880-byte budget once the desktop code was
  added.
- `tests/desktop_startup_test.py`: default CLI boot (no `boot.cfg`), CLI
  persistence via `write boot.cfg cli`, persistence of `write boot.cfg gui`
  plus reboot -> automatic graphics switch, automatic `gui.elf` launch with
  interactive window/counter/Quit checks, and the `-vga cirrus` graphics
  failure with the CLI shell still working.

## Phase W — Desktop Shell (Stage 17.2)

- `kernel/desktop.asm`: the desktop shell, a hand-written ring 3 program
   linked as a stripped static PIE (no `.data`/`.bss`; all live state in
   callee-saved registers and on the stack), built by the Makefile into
   `build/desktop.elf` and embedded into the kernel via
   `kernel/desktop_blob.asm`. At boot `kernel_main()` seeds it into VenomFS
   as `desktop.elf` (alongside `gui.elf`).
- It is launched by the `desktop` token in `boot.cfg`: the kernel enters VBE
   1024×768×32 graphics (reusing the Stage 17.1 `desktop::startup()` path)
   and runs `desktop.elf` with `process::run()`. The shell itself is a normal
   ring 3 task, so it coexists with the shell loop and other apps under the
   scheduler.
- The shell uses only the Stage 14/15 GUI syscalls. It opens a thin bottom
   taskbar window (1024×56) carrying a `VenomOS` label and a `Launcher`
   button; the desktop background is the compositor's desktop fill (the
   taskbar is thin so it does not cover it). Clicking `Launcher` opens one
   launcher window (guarded so it cannot be opened twice, which would exhaust
   the 8-window pool) with buttons for the apps the shell knows about
   (`gui.elf`, `hello.elf`, and a deliberate `missing.elf`).
- Clicking an app button calls the `spawn` syscall (9). On success the app
   runs as its own ring 3 child; on failure the clicked button's caption is
   set to `Failed` (via `widget_set_text`, 42) and the shell's `gui_poll`
   (44) event loop keeps running. The shell never exits while other apps are
   running — process isolation is preserved because each app is a separate
   task in its own address space.
- `Makefile`: the `desktop.elf` / `desktop_app_blob.o` build targets, and
   `-Os` on `task_stress.o`, `process.o` and `elf.o` keep the kernel inside
   the 122,880-byte budget with the 1.8 KiB `desktop.elf` blob embedded
   (the raw kernel measures 110,784 bytes after the change).
- `tests/desktop_shell_test.py`: boots with `write boot.cfg desktop`, verifies
   the taskbar (label + `Launcher`) and the launcher window render, that
   launching `gui.elf` shows its window while the shell's taskbar stays on
   screen, that a `missing.elf` launch marks the button `Failed` without
   killing the shell, and the `-vga cirrus` graphics-failure fallback.

## Phase X — Window management (Stage 17.3)

- `kernel/window.hpp` / `kernel/window.cpp`: interactive chrome shared by
  every GUI task. Regular windows with a large enough title bar draw a
  12×12 close button (`X`, pressed fill) at the right end; clicking its title
  bar outside the close box activates and starts a live drag (clamped to the
  screen); releasing over the same close box closes the window, and a
  missing button release cancels the interaction. Each slot gains `flags`
  (`FLAG_FIXED = 1` disables drag and hides the close button, reset on
  create/close); new API: `set_flags()`, `topmost()` and
  `chrome_down()`/`chrome_move()`/`chrome_up()`. Closing a window frees its
  metadata and widgets but does not notify or terminate its owning process.
- `kernel/widget.cpp`: `poll()` passes `EVENT_MOVE` to `chrome_move()` and
  routes left-button down/up through `chrome_down()`/`chrome_up()` before
  widget handling, so chrome works regardless of which task polls `gui_poll`
  (44); uses `window::topmost()` for hit-testing.
- `kernel/interrupts.cpp`: `SYS_WIN_SET_FLAGS = 45` (`rdi` = id, `rsi` =
  flags) → `0` or `-1` for an unknown id.
- `kernel/desktop.asm`: marks the taskbar fixed via syscall 45 right after
  creating it, and its idle loop checks `SYS_WIN_INFO` (40) for the launcher
  window id so a user-closed launcher can be reopened by `Launcher`.
- Read-only syscall self-test (`tests/ring3_window_test.py`) covers syscall
  45 (unknown id `-1`; valid id accepts `FLAG_FIXED`/`0`).
- `tests/desktop_window_test.py`: end-to-end checks that the taskbar has no
  close button and cannot be dragged, the launcher close button renders and
  closes (with pressed feedback), dragging the launcher moves it live,
  closing makes the taskbar active and `Launcher` reopens the launcher at
  its original position, and closing the spawned `gui.elf` window via its
  close button leaves the shell running.
- Kernel size: `kernel_raw.bin` is 114,880 bytes (limit 122,880; previously
  110,784 before Stage 17.3).

## Mouse Y-axis fix (Issue #109)

- Root cause: PS/2 mouse packets encode signed Y deltas with positive
  meaning physical up, while framebuffer/screen Y increases downward.
  `mouse::handle_packet()` added the raw packet delta to `g_y` and queued
  the raw delta in `mouse::Event`, inverting vertical movement for the
  cursor, `mouse_get`, `mouse_poll` and window/widget hit-testing.
- Fix (`kernel/mouse.cpp`): negate the decoded packet Y delta before adding
  it to `g_y` and before enqueuing `mouse::Event`; horizontal deltas are
  unchanged. `mouse.hpp` documents `dy` as screen-space (positive = down).
- Tests: new `tests/mouse_direction_test.py` drives QEMU HMP `mouse_move` in
  graphics mode and checks framebuffer cursor pixels for UP/DOWN/LEFT/RIGHT
  plus all four clamped screen edges and old-position restore.
  `tests/ring3_mouse_event_test.py` now asserts exact deltas
  (`mouse_move 20 10` -> `dx=20`, `dy=10`, position `(180,210)`), and
  `tests/gui_app_test.py` checks the cursor lands at the corrected Y
  coordinate (351,207) on the Quit button. `ring3_mouse_test.py`,
  GUI/compositor/framebuffer regressions and `make check-clean` pass;
  physical-mouse verification remains outstanding, so Issue #109 stays open.

## Folder structure
```
VenomOS/
├── boot/
│   ├── stage1.asm, stage2.asm, disk.asm, print.asm, a20.asm,
│   │   gdt.asm, mmap.asm, cpu_check.asm
├── kernel/
│   ├── kernel_entry.asm, kernel.cpp/.hpp, vga.cpp/.hpp,
│   │   interrupts.asm/.cpp/.hpp, keyboard.cpp/.hpp, shell.cpp/.hpp,
│   │   mouse.cpp/.hpp, window.cpp/.hpp, widget.cpp/.hpp,
│   │   desktop.cpp/.hpp,
│   │   snake.cpp/.hpp, pmm.cpp/.hpp, paging.cpp/.hpp, heap.cpp/.hpp,
│   │   ring3.cpp/.hpp, usercopy.cpp/.hpp, user_program.asm,
│   │   user_program_blob.asm, stack_overflow_program.asm,
│   │   stack_overflow_program_blob.asm,
│   │   task.cpp/.hpp, scheduler.cpp/.hpp, task_switch.asm,
│   │   sync.cpp/.hpp, syncobj.cpp/.hpp, fd.cpp/.hpp,
│   │   ata.cpp/.hpp, fs.cpp/.hpp,
│   │   process.cpp/.hpp, elf.cpp/.hpp, demo_elf.asm,
│   │   demo_piething.asm, demo_hello_blob.asm,
│   │   demo_pie_hello_blob.asm, gui_app.asm, gui_app_blob.asm,
│   │   desktop.asm, desktop_blob.asm,
│   │   user_link.ld, linker.ld
├── tools/        (host-side: mkvenomfs.py, mkvenomfs_test.py,
│   │   mkfat32.py, fatroot/)
├── tests/        (QEMU end-to-end and host-side test scripts)
├── include/
│   ├── io.hpp, stdint.hpp, stddef.hpp
├── docs/         (ARCHITECTURE.md, ROADMAP.md, STEP-BY-STEP.md)
├── build/        (generated, not committed)
├── Makefile
└── README.md
```

## Building (Windows host)
Install a real **x86_64-elf** cross-compiler and put its `bin/` folder
on your `PATH`, ahead of any MSYS2/MinGW `bin/` folder. Also install
NASM, `make`, and QEMU.

```
make clean
make all
make run
```
Boots a 16MB disk image as an IDE hard disk (not a floppy). The first
boot ever on a fresh image auto-formats VenomFS; later boots (as long
as you don't `make clean` the image away) see the same disk and keep
whatever files you've created.

## Shell commands
`help`, `clear`, `version`, `whoami`, `snake`, `meminfo`, `memtest`,
`tasks` (spawns two preemptively-scheduled counter tasks on rows
20/21 - the shell stays fully usable while they run), `usermode`
(spawns the Ring 3 demo as its own task - the shell keeps running
immediately, and resumes normally after the demo's task is terminated
by its deliberate fault), `stackoverflow` (spawns a Ring 3 task that
overflows its stack into the guard page and is terminated), `ls`,
`cat <file>`, `write <file> <text>`,
`rm <file>`, `run <file>` (parses a real ELF64 executable from
VenomFS, maps every `PT_LOAD` segment into its own isolated address
space, and runs it as a genuine process - try `run hello.elf`),
**`ps`** (lists every live PCB: PID, PPID, state, name, exit code for
zombies), **`wait`** (blocks until any child of the shell exits,
reaping it and reporting its exit code), **`sleep <ticks>`** (puts the
shell task itself to sleep for real, ~18 ticks/second), **`sync`**
(runs the kernel synchronization self-test), **`gfx`** (switches the
display from VGA text to VBE 1024×768×32 graphics via the VBE DISPI
ports and draws a welcome screen; safe fallback to VGA text if DISPI
is unavailable), **`fbtest`** (runs the back-buffer staging self-test
and draws a line/rectangle demo through `present_rect`).

## Honesty notes (kept here on purpose)
- `kernel_main()` waits using the real hardware timer while the
  genuine boot log (from actual Real Mode/Protected Mode/Long Mode
  execution) stays on screen, rather than clearing it and reprinting a
  fabricated copy.
- `paging::self_test()` and the `memtest` shell command are real,
  functional tests (allocate, write a pattern, read it back, compare)
  - not hardcoded "PASS" strings.
- `handle_syscall()`'s `SYS_WRITE` dereferences the ring-3-supplied
  pointer directly, without the "copy_from_user" validation a real
  kernel would use to stop user code tricking the kernel into reading
  arbitrary memory. Documented in `interrupts.cpp` as a deliberately
  scoped simplification (the only ring 3 code that exists is
  VenomOS's own demo program), not silently skipped.
  **Superseded:** `SYS_WRITE` now copies the buffer with
  `usercopy::copy_from_user()`, which checks that every page is present
  and user-accessible before reading it, and rejects bad pointers with
  `-1`. A boot self-test (`usercopy::self_test()`) covers the rejection
  paths.
- Multitasking is kernel-thread-only (shared address space) with a
  single shared `TSS.RSP0` - see "Scope, stated honestly" under
  Multitasking above.
  **Superseded:** processes now have private address spaces and
  per-task `RSP0`. Kernel threads still share the kernel address space.

## Verified (this session)
- Full clean build with zero errors.
- E820 detection, PMM stats, paging self-test, heap alloc/free, the
  full Ring 3 transition, and multitasking were all exercised via
  actual simulated keystrokes (QEMU monitor `sendkey`) and confirmed
  by reading the VGA text buffer back - not just assumed from source
  inspection.
- The Ring 3 demo's success was independently cross-checked via CPU
  exception logging (`-d int`) and raw physical-memory dumps of the
  TSS/GDT bytes while debugging three real bugs found along the way
  (see the Ring 3 section above) - not just the on-screen messages.
- **`tasks`**: spawned two counter tasks, confirmed both counters
  advancing with different values at a snapshot mid-run (proving real
  interleaving, not sequential execution), confirmed `help` executes
  correctly *while they're still running* (shell responsiveness under
  preemption), and confirmed both cleanly print `(done)` and terminate
  after their loop.
- **`usermode` + multitasking integration**: spawned the Ring 3 demo
  as a task, queued a `help` keystroke immediately after, and watched
  `help`'s actual command output appear *after* the fault-handling
  messages - direct proof the shell task resumed normally post-fault,
  fulfilling the promise made in the original Ring 3 section.
- **VenomFS**: confirmed the boot-medium switch (floppy → 16MB IDE
  disk) needed no bootloader changes; confirmed `write`/`ls`/`cat`/`rm`
  all work correctly including "File not found" for nonexistent names;
  confirmed data **survives a full VM restart from the same disk
  image**, the strongest evidence a filesystem is genuinely
  disk-backed rather than an in-memory illusion.
- `memtest`, `meminfo`, `usermode`, and `snake` regression-tested again
  after the filesystem work to confirm nothing else broke.
- **Process Loading & ELF Loader**: confirmed via `readelf -h`/`-l` on
  the standalone-built demo executable that it's a genuine `ET_EXEC`
  ELF64 file with two separate `PT_LOAD` segments before ever
  embedding it in the kernel. `ls` confirmed `hello.elf` (seeded at
  boot) is really on VenomFS. `run hello.elf` showed the shell prompt
  return *immediately* (non-blocking, same pattern as `usermode`),
  then the process's own message - "Hello from a genuine ELF64
  executable - parsed, loaded, and run by VenomOS's own ELF loader!" -
  appeared via a real `SYS_WRITE` syscall from inside its isolated
  address space, followed by a clean `SYS_EXIT`. **A real bug was
  found and fixed along the way**: the first attempt based the demo
  executable at the traditional `0x400000`, which collides with the
  kernel's shared low-1GB identity map (huge pages) every process
  address space borrows - `paging::map_page_in()` correctly refused
  rather than corrupting anything, `run` reported "Failed to map a
  segment" honestly, and the fix (basing user executables at `0x40000000`
  instead) was verified by rerunning in QEMU, not just reasoned about.
  `whoami`, `memtest`, and `usermode` regression-tested again
  afterward to confirm nothing else broke.
- **Phase A (hardened validation)**: `process::self_test()`'s 16
  malformed-file cases plus the valid baseline all confirmed at boot
  (`ELF loader self-test: PASS`). Additionally verified interactively:
  wrote a plain-text file named `notreal.elf` and ran it - correctly
  rejected (`"File too small to contain an ELF header."`) rather than
  crashing, and the shell immediately ran the real `hello.elf`
  correctly right afterward, proving a rejection leaves nothing in a
  bad state. `whoami`, `memtest`, `usermode`, and `meminfo`
  regression-tested again after this work to confirm nothing else broke.
- **Phase B (process lifecycle)**: the full `ps`/`run`/`wait`/`ps`
  sequence above confirmed PID assignment, parent linkage, the
  RUNNING/READY/ZOMBIE states, and a real exit code (42) surviving the
  whole `SYS_EXIT` → Zombie → `wait_for_child()` → Dead pipeline
  intact. `sleep <ticks>` confirmed the shell task genuinely pauses
  and resumes on its own via the scheduler's per-tick wake check, with
  no input needed. A real bug (idle task wrongly parented to the
  shell, causing `wait` to block forever with nothing actually
  spawned) was caught by running exactly that scenario, not just by
  code review - fixed and reverified. `memtest`, `usermode` (now
  exercising the `-1` fault exit code), and `whoami` regression-tested
  again afterward.

## Next phase ideas (not started)
Dynamic linking (the last remaining Executables item, after Phase K's
PIE/ET_DYN support and Phase L's host-staging tool), or growing
VenomFS toward directories and chained allocation beyond 4 extents
per file.

NX enforcement and syscall pointer validation, which earlier versions
of this list named, are done. See [ROADMAP.md](ROADMAP.md) for the
current plan.
