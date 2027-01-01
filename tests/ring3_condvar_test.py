#!/usr/bin/env python3
"""Boot VenomOS in QEMU and exercise the ring 3 condition variable syscalls.

The injected program creates a mutex (handle 0), a condvar (handle 1) and a
readiness semaphore (handle 2). As parent it checks handle/type/ownership
rejection, timed wait with recursive depth restoration, signal hand-off from a
child ("c") that signals while holding the mutex, broadcast wake-up of two
children ("b") that release the ready semaphore before waiting, and handle
close/double-close/out-of-range errors.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INJECTED = """
    mov rax, [rsp]                   ; argc
    cmp rax, 2
    jb .cv_parent
    mov rax, [rsp + 16]              ; argv[1]
    movzx eax, byte [rax]
    cmp al, 'c'
    je .cv_child_c
    cmp al, 'b'
    je .cv_child_b
    jmp .cv_fail

.cv_parent:
    sub rsp, 64                      ; argv at [rsp..], wait status at [rsp+32]

    ; handle 0: mutex
    mov rdi, 1                       ; TYPE_MUTEX
    xor rsi, rsi
    mov rax, 13                      ; SYS_SYNC_CREATE
    int 0x80
    test rax, rax
    jnz .cv_fail

    ; handle 1: condition variable
    mov rdi, 3                       ; TYPE_CONDVAR
    xor rsi, rsi
    mov rax, 13
    int 0x80
    cmp rax, 1
    jne .cv_fail

    ; handle 2: readiness semaphore, initial 0
    mov rdi, 2                       ; TYPE_SEMAPHORE
    xor rsi, rsi
    mov rax, 13
    int 0x80
    cmp rax, 2
    jne .cv_fail

    ; invalid calls: bad handles, wrong object types, mutex not owned
    mov rdi, 99
    xor rsi, rsi
    xor rdx, rdx
    mov rax, 19                      ; SYS_SYNC_WAIT
    int 0x80
    cmp rax, -1
    jne .cv_fail
    mov rdi, 1
    xor rsi, rsi
    xor rdx, rdx
    mov rax, 19                      ; caller does not hold mutex 0
    int 0x80
    cmp rax, -1
    jne .cv_fail
    mov rdi, 1
    mov rsi, 1                       ; handle 1 is not a mutex
    xor rdx, rdx
    mov rax, 19
    int 0x80
    cmp rax, -1
    jne .cv_fail
    mov rdi, 99
    mov rax, 20                      ; SYS_SYNC_SIGNAL
    int 0x80
    cmp rax, -1
    jne .cv_fail
    xor rdi, rdi                     ; handle 0 is not a condvar
    mov rax, 20
    int 0x80
    cmp rax, -1
    jne .cv_fail
    mov rdi, 99
    mov rax, 21                      ; SYS_SYNC_BROADCAST
    int 0x80
    cmp rax, -1
    jne .cv_fail
    xor rdi, rdi                     ; handle 0 is not a condvar
    mov rax, 21
    int 0x80
    cmp rax, -1
    jne .cv_fail

    ; timed wait restores both recursion levels of the mutex
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14                      ; SYS_SYNC_LOCK no-wait
    int 0x80
    cmp rax, 1
    jne .cv_fail
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .cv_fail
    mov rdi, 1
    xor rsi, rsi
    mov rdx, 4
    mov rax, 19
    int 0x80
    test rax, rax                    ; 0 = timed out
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 15                      ; SYS_SYNC_UNLOCK
    int 0x80
    test rax, rax
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 15                      ; only two levels were owned
    int 0x80
    cmp rax, -1
    jne .cv_fail

    ; zero timeout with a single lock level times out immediately
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .cv_fail
    mov rdi, 1
    xor rsi, rsi
    xor rdx, rdx
    mov rax, 19
    int 0x80
    test rax, rax
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .cv_fail

    ; signal hand-off: parent holds mutex 0, spawns "c", waits on condvar 1
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .cv_fail

    lea rax, [rel .cv_path]
    mov [rsp], rax
    lea rax, [rel .cv_arg_c]
    mov [rsp + 8], rax
    mov qword [rsp + 16], 0
    lea rdi, [rel .cv_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9                       ; SYS_SPAWN
    int 0x80
    test rax, rax
    jle .cv_fail
    mov r12, rax

    mov rdi, 1
    xor rsi, rsi
    mov rdx, -1                      ; wait forever
    mov rax, 19
    int 0x80
    cmp rax, 1
    jne .cv_fail

    ; parent owns mutex 0 again: exactly one unlock succeeds
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    cmp rax, -1
    jne .cv_fail

    mov rdi, r12
    lea rsi, [rsp + 32]
    mov rax, 10                      ; SYS_WAITPID
    int 0x80
    cmp rax, r12
    jne .cv_fail
    cmp dword [rsp + 32], 42
    jne .cv_fail

    ; broadcast: two children lock, release ready, then wait on condvar 1
    lea rax, [rel .cv_arg_b]
    mov [rsp + 8], rax
    lea rdi, [rel .cv_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9
    int 0x80
    test rax, rax
    jle .cv_fail
    mov r12, rax

    lea rdi, [rel .cv_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9
    int 0x80
    test rax, rax
    jle .cv_fail
    mov r13, rax

    ; wait for both children to release ready (handle 2)
    mov rdi, 2
    mov rsi, -1
    mov rax, 16                      ; SYS_SYNC_TAKE
    int 0x80
    cmp rax, 1
    jne .cv_fail
    mov rdi, 2
    mov rsi, -1
    mov rax, 16
    int 0x80
    cmp rax, 1
    jne .cv_fail

    ; acquiring mutex 0 guarantees both children already wait on condvar 1
    xor rdi, rdi
    mov rsi, -1
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .cv_fail
    mov rdi, 1
    mov rax, 21                      ; SYS_SYNC_BROADCAST
    int 0x80
    test rax, rax
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .cv_fail

    mov rdi, r12
    lea rsi, [rsp + 32]
    mov rax, 10
    int 0x80
    cmp rax, r12
    jne .cv_fail
    cmp dword [rsp + 32], 42
    jne .cv_fail
    mov rdi, r13
    lea rsi, [rsp + 32]
    mov rax, 10
    int 0x80
    cmp rax, r13
    jne .cv_fail
    cmp dword [rsp + 32], 42
    jne .cv_fail

    ; close all handles; second close and out-of-range close fail
    mov rdi, 2
    mov rax, 18                      ; SYS_SYNC_CLOSE
    int 0x80
    test rax, rax
    jnz .cv_fail
    mov rdi, 1
    mov rax, 18
    int 0x80
    test rax, rax
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 18
    int 0x80
    test rax, rax
    jnz .cv_fail
    xor rdi, rdi
    mov rax, 18
    int 0x80
    cmp rax, -1
    jne .cv_fail
    mov rdi, 8
    mov rax, 18
    int 0x80
    cmp rax, -1
    jne .cv_fail

    lea rdi, [rel .cv_pass]
    mov rsi, .cv_pass_len
    mov rax, 1
    int 0x80
    xor rdi, rdi
    mov rax, 0
    int 0x80

.cv_child_c:
    ; wait for parent's mutex 0, signal condvar 1 while holding it, release
    xor rdi, rdi
    mov rsi, -1
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .cv_child_fail
    mov rdi, 1
    mov rax, 20                      ; SYS_SYNC_SIGNAL
    int 0x80
    test rax, rax
    jnz .cv_child_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .cv_child_fail
    mov rdi, 42
    mov rax, 0
    int 0x80

.cv_child_b:
    ; wait for mutex 0, release ready sem 2, then wait on condvar 1 forever
    xor rdi, rdi
    mov rsi, -1
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .cv_child_fail
    mov rdi, 2
    mov rax, 17                      ; SYS_SYNC_RELEASE
    int 0x80
    test rax, rax
    jnz .cv_child_fail
    mov rdi, 1
    xor rsi, rsi
    mov rdx, -1
    mov rax, 19                      ; SYS_SYNC_WAIT
    int 0x80
    cmp rax, 1
    jne .cv_child_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .cv_child_fail
    mov rdi, 42
    mov rax, 0
    int 0x80

.cv_child_fail:
    mov rdi, 77
    mov rax, 0
    int 0x80

.cv_fail:
    lea rdi, [rel .cv_bad]
    mov rsi, .cv_bad_len
    mov rax, 1
    int 0x80
    mov rdi, 99
    mov rax, 0
    int 0x80

section .rodata
.cv_path: db "hello.elf", 0
.cv_arg_c: db "c", 0
.cv_arg_b: db "b", 0
.cv_pass: db "CONDVARPASS", 10
.cv_pass_len equ $ - .cv_pass
.cv_bad: db "CONVARBAD", 10
.cv_bad_len equ $ - .cv_bad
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
    tree = os.path.join(work, "condvar")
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
            lambda s: "CONDVARPASS" in s or "CONVARBAD" in s, 30)
        if not ok or "CONDVARPASS" not in shot or "CONVARBAD" in shot:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-condvar", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
