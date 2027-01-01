#!/usr/bin/env python3
"""Boot VenomOS in QEMU and check blocking keyboard input from ring 3.

hello.elf is injected with a tiny program that first checks a zero-length
SYS_READ returns 0, prints INPUTREADY, then blocks in SYS_READ(0, buf, 8).
After the marker appears the test waits a moment, types `q` through the QEMU
monitor, and requires INPUTGOT:q - proving the syscall genuinely waited for a
key and the shell did not steal it.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INJECTED = """
    sub rsp, 32
    xor rdi, rdi                    ; fd 0 = keyboard
    mov rsi, rsp
    xor rdx, rdx                    ; len 0 must not block
    mov rax, 6                      ; SYS_READ
    int 0x80
    test rax, rax
    jnz .input_bad
    lea rdi, [rel .input_ready]
    mov rsi, .input_ready_len
    mov rax, 1                      ; SYS_WRITE
    int 0x80
    mov rdi, 0
    mov rsi, rsp
    mov rdx, 8
    mov rax, 6                      ; SYS_READ blocks until a key arrives
    int 0x80
    cmp rax, 1
    jne .input_bad
    cmp byte [rsp], 'q'
    jne .input_bad
    lea rdi, [rel .input_got]
    mov rsi, .input_got_len
    mov rax, 1
    int 0x80
    mov rdi, rsp
    mov rsi, 1
    mov rax, 1
    int 0x80
    lea rdi, [rel .input_nl]
    mov rsi, 1
    mov rax, 1
    int 0x80
    xor rdi, rdi
    mov rax, 0
    int 0x80
.input_bad:
    lea rdi, [rel .input_fail]
    mov rsi, .input_fail_len
    mov rax, 1
    int 0x80
    mov rdi, 99
    mov rax, 0
    int 0x80
.input_ready: db "INPUTREADY", 10
.input_ready_len equ $ - .input_ready
.input_got: db "INPUTGOT:"
.input_got_len equ $ - .input_got
.input_nl: db 10
.input_fail: db "INPUTBAD", 10
.input_fail_len equ $ - .input_fail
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


def run_case(work):
    tree = os.path.join(work, "input")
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
        type_line(qemu, "run hello.elf")
        ok, shot = wait_until(
            qemu, tree,
            lambda s: "INPUTREADY" in s or "INPUTBAD" in s, 30)
        if not ok or "INPUTREADY" not in shot or "INPUTBAD" in shot:
            return False, shot
        time.sleep(0.6)
        qemu.stdin.write(b"sendkey q\n")
        qemu.stdin.flush()
        ok, shot = wait_until(
            qemu, tree,
            lambda s: "INPUTGOT:q" in s or "INPUTBAD" in s, 30)
        if not ok or "INPUTGOT:q" not in shot or "INPUTBAD" in shot:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-input", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
