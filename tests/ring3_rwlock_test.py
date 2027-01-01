#!/usr/bin/env python3
"""Boot VenomOS in QEMU and exercise the ring 3 read/write lock syscalls.

The injected program creates an rwlock (handle 0), a ready semaphore (handle
1) and a gate semaphore (handle 2). As parent it checks handle/type/ownership
rejection, recursive read and writer locks, rejected upgrade/downgrade paths,
a writer timing out while a read lock is held, two readers holding the lock
concurrently, and handle close/double-close/out-of-range errors.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INJECTED = """
    mov rax, [rsp]                   ; argc
    cmp rax, 2
    jb .rw_parent
    mov rax, [rsp + 16]              ; argv[1]
    movzx eax, byte [rax]
    cmp al, 'w'
    je .rw_child_w
    cmp al, 'h'
    je .rw_child_h
    jmp .rw_fail

.rw_parent:
    sub rsp, 64                      ; argv at [rsp..], wait status at [rsp+32]

    ; handle 0: read/write lock
    mov rdi, 4                       ; TYPE_RWLOCK
    xor rsi, rsi
    mov rax, 13                      ; SYS_SYNC_CREATE
    int 0x80
    test rax, rax
    jnz .rw_fail

    ; handle 1: readiness semaphore, initial 0
    mov rdi, 2                       ; TYPE_SEMAPHORE
    xor rsi, rsi
    mov rax, 13
    int 0x80
    cmp rax, 1
    jne .rw_fail

    ; handle 2: gate semaphore, initial 0
    mov rdi, 2
    xor rsi, rsi
    mov rax, 13
    int 0x80
    cmp rax, 2
    jne .rw_fail

    ; invalid calls: bad handles and wrong object type
    mov rdi, 99
    xor rsi, rsi
    mov rax, 22                      ; SYS_SYNC_READLOCK
    int 0x80
    cmp rax, -1
    jne .rw_fail
    mov rdi, 99
    xor rsi, rsi
    mov rax, 23                      ; SYS_SYNC_WRITELOCK
    int 0x80
    cmp rax, -1
    jne .rw_fail
    mov rdi, 1                       ; semaphore is not an rwlock
    xor rsi, rsi
    mov rax, 22
    int 0x80
    cmp rax, -1
    jne .rw_fail
    mov rdi, 1
    xor rsi, rsi
    mov rax, 23
    int 0x80
    cmp rax, -1
    jne .rw_fail
    mov rdi, 99
    mov rax, 24                      ; SYS_SYNC_READUNLOCK
    int 0x80
    cmp rax, -1
    jne .rw_fail
    mov rdi, 99
    mov rax, 25                      ; SYS_SYNC_WRITEUNLOCK
    int 0x80
    cmp rax, -1
    jne .rw_fail
    xor rdi, rdi                     ; caller holds no lock
    mov rax, 24
    int 0x80
    cmp rax, -1
    jne .rw_fail
    xor rdi, rdi
    mov rax, 25
    int 0x80
    cmp rax, -1
    jne .rw_fail

    ; recursive read locks; upgrade to writer is rejected
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 22
    int 0x80
    cmp rax, 1
    jne .rw_fail
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 22
    int 0x80
    cmp rax, 1
    jne .rw_fail
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 23
    int 0x80
    cmp rax, -1
    jne .rw_fail
    xor rdi, rdi
    mov rax, 24
    int 0x80
    test rax, rax
    jnz .rw_fail
    xor rdi, rdi
    mov rax, 24
    int 0x80
    test rax, rax
    jnz .rw_fail
    xor rdi, rdi
    mov rax, 24
    int 0x80
    cmp rax, -1
    jne .rw_fail

    ; recursive writer locks; taking a read lock as writer is rejected
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 23
    int 0x80
    cmp rax, 1
    jne .rw_fail
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 23
    int 0x80
    cmp rax, 1
    jne .rw_fail
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 22
    int 0x80
    cmp rax, -1
    jne .rw_fail
    xor rdi, rdi
    mov rax, 25                      ; SYS_SYNC_WRITEUNLOCK
    int 0x80
    test rax, rax
    jnz .rw_fail
    xor rdi, rdi
    mov rax, 25
    int 0x80
    test rax, rax
    jnz .rw_fail
    xor rdi, rdi
    mov rax, 25
    int 0x80
    cmp rax, -1
    jne .rw_fail

    ; writer timeout while parent holds a read lock, then writer hand-off
    xor rdi, rdi
    mov rsi, -1
    mov rax, 22                      ; parent read lock
    int 0x80
    cmp rax, 1
    jne .rw_fail

    lea rax, [rel .rw_path]
    mov [rsp], rax
    lea rax, [rel .rw_arg_w]
    mov [rsp + 8], rax
    mov qword [rsp + 16], 0
    lea rdi, [rel .rw_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9                       ; SYS_SPAWN
    int 0x80
    test rax, rax
    jle .rw_fail
    mov r12, rax

    mov rdi, 1
    mov rsi, -1
    mov rax, 16                      ; SYS_SYNC_TAKE ready
    int 0x80
    cmp rax, 1
    jne .rw_fail

    xor rdi, rdi
    mov rax, 24                      ; release parent read lock
    int 0x80
    test rax, rax
    jnz .rw_fail

    mov rdi, r12
    lea rsi, [rsp + 32]
    mov rax, 10                      ; SYS_WAITPID
    int 0x80
    cmp rax, r12
    jne .rw_fail
    cmp dword [rsp + 32], 42
    jne .rw_fail

    ; two children hold read locks concurrently; parent write-lock fails
    xor rdi, rdi
    mov rsi, -1
    mov rax, 23                      ; parent write lock
    int 0x80
    cmp rax, 1
    jne .rw_fail

    lea rax, [rel .rw_arg_h]
    mov [rsp + 8], rax
    lea rdi, [rel .rw_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9
    int 0x80
    test rax, rax
    jle .rw_fail
    mov r12, rax
    lea rdi, [rel .rw_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9
    int 0x80
    test rax, rax
    jle .rw_fail
    mov r13, rax

    xor rdi, rdi
    mov rax, 25                      ; release parent write lock
    int 0x80
    test rax, rax
    jnz .rw_fail

    mov rdi, 1
    mov rsi, -1
    mov rax, 16                      ; both readers released ready
    int 0x80
    cmp rax, 1
    jne .rw_fail
    mov rdi, 1
    mov rsi, -1
    mov rax, 16
    int 0x80
    cmp rax, 1
    jne .rw_fail

    xor rdi, rdi
    xor rsi, rsi
    mov rax, 23                      ; write lock must fail while readers hold
    int 0x80
    test rax, rax
    jnz .rw_fail

    xor rdi, rdi
    xor rsi, rsi
    mov rax, 22                      ; parent can join as a reader
    int 0x80
    cmp rax, 1
    jne .rw_fail
    xor rdi, rdi
    mov rax, 24
    int 0x80
    test rax, rax
    jnz .rw_fail

    mov rdi, 2
    mov rax, 17                      ; SYS_SYNC_RELEASE gate once per child
    int 0x80
    test rax, rax
    jnz .rw_fail
    mov rdi, 2
    mov rax, 17
    int 0x80
    test rax, rax
    jnz .rw_fail

    mov rdi, r12
    lea rsi, [rsp + 32]
    mov rax, 10
    int 0x80
    cmp rax, r12
    jne .rw_fail
    cmp dword [rsp + 32], 42
    jne .rw_fail
    mov rdi, r13
    lea rsi, [rsp + 32]
    mov rax, 10
    int 0x80
    cmp rax, r13
    jne .rw_fail
    cmp dword [rsp + 32], 42
    jne .rw_fail

    xor rdi, rdi
    xor rsi, rsi
    mov rax, 23                      ; all readers gone: write lock succeeds
    int 0x80
    cmp rax, 1
    jne .rw_fail
    xor rdi, rdi
    mov rax, 25
    int 0x80
    test rax, rax
    jnz .rw_fail

    ; close all handles; second close and out-of-range close fail
    mov rdi, 2
    mov rax, 18                      ; SYS_SYNC_CLOSE
    int 0x80
    test rax, rax
    jnz .rw_fail
    mov rdi, 1
    mov rax, 18
    int 0x80
    test rax, rax
    jnz .rw_fail
    xor rdi, rdi
    mov rax, 18
    int 0x80
    test rax, rax
    jnz .rw_fail
    xor rdi, rdi
    mov rax, 18
    int 0x80
    cmp rax, -1
    jne .rw_fail
    mov rdi, 8
    mov rax, 18
    int 0x80
    cmp rax, -1
    jne .rw_fail

    lea rdi, [rel .rw_pass]
    mov rsi, .rw_pass_len
    mov rax, 1
    int 0x80
    xor rdi, rdi
    mov rax, 0
    int 0x80

.rw_child_w:
    ; rwlock 0 is read-held by parent: timed write lock must time out
    xor rdi, rdi
    mov rsi, 4
    mov rax, 23                      ; SYS_SYNC_WRITELOCK
    int 0x80
    test rax, rax
    jnz .rw_child_fail
    mov rdi, 1
    mov rax, 17                      ; signal ready
    int 0x80
    test rax, rax
    jnz .rw_child_fail
    xor rdi, rdi
    mov rsi, -1
    mov rax, 23                      ; block until parent releases read lock
    int 0x80
    cmp rax, 1
    jne .rw_child_fail
    xor rdi, rdi
    mov rax, 25                      ; SYS_SYNC_WRITEUNLOCK
    int 0x80
    test rax, rax
    jnz .rw_child_fail
    mov rdi, 42
    mov rax, 0
    int 0x80

.rw_child_h:
    ; take a read lock, release ready, hold until parent opens gate
    xor rdi, rdi
    mov rsi, -1
    mov rax, 22                      ; SYS_SYNC_READLOCK
    int 0x80
    cmp rax, 1
    jne .rw_child_fail
    mov rdi, 1
    mov rax, 17                      ; signal ready
    int 0x80
    test rax, rax
    jnz .rw_child_fail
    mov rdi, 2
    mov rsi, -1
    mov rax, 16                      ; wait on gate semaphore
    int 0x80
    cmp rax, 1
    jne .rw_child_fail
    xor rdi, rdi
    mov rax, 24                      ; SYS_SYNC_READUNLOCK
    int 0x80
    test rax, rax
    jnz .rw_child_fail
    mov rdi, 42
    mov rax, 0
    int 0x80

.rw_child_fail:
    mov rdi, 77
    mov rax, 0
    int 0x80

.rw_fail:
    lea rdi, [rel .rw_bad]
    mov rsi, .rw_bad_len
    mov rax, 1
    int 0x80
    mov rdi, 99
    mov rax, 0
    int 0x80

section .rodata
.rw_path: db "hello.elf", 0
.rw_arg_w: db "w", 0
.rw_arg_h: db "h", 0
.rw_pass: db "RWLOCKPASS", 10
.rw_pass_len equ $ - .rw_pass
.rw_bad: db "RWLOCKBAD", 10
.rw_bad_len equ $ - .rw_bad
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
    tree = os.path.join(work, "rwlock")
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
            lambda s: "RWLOCKPASS" in s or "RWLOCKBAD" in s, 30)
        if not ok or "RWLOCKPASS" not in shot or "RWLOCKBAD" in shot:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-rwlock", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
