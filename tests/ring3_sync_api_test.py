#!/usr/bin/env python3
"""Boot VenomOS in QEMU and exercise the ring 3 sync syscalls.

The injected program creates a mutex and two semaphores on handles 0, 1, 2.
As parent it checks local try/recursive lock/unlock, timed semaphore timeout,
then spawns two children that inherit the handle table (hello.elf with argv[1]
"m" or "s") to test cross-process mutex hand-off, timed waits, semaphore
hand-off, readiness handshake and reference-counted close-on-exit.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INJECTED = """
    mov rax, [rsp]                   ; argc
    cmp rax, 2
    jb .sa_parent
    mov rax, [rsp + 16]              ; argv[1]
    movzx eax, byte [rax]
    cmp al, 'm'
    je .sa_child_m
    cmp al, 's'
    je .sa_child_s
    jmp .sa_fail

.sa_parent:
    sub rsp, 64                      ; argv at [rsp..], wait status at [rsp+32]

    ; handle 0: mutex
    mov rdi, 1                       ; TYPE_MUTEX
    xor rsi, rsi
    mov rax, 13                      ; SYS_SYNC_CREATE
    int 0x80
    test rax, rax
    jnz .sa_fail

    ; handle 1: readiness semaphore, initial 0
    mov rdi, 2                       ; TYPE_SEMAPHORE
    xor rsi, rsi
    mov rax, 13
    int 0x80
    cmp rax, 1
    jne .sa_fail

    ; handle 2: data semaphore, initial 0
    mov rdi, 2
    xor rsi, rsi
    mov rax, 13
    int 0x80
    cmp rax, 2
    jne .sa_fail

    ; mutex: try-lock, recursive lock, unlock twice, third unlock rejects
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14                      ; SYS_SYNC_LOCK (timeout 0 = no wait)
    int 0x80
    cmp rax, 1
    jne .sa_fail
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .sa_fail
    xor rdi, rdi
    mov rax, 15                      ; SYS_SYNC_UNLOCK
    int 0x80
    test rax, rax
    jnz .sa_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .sa_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    cmp rax, -1
    jne .sa_fail

    ; semaphore 2: no-wait take empty -> 0, timed take 4 ticks -> 0 timeout
    mov rdi, 2
    xor rsi, rsi
    mov rax, 16                      ; SYS_SYNC_TAKE
    int 0x80
    test rax, rax
    jnz .sa_fail
    mov rdi, 2
    mov rsi, 4
    mov rax, 16
    int 0x80
    test rax, rax
    jnz .sa_fail

    ; release then no-wait take succeeds (1)
    mov rdi, 2
    mov rax, 17                      ; SYS_SYNC_RELEASE
    int 0x80
    test rax, rax
    jnz .sa_fail
    mov rdi, 2
    xor rsi, rsi
    mov rax, 16
    int 0x80
    cmp rax, 1
    jne .sa_fail

    ; parent takes mutex handle 0, spawns child "m"
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .sa_fail

    lea rax, [rel .sa_path]
    mov [rsp], rax
    lea rax, [rel .sa_arg_m]
    mov [rsp + 8], rax
    mov qword [rsp + 16], 0
    lea rdi, [rel .sa_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9                       ; SYS_SPAWN
    int 0x80
    test rax, rax
    jle .sa_fail
    mov r12, rax

    ; wait until child finished busy/timed checks and released ready sem
    mov rdi, 1
    mov rsi, -1                      ; WAIT_FOREVER
    mov rax, 16
    int 0x80
    cmp rax, 1
    jne .sa_fail

    ; hand mutex to child, then reap it (exit code 42)
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .sa_fail
    mov rdi, r12
    lea rsi, [rsp + 32]
    mov rax, 10                      ; SYS_WAITPID
    int 0x80
    cmp rax, r12
    jne .sa_fail
    cmp dword [rsp + 32], 42
    jne .sa_fail

    ; spawn child "s" for the shared semaphore hand-off
    lea rax, [rel .sa_arg_s]
    mov [rsp + 8], rax
    lea rdi, [rel .sa_path]
    lea rsi, [rsp]
    xor rdx, rdx
    mov rax, 9
    int 0x80
    test rax, rax
    jle .sa_fail
    mov r12, rax

    mov rdi, 1
    mov rsi, -1
    mov rax, 16
    int 0x80
    cmp rax, 1
    jne .sa_fail

    mov rdi, 2
    mov rax, 17
    int 0x80
    test rax, rax
    jnz .sa_fail
    mov rdi, r12
    lea rsi, [rsp + 32]
    mov rax, 10
    int 0x80
    cmp rax, r12
    jne .sa_fail
    cmp dword [rsp + 32], 42
    jne .sa_fail

    ; close all handles; second close and out-of-range close fail
    mov rdi, 2
    mov rax, 18                      ; SYS_SYNC_CLOSE
    int 0x80
    test rax, rax
    jnz .sa_fail
    mov rdi, 1
    mov rax, 18
    int 0x80
    test rax, rax
    jnz .sa_fail
    xor rdi, rdi
    mov rax, 18
    int 0x80
    test rax, rax
    jnz .sa_fail
    xor rdi, rdi
    mov rax, 18
    int 0x80
    cmp rax, -1
    jne .sa_fail
    mov rdi, 8
    mov rax, 18
    int 0x80
    cmp rax, -1
    jne .sa_fail

    lea rdi, [rel .sa_pass]
    mov rsi, .sa_pass_len
    mov rax, 1
    int 0x80
    xor rdi, rdi
    mov rax, 0
    int 0x80

.sa_child_m:
    ; mutex 0 is held by parent: try and timed lock must fail
    xor rdi, rdi
    xor rsi, rsi
    mov rax, 14
    int 0x80
    test rax, rax
    jnz .sa_child_fail
    xor rdi, rdi
    mov rsi, 4
    mov rax, 14
    int 0x80
    test rax, rax
    jnz .sa_child_fail

    ; signal ready (handle 1), then block until parent unlocks mutex 0
    mov rdi, 1
    mov rax, 17
    int 0x80
    test rax, rax
    jnz .sa_child_fail
    xor rdi, rdi
    mov rsi, -1
    mov rax, 14
    int 0x80
    cmp rax, 1
    jne .sa_child_fail
    xor rdi, rdi
    mov rax, 15
    int 0x80
    test rax, rax
    jnz .sa_child_fail
    mov rdi, 42
    mov rax, 0
    int 0x80

.sa_child_s:
    ; semaphore 2 is empty: try and timed take must fail
    mov rdi, 2
    xor rsi, rsi
    mov rax, 16
    int 0x80
    test rax, rax
    jnz .sa_child_fail
    mov rdi, 2
    mov rsi, 4
    mov rax, 16
    int 0x80
    test rax, rax
    jnz .sa_child_fail

    ; signal ready, then block until parent releases semaphore 2
    mov rdi, 1
    mov rax, 17
    int 0x80
    test rax, rax
    jnz .sa_child_fail
    mov rdi, 2
    mov rsi, -1
    mov rax, 16
    int 0x80
    cmp rax, 1
    jne .sa_child_fail
    mov rdi, 42
    mov rax, 0
    int 0x80

.sa_child_fail:
    mov rdi, 77
    mov rax, 0
    int 0x80

.sa_fail:
    lea rdi, [rel .sa_bad]
    mov rsi, .sa_bad_len
    mov rax, 1
    int 0x80
    mov rdi, 99
    mov rax, 0
    int 0x80

; Keep the injected strings in .rodata so they never share a sector with
; injected code that the filesystem self-test may exercise.
section .rodata
.sa_path: db "hello.elf", 0
.sa_arg_m: db "m", 0
.sa_arg_s: db "s", 0
.sa_pass: db "SYNCAPIPASS", 10
.sa_pass_len equ $ - .sa_pass
.sa_bad: db "SYNCAPIBAD", 10
.sa_bad_len equ $ - .sa_bad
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
    tree = os.path.join(work, "syncapi")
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
            lambda s: "SYNCAPIPASS" in s or "SYNCAPIBAD" in s, 30)
        if not ok or "SYNCAPIPASS" not in shot or "SYNCAPIBAD" in shot:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-syncapi", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
