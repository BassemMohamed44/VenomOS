#!/usr/bin/env python3
"""Boot VenomOS in QEMU and exercise the Stage 12.3 framebuffer syscalls.

An injected ring 3 program calls the new drawing syscalls (put_pixel,
fill_rect, blit, draw_text), checks their error paths (out-of-bounds pixel,
bad blit pointer, NULL text pointer), prints FBPASS and exits 0. The test
then reads the boot framebuffer record at 0x8F00 and uses QEMU's pmemsave to
verify the actual pixels in the linear frame.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG = 0x00102040

INJECTED = """
    ; put_pixel(10, 76, 0x00112233) -> 0
    mov rdi, 10
    mov rsi, 76
    mov rdx, 0x00112233
    mov rax, 28
    int 0x80
    test rax, rax
    jnz .fb_bad

    ; put_pixel out of bounds (x = 2000) -> -1
    mov rdi, 2000
    mov rsi, 100
    mov rdx, 0x00112233
    mov rax, 28
    int 0x80
    cmp rax, -1
    jne .fb_bad

    ; put_pixel in reserved legacy VGA rows 0 and 63 -> -1
    mov rdi, 10
    xor rsi, rsi
    mov rdx, 0x00112233
    mov rax, 28
    int 0x80
    cmp rax, -1
    jne .fb_bad

    mov rdi, 10
    mov rsi, 63
    mov rdx, 0x00112233
    mov rax, 28
    int 0x80
    cmp rax, -1
    jne .fb_bad

    ; fill_rect(20, 104, 4, 3, 0x00FF00FF) -> 0
    mov rdi, 20
    mov rsi, 104
    mov rdx, 4
    mov r10, 3
    mov r8d, 0x00FF00FF
    mov rax, 29
    int 0x80
    test rax, rax
    jnz .fb_bad

    ; fill_rect clamped at the right edge: (1020, 124, 10, 2, 0x00000011) -> 0
    mov rdi, 1020
    mov rsi, 124
    mov rdx, 10
    mov r10, 2
    mov r8d, 0x00000011
    mov rax, 29
    int 0x80
    test rax, rax
    jnz .fb_bad

    ; fill_rect with zero height (h = r10 = 0) -> -1
    mov rdi, 20
    mov rsi, 104
    mov rdx, 4
    xor r10, r10
    mov r8d, 0x00FF00FF
    mov rax, 29
    int 0x80
    cmp rax, -1
    jne .fb_bad

    ; blit 2x2 pixels to (100, 114) -> 0
    lea rdi, [rel .fb_pixels]
    mov rsi, 2
    mov rdx, 2
    mov r10, 100
    mov r8, 114
    mov rax, 30
    int 0x80
    test rax, rax
    jnz .fb_bad

    ; blit with NULL source pointer -> -1
    xor rdi, rdi
    mov rsi, 2
    mov rdx, 2
    mov r10, 100
    mov r8, 114
    mov rax, 30
    int 0x80
    cmp rax, -1
    jne .fb_bad

    ; draw_text(8, 144, "FBOK", 0x00ABCDEF) -> 0
    mov rdi, 8
    mov rsi, 144
    lea rdx, [rel .fb_text]
    mov r10d, 0x00ABCDEF
    mov rax, 31
    int 0x80
    test rax, rax
    jnz .fb_bad

    ; draw_text with NULL string pointer -> -1
    mov rdi, 8
    mov rsi, 144
    xor rdx, rdx
    mov r10d, 0x00ABCDEF
    mov rax, 31
    int 0x80
    cmp rax, -1
    jne .fb_bad

    lea rdi, [rel .fb_pass]
    mov rsi, .fb_pass_len
    mov rax, 1
    int 0x80
    xor rdi, rdi
    mov rax, 0
    int 0x80

.fb_bad:
    lea rdi, [rel .fb_fail]
    mov rsi, .fb_fail_len
    mov rax, 1
    int 0x80
    mov rdi, 99
    mov rax, 0
    int 0x80

.fb_pixels:
    dd 0x00112233, 0x00445566, 0x00778899, 0x00AABBCC
.fb_text: db "FBOK", 0
.fb_pass: db "FBPASS", 10
.fb_pass_len equ $ - .fb_pass
.fb_fail: db "FBBAD", 10
.fb_fail_len equ $ - .fb_fail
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


def run_case(work):
    tree = os.path.join(work, "fb3")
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
        type_line(qemu, "run hello.elf")
        ok, shot = wait_until(
            qemu, tree,
            lambda s: "FBPASS" in s or "FBBAD" in s, 30)
        if not ok or "FBPASS" not in shot or "FBBAD" in shot:
            return False, shot

        checks = []
        def pixel_is(x, y, expected):
            got = read_pixel(qemu, tree, phys, pitch, x, y)
            checks.append((f"pixel({x},{y})", got, expected))

        pixel_is(10, 76, 0x00112233)
        for y in range(104, 107):
            for x in range(20, 24):
                pixel_is(x, y, 0x00FF00FF)
        pixel_is(1023, 124, 0x00000011)
        pixel_is(1023, 125, 0x00000011)
        pixel_is(1019, 124, BG)      # not part of the clamped rectangle
        pixel_is(100, 114, 0x00112233)
        pixel_is(101, 114, 0x00445566)
        pixel_is(100, 115, 0x00778899)
        pixel_is(101, 115, 0x00AABBCC)
        for name, got, expected in checks:
            if got != expected:
                return False, f"{name} = {got if got is None else hex(got)}, expected {hex(expected)}"

        # draw_text "FBOK" at (8,144) in 0x00ABCDEF: count text-colored pixels.
        rows = dump_mem(qemu, tree, phys + 144 * pitch, 8 * pitch)
        if len(rows) != 8 * pitch:
            return False, "pmemsave failed for text region"
        text_px = 0
        for r in range(8):
            for x in range(0, 40):
                off = r * pitch + x * 4
                if struct.unpack_from("<I", rows, off)[0] == 0x00ABCDEF:
                    text_px += 1
        if text_px < 20:
            return False, f"draw_text left only {text_px} text pixels"
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-fb", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
