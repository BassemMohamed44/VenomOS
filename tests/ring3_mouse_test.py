#!/usr/bin/env python3
"""Boot VenomOS in QEMU and exercise the Stage 13 PS/2 mouse syscalls.

An injected ring 3 program calls SYS_MOUSE_GET (32) and SYS_MOUSE_CURSOR
(33) from ring 3: with no real mouse attached, the cursor stays at the
default position (160, 200), no movement is reported, show/hide the
cursor via the framebuffer, and bad pointers must return -1. The test
then verifies the actual cursor pixels in the linear framebuffer with
QEMU pmemsave and confirms they disappear after the cursor is hidden.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG = 0x00102040
CURSOR_X = 160
CURSOR_Y = 200
CURSOR_FG = 0x00FFFFFF
# 6x6 triangle, top-left pixel is the pointer tip (must match mouse.cpp).
GLYPH = [0x80, 0xC0, 0xE0, 0xF0, 0xF8, 0xFC]


def glyph_pixels():
    for row in range(6):
        for col in range(6):
            if GLYPH[row] & (0x80 >> col):
                yield CURSOR_X + col, CURSOR_Y + row


INJECTED = """
    ; --- Stage 13 mouse test, injected at the very top of .text (after
    ;   mov rbx,[rsp] / lea r12,[rsp+8]).
    ; Every check below falls through to .mouse_bad: print MBAD and exit
    ; with code 99. On success print MPASS, then fall through into the
    ; original demo code below so the process still behaves like the
    ; standard hello.elf (same Hello/argv output, exit code 42).
    lea rdi, [rel .ms_prog]
    mov rsi, .ms_prog_len
    mov rax, 1
    int 0x80

    ; --- SYS_MOUSE_GET (32): default position, no movement, buttons = 0.
    ; The .ms_* out-parameters live in .bss (a writable PT_LOAD segment):
    ; the .text segment is mapped R+X under W^X, so the syscalls must get
    ; writable pointers.
    lea rdi, [rel .ms_buttons]
    lea r10, [rel .ms_x]
    lea r8, [rel .ms_y]
    mov rax, 32
    int 0x80
    test rax, rax            ; first read: not moved -> 0
    jnz .mouse_bad
    mov eax, [rel .ms_x]
    cmp eax, 160
    jne .mouse_bad
    mov eax, [rel .ms_y]
    cmp eax, 200
    jne .mouse_bad
    movzx eax, byte [rel .ms_buttons]
    test eax, eax            ; no buttons pressed
    jnz .mouse_bad

    ; --- SYS_MOUSE_GET with bad pointers must return -1.
    lea rdi, [rel .ms_buttons]
    mov r10, 0x7FFF000000000000    ; canonical, but unmapped x pointer
    lea r8, [rel .ms_y]
    mov rax, 32
    int 0x80
    cmp rax, -1
    jne .mouse_bad

    xor rdi, rdi             ; NULL buttons pointer -> -1
    mov rax, 32
    int 0x80
    cmp rax, -1
    jne .mouse_bad

    ; --- SYS_MOUSE_CURSOR (33): hide the cursor, then show it again.
    xor rdi, rdi
    mov rax, 33
    int 0x80
    test rax, rax
    jnz .mouse_bad
    mov rdi, 1
    mov rax, 33
    int 0x80
    test rax, rax
    jnz .mouse_bad

    lea rdi, [rel .ms_pass]
    mov rsi, .ms_pass_len
    mov rax, 1
    int 0x80
    jmp .mouse_done

.mouse_bad:
    lea rdi, [rel .ms_fail]
    mov rsi, .ms_fail_len
    mov rax, 1
    int 0x80
    mov rdi, 99
    mov rax, 0
    int 0x80

