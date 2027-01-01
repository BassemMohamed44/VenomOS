#!/usr/bin/env python3
"""Boot VenomOS in QEMU and verify the Stage 14.5 window compositor.

An injected ring 3 program hides the mouse cursor and creates two overlapping
windows (ids 1 and 2), then makes window 1 active. The host switches to VBE
graphics mode with the `gfx` shell command and checks the composited frame:

  - nothing is rendered while the display is still in VGA text mode,
  - the active window (id 1) is drawn last and covers the inactive window (2)
    in their overlapping region,
  - the active/inactive borders, title bars and bodies use their palette,
  - the active title text ("Window 1") is actually rendered,
  - the desktop background fills the rest of the screen.

Prints CPASS/CFAIL from ring 3 to prove setup succeeded before `gfx`.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BG = 0x00102040
ACTIVE_BORDER = 0x00FFFFFF
INACTIVE_BORDER = 0x007A8494
ACTIVE_TITLE = 0x002D6FB7
INACTIVE_TITLE = 0x00343B48
ACTIVE_BODY = 0x001E3A5F
INACTIVE_BODY = 0x00151F2E
ACTIVE_TEXT = 0x00FFFFFF

INJECTED = """
    ; --- Stage 14.5 compositor test setup (injected at _start).
    cld

    ; Hide the cursor so timer repaints do not perturb pixel checks.
    xor edi, edi
    mov eax, 33
    int 0x80

    ; First run creates the scene; a second run (after `gfx`) exercises the
    ; live update path: move window 1, activate window 2, close active 2.
    mov eax, 39
    int 0x80
    test rax, rax
    jnz .live

    ; Window 1: (100,100,300,200), later made active.
    mov edi, 100
    mov esi, 100
    mov edx, 300
    mov r10d, 200
    mov eax, 35
    int 0x80
    cmp rax, 1
    jne .fail

    ; Window 2: (200,150,300,200), initially active then demoted.
    mov edi, 200
    mov esi, 150
    mov edx, 300
    mov r10d, 200
    mov eax, 35
    int 0x80
    cmp rax, 2
    jne .fail
    mov edi, 1
    mov eax, 38
    int 0x80
    test rax, rax
    jnz .fail
    jmp .pass

.live:
    cmp rax, 1
    jne .fail
    mov edi, 1
    mov esi, 600
    mov edx, 450
    mov eax, 36
    int 0x80
    test rax, rax
    jnz .fail
    mov edi, 2
    mov eax, 38
    int 0x80
    test rax, rax
    jnz .fail
    mov edi, 2
    mov eax, 37
    int 0x80
    test rax, rax
    jnz .fail
    mov eax, 39
    int 0x80
    cmp rax, 1
    jne .fail

.pass:
    lea rdi, [rel .ok]
    mov esi, 6
    mov eax, 1
    int 0x80
    jmp .done

.fail:
    lea rdi, [rel .bad]
    mov esi, 6
    mov eax, 1
    int 0x80
    mov edi, 99
    xor eax, eax
    int 0x80

.done:

    section .rodata
    .ok:  db "CPASS", 10
    .bad: db "CFAIL", 10

    section .text
