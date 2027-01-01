#!/usr/bin/env python3
"""Boot VenomOS in QEMU and verify the Stage 15.1 widget layer.

An injected ring 3 program creates two overlapping windows and widgets on
them (labels and buttons), exercises the widget syscalls (41-43) including
validation and slot reuse, then switches to VBE graphics mode with `gfx`.
The host checks:

  - widgets are not drawn while the display is still in VGA text mode,
  - labels render in the active/inactive window text colors,
  - buttons render their background, border and label text,
  - client-relative placement and clipping/validation work,
  - a second run updates a label's text through SYS_WIDGET_SET_TEXT and
    moves the window, proving live recomposition carries widgets with it.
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
INACTIVE_TEXT = 0x00C8D0DC
BUTTON_BG = 0x003A6EA5
BUTTON_BORDER = 0x00D0D7DE
BUTTON_TEXT = 0x00FFFFFF

INJECTED = """
    ; --- Stage 15.1 widget layer test (injected at _start).
    cld

    ; Hide the cursor so timer repaints do not perturb pixel checks.
    xor edi, edi
    mov eax, 33
    int 0x80

    ; Second run (after `gfx`) updates a label and moves the window.
    mov eax, 39
    int 0x80
    test rax, rax
    jnz .w_live

    ; Window 1: (100,100,400,240), client origin (101,117).
    mov edi, 100
    mov esi, 100
    mov edx, 400
    mov r10d, 240
    mov eax, 35
    int 0x80
    cmp rax, 1
    jne .w_fail

    ; Window 2: (0,0,500,400), client origin (1,17), later inactive.
    xor edi, edi
    xor esi, esi
    mov edx, 500
    mov r10d, 400
    mov eax, 35
    int 0x80
    cmp rax, 2
    jne .w_fail
    mov edi, 1
    mov eax, 38
    int 0x80
    test rax, rax
    jnz .w_fail

    ; Label + button on window 1.
    lea rdi, [rel .spec_l1]
    mov eax, 41
    int 0x80
    cmp rax, 1
    jne .w_fail
    lea rdi, [rel .spec_b1]
    mov eax, 41
    int 0x80
    cmp rax, 2
    jne .w_fail

    ; Label + hidden-under-window-1 button on window 2.
    lea rdi, [rel .spec_l2]
    mov eax, 41
    int 0x80
    cmp rax, 3
    jne .w_fail
    lea rdi, [rel .spec_b2]
    mov eax, 41
    int 0x80
    cmp rax, 4
    jne .w_fail

    ; Invalid spec pointers, type, geometry and window id are rejected.
    xor rdi, rdi
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail
    mov rdi, 0x7FFF000000000000
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail
    lea rdi, [rel .spec_badtype]
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail
    lea rdi, [rel .spec_badgeo]
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail
    lea rdi, [rel .spec_badneg]
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail
    lea rdi, [rel .spec_badsmall]
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail
    lea rdi, [rel .spec_badwin]
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail

    ; Fill the 16-widget pool (ids 5..16), then check the 17th is rejected.
    mov r12d, 5
.w_pool:
    lea rdi, [rel .spec_pool]
    mov eax, 41
    int 0x80
    cmp rax, r12
    jne .w_fail
    inc r12d
    cmp r12d, 17
    jne .w_pool
    lea rdi, [rel .spec_pool]
    mov eax, 41
    int 0x80
    cmp rax, -1
    jne .w_fail

    ; Close temp widgets 5..16 and verify double-close is rejected.
    mov r12d, 5
.w_close:
    mov edi, r12d
    mov eax, 43
    int 0x80
    test rax, rax
    jnz .w_fail
    mov edi, r12d
    mov eax, 43
    int 0x80
    cmp rax, -1
    jne .w_fail
    inc r12d
    cmp r12d, 17
    jne .w_close
    mov edi, 17
    mov eax, 43
    int 0x80
    cmp rax, -1
    jne .w_fail

    ; Slot reuse: next create returns id 5, then closing restores the pool.
    lea rdi, [rel .spec_pool]
    mov eax, 41
    int 0x80
    cmp rax, 5
    jne .w_fail
    mov edi, 5
    mov eax, 43
    int 0x80
    test rax, rax
    jnz .w_fail

    ; SYS_WIDGET_SET_TEXT validation and a successful round-trip.
    mov edi, 1
    lea rsi, [rel .s_again]
    mov eax, 42
    int 0x80
    test rax, rax
    jnz .w_fail
    mov edi, 1
    xor esi, esi
    mov eax, 42
    int 0x80
    cmp rax, -1
    jne .w_fail
    mov edi, 1
    mov rsi, 0x7FFF000000000000
    mov eax, 42
    int 0x80
    cmp rax, -1
    jne .w_fail
    mov edi, 99
    lea rsi, [rel .s_hi]
    mov eax, 42
    int 0x80
    cmp rax, -1
    jne .w_fail

    lea rdi, [rel .w_pass]
    mov esi, 6
    mov eax, 1
    int 0x80
    xor edi, edi
    xor eax, eax
    int 0x80