.mouse_done:

    ; Writable per-process out-parameters: their own .bss section -> RW
    ; PT_LOAD segment via user_link.ld. .bss is NOBITS (zero-filled by the
    ; loader), so only uninitialized variables live here - no string data.
    section .bss
    align 4
    .ms_buttons: db 0xff
    .ms_x: dd 0x7fffffff
    .ms_y: dd 0x7fffffff

    ; Read-only test markers / strings stay in .rodata (the only place
    ; their bytes actually exist in the ELF file).
    section .rodata
    .ms_prog: db "MPROG", 10
    .ms_prog_len equ $ - .ms_prog
    .ms_pass: db "MPASS", 10
    .ms_pass_len equ $ - .ms_pass
    .ms_fail: db "MBAD", 10
    .ms_fail_len equ $ - .ms_fail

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


def dump_mem(qemu, work, addr, size):
    dump = os.path.join(work, "mem.bin")
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(f"pmemsave {hex(addr)} {size} mem.bin\n".encode())
    qemu.stdin.flush()
    for _ in range(50):
        time.sleep(0.1)
        if os.path.exists(dump) and os.path.getsize(dump) == size:
            with open(dump, "rb") as f:
                return f.read()
    return b""


def wait_until(qemu, work, predicate, seconds=60):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen(qemu, work)
        if predicate(last):
            return True, last
        time.sleep(0.3)
    return False, last


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.08)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def read_pixel(qemu, work, phys, pitch, x, y):
    data = dump_mem(qemu, work, phys + y * pitch + x * 4, 4)
    if len(data) != 4:
        return None
    return struct.unpack("<I", data)[0]


def check_glyph(qemu, work, phys, pitch, hidden):
    for (x, y) in glyph_pixels():
        got = read_pixel(qemu, work, phys, pitch, x, y)
        expected = BG if hidden else CURSOR_FG
        if got != expected:
            return False, (f"cursor pixel({x},{y}) hidden={hidden} = "
                           f"{got if got is None else hex(got)}, "
                           f"expected {hex(expected)}")
    return True, ""


def run_case(work):
    tree = os.path.join(work, "mouse3")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    asm = os.path.join(tree, "kernel", "demo_elf.asm")
    with open(asm, newline="") as f:
        source = f.read()
    with open(asm, "w", newline="") as f:
        f.write(source.replace("_start:", "_start:\n" + INJECTED, 1))
    pie_asm = os.path.join(tree, "kernel", "demo_pie_hello_blob.asm")
    with open(pie_asm, "w", newline="") as f:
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
        return False, built.stderr
    qemu = subprocess.Popen(
        ["qemu-system-x86_64",
         "-drive", "format=raw,file=build/venomos.img,if=ide",
         "-display", "none", "-serial", "none", "-monitor", "stdio", "-no-reboot"],
        cwd=tree, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    try:
        ok, shot = wait_until(qemu, tree, lambda s: "VenomOS>" in s, 90)
        if not ok:
            return False, shot
        rec = dump_mem(qemu, tree, 0x8F00, 20)
        if len(rec) != 20:
            return False, "pmemsave failed for boot framebuffer record"
        magic, phys, width, height, pitch, bpp, fb_ok, mode = struct.unpack(
            "<IIHHHBBH", rec[:18])
        if magic != 0x31424656 or fb_ok != 1 or width != 1024 or height != 768 or bpp != 32:
            return False, "bad boot framebuffer record: " + rec.hex()

        # Give the timer ISR a few ticks to paint the default cursor.
        time.sleep(2)
        ok, detail = check_glyph(qemu, tree, phys, pitch, hidden=False)
        if not ok:
            return False, shot + "\n" + detail

        type_line(qemu, "run hello.elf")
        ok, shot = wait_until(
            qemu, tree,
            lambda s: "MPASS" in s or "MBAD" in s, 30)
        if not ok or "MPASS" not in shot or "MBAD" in shot:
            return False, shot

        # The injected program ended with the cursor visible again, so the
        # glyph must be painted at the default position still.
        ok, detail = check_glyph(qemu, tree, phys, pitch, hidden=False)
        if not ok:
            return False, shot + "\n" + detail
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-mouse", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
