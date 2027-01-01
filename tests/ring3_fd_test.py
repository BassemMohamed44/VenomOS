#!/usr/bin/env python3
"""Boot VenomOS in QEMU and check per-process file descriptors from ring 3.

The test creates t.txt with the shell, then runs hello.elf with an injected
program that exercises SYS_OPEN / SYS_READ / SYS_CLOSE: sequential reads,
partial buffers, EOF, bad descriptors/flags, close semantics, and a full
chunked read of hello.elf compared against SYS_FILESIZE.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INJECTED = """
    sub rsp, 320                     ; [rsp] small buffer, [rsp+32] 256-byte window

    ; open existing file -> fd 3
    lea rdi, [rel .fd_path_txt]
    xor rsi, rsi
    mov rax, 11                      ; SYS_OPEN
    int 0x80
    cmp rax, 3
    jne .fd_bad
    mov rbx, rax

    ; missing file and nonzero flags are rejected
    lea rdi, [rel .fd_path_missing]
    xor rsi, rsi
    mov rax, 11
    int 0x80
    cmp rax, -1
    jne .fd_bad

    lea rdi, [rel .fd_path_txt]
    mov rsi, 1
    mov rax, 11
    int 0x80
    cmp rax, -1
    jne .fd_bad

    ; read 4 bytes -> "abcd"
    mov rdi, rbx
    lea rsi, [rsp]
    mov rdx, 4
    mov rax, 6                       ; SYS_READ
    int 0x80
    cmp rax, 4
    jne .fd_bad
    cmp dword [rsp], 0x64636261
    jne .fd_bad

    ; next 4 -> "efgh"
    mov rdi, rbx
    lea rsi, [rsp]
    mov rdx, 4
    mov rax, 6
    int 0x80
    cmp rax, 4
    jne .fd_bad
    cmp dword [rsp], 0x68676665
    jne .fd_bad

    ; next 8 -> 2 bytes "ij" then EOF
    mov rdi, rbx
    lea rsi, [rsp]
    mov rdx, 8
    mov rax, 6
    int 0x80
    cmp rax, 2
    jne .fd_bad
    cmp word [rsp], 0x6a69
    jne .fd_bad

    ; read at EOF and zero-length read return 0
    mov rdi, rbx
    lea rsi, [rsp]
    mov rdx, 4
    mov rax, 6
    int 0x80
    test rax, rax
    jnz .fd_bad

    mov rdi, rbx
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 6
    int 0x80
    test rax, rax
    jnz .fd_bad

    ; close fd, reject double-close and read after close
    mov rdi, rbx
    mov rax, 12                      ; SYS_CLOSE
    int 0x80
    test rax, rax
    jnz .fd_bad

    mov rdi, rbx
    mov rax, 12
    int 0x80
    cmp rax, -1
    jne .fd_bad

    mov rdi, rbx
    lea rsi, [rsp]
    mov rdx, 4
    mov rax, 6
    int 0x80
    cmp rax, -1
    jne .fd_bad

    ; std descriptors and unknown descriptors
    xor rdi, rdi                     ; fd 0 cannot be closed
    mov rax, 12
    int 0x80
    cmp rax, -1
    jne .fd_bad

    mov rdi, 1                       ; stdout is not readable
    lea rsi, [rsp]
    mov rdx, 4
    mov rax, 6
    int 0x80
    cmp rax, -1
    jne .fd_bad

    mov rdi, 99
    lea rsi, [rsp]
    mov rdx, 4
    mov rax, 6
    int 0x80
    cmp rax, -1
    jne .fd_bad

    ; reopen after close reuses the lowest free descriptor
    lea rdi, [rel .fd_path_txt]
    xor rsi, rsi
    mov rax, 11
    int 0x80
    cmp rax, 3
    jne .fd_bad
    mov rdi, rax
    mov rax, 12
    int 0x80
    test rax, rax
    jnz .fd_bad

    ; full chunked read of hello.elf must total its size
    lea rdi, [rel .fd_path_hello]
    xor rsi, rsi
    mov rax, 11
    int 0x80
    cmp rax, 3
    jne .fd_bad
    mov rbx, rax

    lea rdi, [rel .fd_path_hello]
    mov rax, 7                       ; SYS_FILESIZE
    int 0x80
    cmp rax, 0
    jle .fd_bad
    mov r12, rax

    xor r13, r13                     ; total bytes read
.fd_read_loop:
    mov rdi, rbx
    lea rsi, [rsp + 32]
    mov rdx, 256
    mov rax, 6
    int 0x80
    test rax, rax
    js .fd_bad
    jz .fd_read_done
    test r13, r13
    jnz .fd_no_hdr
    cmp dword [rsp + 32], 0x464c457f ; "\\x7fELF"
    jne .fd_bad
.fd_no_hdr:
    add r13, rax
    jmp .fd_read_loop
.fd_read_done:
    cmp r13, r12
    jne .fd_bad

    ; read past EOF stays 0, then close succeeds
    mov rdi, rbx
    lea rsi, [rsp + 32]
    mov rdx, 64
    mov rax, 6
    int 0x80
    test rax, rax
    jnz .fd_bad

    mov rdi, rbx
    mov rax, 12
    int 0x80
    test rax, rax
    jnz .fd_bad

    lea rdi, [rel .fd_pass]
    mov rsi, .fd_pass_len
    mov rax, 1
    int 0x80
    xor rdi, rdi
    mov rax, 0
    int 0x80

.fd_bad:
    lea rdi, [rel .fd_fail]
    mov rsi, .fd_fail_len
    mov rax, 1
    int 0x80
    mov rdi, 99
    mov rax, 0
    int 0x80

.fd_path_txt: db "t.txt", 0
.fd_path_missing: db "missing.txt", 0
.fd_path_hello: db "hello.elf", 0
.fd_pass: db "FDPASS", 10
.fd_pass_len equ $ - .fd_pass
.fd_fail: db "FDBAD", 10
.fd_fail_len equ $ - .fd_fail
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
    tree = os.path.join(work, "fds")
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
        type_line(qemu, "write t.txt abcdefghij")
        ok, shot = wait_until(qemu, tree, lambda s: "Wrote 10 bytes" in s, 30)
        if not ok:
            return False, shot
        time.sleep(0.3)
        type_line(qemu, "run hello.elf")
        ok, shot = wait_until(
            qemu, tree,
            lambda s: "FDPASS" in s or "FDBAD" in s, 30)
        if not ok or "FDPASS" not in shot or "FDBAD" in shot:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-fd", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
