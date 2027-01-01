#!/usr/bin/env python3
"""Boot VenomOS in QEMU and exercise the ring 3 priority syscalls.

The injected hello.elf, as parent (started by the shell with no child
argument), checks:
  - its own default priority is 0, and a self set 0..15/get round-trip
  - GETPRIO of the shell (pid 257) reads 0 and of a stale pid reads -1
  - it can set the just-spawned child's priority while it is blocked in
    SLEEP, read it back, then wait for it to exit 42
  - after the child is reaped, GETPRIO/SETPRIO of its stale pid read -1
The child (argv[1] = "h") sleeps, verifies its priority was raised by the
parent, changes its own priority 0..15 and back, then falls into the demo
code which prints its argv and exits 42. Any failure exits 77/99, which the
shell's wait then reports.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SHELL_PID = 257  # task slot 0, generation 1

INJECTED = f"""
    mov rax, [rsp]                   ; argc
    cmp rax, 2
    jb .prio_parent
    mov rax, [rsp + 16]              ; argv[1]
    movzx eax, byte [rax]
    cmp al, 'h'
    je .prio_child
    jmp .prio_fail_p
.prio_parent:
    push rbp
    mov rbp, rsp
    sub rsp, 80                      ; work area (stack must stay 16-aligned)
    mov rax, 0x6c652e6f6c6c6568      ; [rsp]     "hello.el"
    mov [rsp], rax
    mov word [rsp + 8], 0x0066       ; [rsp+8]   "f\\0"
    mov rax, 0x0000000000000068      ; [rsp+16]  "h\\0"
    mov [rsp + 16], rax
    lea rax, [rsp]
    mov [rsp + 24], rax              ; argv[0] = "hello.elf"
    lea rax, [rsp + 16]
    mov [rsp + 32], rax              ; argv[1] = "h"
    mov qword [rsp + 40], 0          ; argv[2] = NULL
    ; [rsp+48] int status (written by SYS_WAITPID)

    xor rdi, rdi
    mov rax, 27                      ; self default priority is 0
    int 0x80
    cmp rax, 0
    jne .prio_fail_p

    mov rsi, 12
    mov rax, 26                      ; raise it inside 0..15
    int 0x80
    test rax, rax
    jnz .prio_fail_p
    xor rdi, rdi
    mov rax, 27
    int 0x80
    cmp rax, 12
    jne .prio_fail_p
    xor rsi, rsi
    mov rax, 26                      ; and back to 0
    int 0x80
    test rax, rax
    jnz .prio_fail_p
    xor rdi, rdi
    mov rax, 27
    int 0x80
    cmp rax, 0
    jne .prio_fail_p

    mov rdi, {SHELL_PID}             ; the shell is still at 0
    mov rax, 27
    int 0x80
    cmp rax, 0
    jne .prio_fail_p

    mov rdi, 9                       ; stale generation for slot 8
    mov rax, 27
    int 0x80
    cmp rax, -1
    jne .prio_fail_p

    lea rsi, [rsp + 24]
    mov rdi, rsp
    xor rdx, rdx
    mov rax, 9                       ; SYS_SPAWN(hello.elf, argv)
    int 0x80
    test rax, rax
    js .prio_fail_p
    mov r10, rax

    mov rdi, r10
    mov rsi, 5                       ; the child exists -> accepted
    mov rax, 26
    int 0x80
    test rax, rax
    jnz .prio_fail_p
    mov rdi, r10                     ; child is in SLEEP, priority is 5
    mov rax, 27
    int 0x80
    cmp rax, 5
    jne .prio_fail_p

    mov rdi, r10                     ; wait for it to finish
    lea rsi, [rsp + 48]
    mov rax, 10
    int 0x80
    test rax, rax
    js .prio_fail_p
    cmp rax, r10
    jne .prio_fail_p
    cmp dword [rsp + 48], 42         ; child self-check passed
    jne .prio_fail_p

    mov rdi, r10                     ; reaped: stale now
    mov rax, 27
    int 0x80
    cmp rax, -1
    jne .prio_fail_p
    mov rdi, r10
    mov rsi, 1
    mov rax, 26
    int 0x80
    cmp rax, -1
    jne .prio_fail_p

    mov rsp, rbp
    pop rbp
    mov rdi, 42
    mov rax, 0
    int 0x80
.prio_fail_p:
    mov rsp, rbp
    pop rbp
    mov rdi, 99
    mov rax, 0
    int 0x80
.prio_child:
    mov rdi, 20
    mov rax, 2                       ; give the parent room to raise us
    int 0x80
    xor rdi, rdi
    mov rax, 27
    int 0x80
    cmp rax, 5                       ; parent raised us to 5
    jne .prio_fail_c
    xor rdi, rdi
    mov rsi, 9
    mov rax, 26                      ; self round-trip inside 0..15
    int 0x80
    test rax, rax
    jnz .prio_fail_c
    mov rax, 27
    int 0x80
    cmp rax, 9
    jne .prio_fail_c
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 26
    int 0x80
    test rax, rax
    jnz .prio_fail_c
    jmp .after_child_msg             ; demo prints argv, exits 42
.prio_fail_c:
    mov rdi, 77
    mov rax, 0
    int 0x80
.after_child_msg:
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


def wait_for(qemu, work, text, seconds=60):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen(qemu, work)
        if text in last:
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
    tree = os.path.join(work, "prio")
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
        ok, shot = wait_for(qemu, tree, "VenomOS>")
        if not ok:
            return False, shot
        type_line(qemu, "run hello.elf")
        ok, shot = wait_for(qemu, tree, "Hello from a genuine ELF64", 30)
        if not ok:
            return False, shot
        # shell reaps the parent (its exit code is the test result)
        type_line(qemu, "wait")
        ok, shot = wait_for(qemu, tree, "exited with code 42", 30)
        if not ok:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-prio", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-6:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