"""


def screen(qemu, work):
    dump = os.path.join(work, "vga.bin")
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(b"pmemsave 0xb8000 4000 vga.bin\n")
    qemu.stdin.flush()
    for _ in range(50):
        time.sleep(0.1)
        if os.path.exists(dump) and os.path.getsize(dump) == 4000:
            with open(dump, "rb") as f:
                data = f.read()
            return "\n".join(data[i:i + 160:2].decode("cp437").rstrip()
                             for i in range(0, 4000, 160))
    return ""


def wait_until(qemu, work, predicate, seconds=60):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen(qemu, work)
        if predicate(last):
            return True, last
        time.sleep(0.2)
    return False, last


def dump_mem(qemu, work, phys, size, name="comp.bin"):
    dump = os.path.join(work, name)
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(f"pmemsave {hex(phys)} {size} {name}\n".encode())
    qemu.stdin.flush()
    for _ in range(50):
        time.sleep(0.1)
        if os.path.exists(dump) and os.path.getsize(dump) == size:
            with open(dump, "rb") as f:
                return f.read()
    return b""


def read_pixel(qemu, work, phys, pitch, x, y):
    data = dump_mem(qemu, work, phys + y * pitch + x * 4, 4)
    if len(data) != 4:
        return None
    return struct.unpack("<I", data)[0]


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.09)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def run_case(work):
    tree = os.path.join(work, "compositor")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    asm = os.path.join(tree, "kernel", "demo_elf.asm")
    with open(asm, newline="") as f:
        source = f.read()
    with open(asm, "w", newline="") as f:
        f.write(source.replace("_start:", "_start:\n" + INJECTED, 1))
    # Keep the PIE demo uninjected and zero the embedded PIE blob in this
    # temp tree so the injected program fits the kernel .rodata page.
    with open(os.path.join(tree, "kernel", "demo_pie_elf.asm"), "w",
              newline="") as f:
        f.write(source)
    with open(os.path.join(tree, "kernel", "demo_pie_hello_blob.asm"), "w",
              newline="") as f:
        f.write("\n".join([
            "section .rodata",
            "",
            "global demo_pie_hello_start",
            "global demo_pie_hello_end",
            "",
            "demo_pie_hello_start:",
            "demo_pie_hello_end:",
            "",
            "section .note.GNU-stack noalloc noexec nowrite progbits",
        ]))
    mk_path = os.path.join(tree, "Makefile")
    with open(mk_path, newline="") as f:
        makefile = f.read()
    nl = "\r\n" if "\r\n" in makefile else "\n"
    old_rule = (
        "$(BUILD_DIR)/demo_hello_pie.elf: $(BUILD_DIR)/demo_elf_obj.o | $(BUILD_DIR)\n"
        "\t$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack -o $(BUILD_DIR)/demo_hello_pie.elf $(BUILD_DIR)/demo_elf_obj.o"
    ).replace("\n", nl)
    new_rule = (
        "$(BUILD_DIR)/demo_pie_elf_obj.o: $(KERNEL_DIR)/demo_pie_elf.asm | $(BUILD_DIR)\n"
        "\t$(ASM) -f elf64 $(KERNEL_DIR)/demo_pie_elf.asm -o $(BUILD_DIR)/demo_pie_elf_obj.o\n\n"
        "$(BUILD_DIR)/demo_hello_pie.elf: $(BUILD_DIR)/demo_pie_elf_obj.o | $(BUILD_DIR)\n"
        "\t$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack -o $(BUILD_DIR)/demo_hello_pie.elf $(BUILD_DIR)/demo_pie_elf_obj.o"
    ).replace("\n", nl)
    if old_rule not in makefile:
        return False, "PIE demo Makefile rule not found"
    with open(mk_path, "w", newline="") as f:
        f.write(makefile.replace(old_rule, new_rule, 1))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stdout + "\n" + built.stderr

    qemu = subprocess.Popen(
        ["qemu-system-x86_64",
         "-drive", "format=raw,file=build/venomos.img,if=ide",
         "-display", "none", "-serial", "none", "-monitor", "stdio", "-no-reboot"],
        cwd=tree, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    try:
        ok, shot = wait_until(qemu, tree, lambda s: "VenomOS>" in s, 90)
        if not ok:
            return False, "no shell prompt:\n" + shot

        rec = dump_mem(qemu, tree, 0x8F00, 20, "rec.bin")
        if len(rec) != 20:
            return False, "pmemsave failed for boot framebuffer record"
        magic, phys, width, height, pitch, bpp, fb_ok, mode = struct.unpack(
            "<IIHHHBBH", rec[:18])
        if magic != 0x31424656 or fb_ok != 1 or width != 1024 or height != 768 or bpp != 32:
            return False, "bad boot framebuffer record: " + rec.hex()

        type_line(qemu, "run hello.elf")
        ok, shot = wait_until(
            qemu, tree, lambda s: "CPASS" in s or "CFAIL" in s, 30)
        if not ok or "CPASS" not in shot or "CFAIL" in shot:
            return False, "compositor setup failed:\n" + shot

        # Windows exist, but the display is still VGA text: no compositing.
        before = read_pixel(qemu, tree, phys, pitch, 250, 200)
        if before != BG:
            return False, f"window rendered in text mode: {before!r}, expected {BG:#x}"

        type_line(qemu, "gfx")
        deadline = time.time() + 30
        got = None
        while time.time() < deadline:
            got = read_pixel(qemu, tree, phys, pitch, 250, 200)
            if got == ACTIVE_BODY:
                break
            time.sleep(0.2)
        if got != ACTIVE_BODY:
            return False, (f"compositor did not draw active window: "
                           f"pixel(250,200) = {got!r}, expected {ACTIVE_BODY:#x}")

        checks = [
            ((0, 0), BG, "desktop top-left"),
            ((1023, 767), BG, "desktop bottom-right"),
            ((600, 500), BG, "desktop outside windows"),
            ((250, 200), ACTIVE_BODY, "active window over overlap"),
            ((150, 250), ACTIVE_BODY, "active window body"),
            ((380, 110), ACTIVE_TITLE, "active title bar"),
            ((100, 100), ACTIVE_BORDER, "active top-left border"),
            ((399, 299), ACTIVE_BORDER, "active bottom-right border"),
            ((480, 160), INACTIVE_TITLE, "inactive title bar"),
            ((480, 250), INACTIVE_BODY, "inactive window body"),
            ((450, 200), INACTIVE_BODY, "inactive window right side"),
            ((499, 349), INACTIVE_BORDER, "inactive bottom-right border"),
        ]
        for (x, y), expected, label in checks:
            actual = read_pixel(qemu, tree, phys, pitch, x, y)
            if actual != expected:
                return False, (f"{label} pixel({x},{y}) = {actual!r}, "
                               f"expected {expected:#x}")

        # Active window title text "Window 1" at x+5, y+5 (64x8 glyphs).
        rows = dump_mem(qemu, tree, phys + 105 * pitch + 105 * 4,
                        8 * pitch, "title.bin")
        if len(rows) != 8 * pitch:
            return False, "pmemsave failed for title text rows"
        white = 0
        for row in range(8):
            for col in range(64):
                px = struct.unpack_from("<I", rows, row * pitch + col * 4)[0]
                if px == ACTIVE_TEXT:
                    white += 1
        if white < 30:
            return False, f"active title text rendered only {white} white pixels"

        # Run the injected program again (the shell still reads keyboard input
        # in graphics mode, output is just hidden): window 1 moves to
        # (600,450), window 2 becomes active and is then closed, leaving only
        # active window 1 at the new position.
        time.sleep(0.3)
        type_line(qemu, "run hello.elf")
        deadline = time.time() + 45
        old_px = new_px = gone_px = None
        while time.time() < deadline:
            old_px = read_pixel(qemu, tree, phys, pitch, 250, 200)
            gone_px = read_pixel(qemu, tree, phys, pitch, 480, 250)
            new_px = read_pixel(qemu, tree, phys, pitch, 650, 500)
            if old_px == BG and gone_px == BG and new_px == ACTIVE_BODY:
                break
            time.sleep(0.2)
        if old_px != BG or gone_px != BG or new_px != ACTIVE_BODY:
            return False, (f"live recomposition failed: old={old_px!r}, "
                           f"closed={gone_px!r}, new={new_px!r}")
        moved = [
            ((600, 450), ACTIVE_BORDER, "moved top-left border"),
            ((899, 649), ACTIVE_BORDER, "moved bottom-right border"),
            ((650, 500), ACTIVE_BODY, "moved active body"),
            ((0, 0), BG, "desktop after live update"),
        ]
        for (x, y), expected, label in moved:
            actual = read_pixel(qemu, tree, phys, pitch, x, y)
            if actual != expected:
                return False, (f"{label} pixel({x},{y}) = {actual!r}, "
                               f"expected {expected:#x}")
        return True, ""
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  window-compositor", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