.w_live:
    cmp rax, 1
    jne .w_fail
    mov edi, 1
    lea rsi, [rel .s_hi]
    mov eax, 42
    int 0x80
    test rax, rax
    jnz .w_fail
    mov edi, 1
    mov esi, 600
    mov edx, 450
    mov eax, 36
    int 0x80
    test rax, rax
    jnz .w_fail
    xor edi, edi
    xor eax, eax
    int 0x80

.w_fail:
    lea rdi, [rel .w_bad]
    mov esi, 6
    mov eax, 1
    int 0x80
    mov edi, 99
    xor eax, eax
    int 0x80

    section .rodata
    align 4
    .spec_l1: dd 1, 10, 10, 1, 140, 16
              db "Hello Venom", 0
              times 12 db 0
    .spec_b1: dd 1, 10, 60, 2, 140, 32
              db "Press", 0
              times 18 db 0
    .spec_l2: dd 2, 10, 10, 1, 120, 16
              db "Behind", 0
              times 17 db 0
    .spec_b2: dd 2, 100, 150, 2, 200, 80
              db "Hidden", 0
              times 17 db 0
    .spec_badtype: dd 1, 10, 10, 9, 40, 16
                   db "Bad", 0
                   times 20 db 0
    .spec_badgeo: dd 1, 390, 10, 1, 20, 16
                  db "Out", 0
                  times 20 db 0
    .spec_badneg: dd 1, -1, 10, 1, 40, 16
                  db "Neg", 0
                  times 20 db 0
    .spec_badsmall: dd 1, 10, 10, 1, 7, 16
                    db "Sm", 0
                    times 21 db 0
    .spec_badwin: dd 9, 10, 10, 1, 40, 16
                  db "Win", 0
                  times 20 db 0
    .spec_pool: dd 1, 250, 10, 1, 8, 8
                db "P", 0
                times 22 db 0

    .s_hi:    db "Hi", 0
    .s_again: db "Hello Venom", 0
    .w_pass:  db "WPASS", 10
    .w_bad:   db "WFAIL", 10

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


def dump_mem(qemu, work, phys, size, name="widget.bin"):
    dump = os.path.join(work, name)
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(f"pmemsave {hex(phys)} {size} {name}\n".encode())
    qemu.stdin.flush()
    for _ in range(80):
        time.sleep(0.1)
        if os.path.exists(dump) and os.path.getsize(dump) == size:
            with open(dump, "rb") as f:
                return f.read()
    return b""


def read_pixel(qemu, work, phys, pitch, x, y):
    data = dump_mem(qemu, work, phys + y * pitch + x * 4, 4, "px.bin")
    if len(data) != 4:
        return None
    return struct.unpack("<I", data)[0]


def read_rows(qemu, work, phys, pitch, y, rows):
    return dump_mem(qemu, work, phys + y * pitch, rows * pitch, "rows.bin")


def count_color(rows, pitch, x, y, w, h, color):
    if len(rows) < h * pitch:
        return -1
    count = 0
    for row in range(h):
        base = row * pitch + x * 4
        for col in range(w):
            px = struct.unpack_from("<I", rows, base + col * 4)[0]
            if px == color:
                count += 1
    return count


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.09)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def run_case(work):
    tree = os.path.join(work, "widget")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    asm = os.path.join(tree, "kernel", "demo_elf.asm")
    with open(asm, newline="") as f:
        source = f.read()
    with open(asm, "w", newline="") as f:
        f.write(source.replace("_start:", "_start:\n" + INJECTED, 1))
    # Zero the embedded PIE blob so the injected ET_EXEC program stays inside
    # the kernel .rodata page (PIE loading is covered by ring3_pie_test.py).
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
            qemu, tree, lambda s: "WPASS" in s or "WFAIL" in s, 30)
        if not ok or "WPASS" not in shot or "WFAIL" in shot:
            return False, "widget syscall setup failed:\n" + shot

        # Widgets exist but the display is still VGA text: no rendering.
        before = read_pixel(qemu, tree, phys, pitch, 450, 250)
        if before != BG:
            return False, f"widget rendered in text mode: {before!r}, expected {BG:#x}"

        type_line(qemu, "gfx")
        deadline = time.time() + 30
        got = None
        while time.time() < deadline:
            got = read_pixel(qemu, tree, phys, pitch, 450, 250)
            if got == ACTIVE_BODY:
                break
            time.sleep(0.2)
        if got != ACTIVE_BODY:
            return False, (f"widgets scene did not compose: pixel(450,250) = "
                           f"{got!r}, expected {ACTIVE_BODY:#x}")

        checks = [
            ((1023, 767), BG, "desktop bottom-right"),
            ((700, 700), BG, "desktop outside windows"),
            ((0, 0), INACTIVE_BORDER, "inactive window border"),
            ((250, 8), INACTIVE_TITLE, "inactive window title bar"),
            ((450, 50), INACTIVE_BODY, "inactive window body"),
            ((100, 100), ACTIVE_BORDER, "active window border"),
            ((350, 110), ACTIVE_TITLE, "active window title bar"),
            ((450, 250), ACTIVE_BODY, "active window body"),
            ((120, 180), BUTTON_BG, "active button body"),
            ((111, 177), BUTTON_BORDER, "active button border"),
        ]
        for (x, y), expected, label in checks:
            actual = read_pixel(qemu, tree, phys, pitch, x, y)
            if actual != expected:
                return False, (f"{label} pixel({x},{y}) = {actual!r}, "
                               f"expected {expected:#x}")

        # Active label text "Hello Venom" (11 glyphs = 88px at 111,127).
        rows = read_rows(qemu, tree, phys, pitch, 127, 8)
        active_text = count_color(rows, pitch, 111, 127, 88, 8, ACTIVE_TEXT)
        if active_text < 30:
            return False, f"active label text only {active_text} white pixels"
        # Transparent label must not paint past its text width.
        tail = count_color(rows, pitch, 199, 127, 52, 8, ACTIVE_TEXT)
        if tail != 0:
            return False, f"active label painted {tail} pixels past its text"

        # Inactive label text "Behind" uses the inactive text color at (11,27).
        rows = read_rows(qemu, tree, phys, pitch, 27, 8)
        inactive_text = count_color(rows, pitch, 11, 27, 48, 8, INACTIVE_TEXT)
        if inactive_text < 20:
            return False, f"inactive label only {inactive_text} inactive-text pixels"

        # Active button text "Press" (5 glyphs = 40px at 115,189).
        rows = read_rows(qemu, tree, phys, pitch, 189, 8)
        btn_text = count_color(rows, pitch, 115, 189, 40, 8, BUTTON_TEXT)
        if btn_text < 20:
            return False, f"button text only {btn_text} white pixels"

        # Second run: label becomes "Hi" and window 1 moves to (600,450).
        time.sleep(0.3)
        type_line(qemu, "run hello.elf")
        deadline = time.time() + 45
        while time.time() < deadline:
            new_body = read_pixel(qemu, tree, phys, pitch, 950, 650)
            old_body = read_pixel(qemu, tree, phys, pitch, 450, 250)
            exposed = read_pixel(qemu, tree, phys, pitch, 160, 200)
            if (new_body == ACTIVE_BODY and old_body == INACTIVE_BODY and
                    exposed == BUTTON_BG):
                break
            time.sleep(0.2)
        if (new_body != ACTIVE_BODY or old_body != INACTIVE_BODY or
                exposed != BUTTON_BG):
            return False, (f"live widget update failed: new={new_body!r}, "
                           f"old={old_body!r}, exposed={exposed!r}")

        moved = [
            ((600, 450), ACTIVE_BORDER, "moved border"),
            ((950, 650), ACTIVE_BODY, "moved body"),
            ((620, 530), BUTTON_BG, "moved button body"),
            ((611, 527), BUTTON_BORDER, "moved button border"),
            ((160, 200), BUTTON_BG, "exposed window 2 button"),
            ((450, 250), INACTIVE_BODY, "old window area now inactive body"),
        ]
        for (x, y), expected, label in moved:
            actual = read_pixel(qemu, tree, phys, pitch, x, y)
            if actual != expected:
                return False, (f"{label} pixel({x},{y}) = {actual!r}, "
                               f"expected {expected:#x}")

        # New label at (611,477): "Hi" is 16px, the rest stays transparent.
        rows = read_rows(qemu, tree, phys, pitch, 477, 8)
        hi = count_color(rows, pitch, 611, 477, 16, 8, ACTIVE_TEXT)
        if hi < 5:
            return False, f"updated label only {hi} white pixels"
        rest = count_color(rows, pitch, 627, 477, 72, 8, ACTIVE_TEXT)
        if rest != 0:
            return False, f"updated label left {rest} stale text pixels"
        return True, ""
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-widget", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
