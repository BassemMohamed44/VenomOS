#!/usr/bin/env python3
"""Boot VenomOS in QEMU and check that a ring 3 program can SYS_SPAWN a child.

The injected hello.elf asks for its parent PID (SYS_GETPPID). The copy started
by the shell (parent PID 257) spawns "hello.elf" and exits 42. The child sees a
different parent PID and prints a message (it is reparented to init when the
parent exits, so the shell only reaps the parent). Any extra arguments are
passed to make, e.g.
    python3 tests/ring3_spawn_test.py CXX=x86_64-elf-g++
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SHELL_PID = 257  # task slot 0, generation 1

INJECTED = f"""
    mov rax, 4                      ; SYS_GETPPID
    int 0x80
    cmp rax, {SHELL_PID}            ; started by the shell, not by spawn?
    jne .spawned_child

    ; ---- parent: spawn with argv, then waitpid, then verify ------------
    push rbp
    mov rbp, rsp
    sub rsp, 80                     ; work area (stack must stay 16-aligned)
    mov rax, 0x6c652e6f6c6c6568     ; [rsp]     "hello.el"
    mov [rsp], rax
    mov word [rsp + 8], 0x0066      ; [rsp+8]   "f\\0"
    mov rax, 0x72612d6d6f6e6576     ; [rsp+32]  "venom-ar"
    mov [rsp + 32], rax
    mov byte [rsp + 40], 0          ; [rsp+40]  "venom-ar\\0"
    lea rax, [rsp]
    mov [rsp + 48], rax             ; [rsp+48]  argv[0] = &path
    lea rax, [rsp + 32]
    mov [rsp + 56], rax             ; [rsp+56]  argv[1] = "venom-ar"
    mov qword [rsp + 64], 0         ; [rsp+64]  argv[2] = NULL
    ; [rsp+72]  int status (written by SYS_WAITPID)
    lea rsi, [rsp + 48]             ; rsi  = &argv
    mov rdi, rsp                    ; rdi  = &path
    xor rdx, rdx                    ; rdx  = no environment
    mov rax, 9                      ; SYS_SPAWN(path, argv, envp=nullptr)
    int 0x80
    test rax, rax
    js .spawn_failed
    mov r15, rax                    ; child pid
    mov rdi, r15                    ; bad status pointer - must be rejected
    mov rsi, 0x1000                 ; SYS_WAITPID(child, 0x1000)
    mov rax, 10
    int 0x80
    test rax, rax
    jns .spawn_failed
    lea rsi, [rsp + 72]
    mov rdi, r15                    ; SYS_WAITPID(child, &status)
    mov rax, 10
    int 0x80
    test rax, rax
    js .spawn_failed
    cmp rax, r15
    jne .spawn_failed
    cmp dword [rsp + 72], 42        ; must report the child's exit code
    jne .spawn_failed
    mov rdi, 0                      ; SYS_WAITPID(0) - no children left
    lea rsi, [rsp + 72]
    mov rax, 10
    int 0x80
    test rax, rax
    jns .spawn_failed
    mov rsp, rbp
    pop rbp
    jmp .after_child_msg
.spawn_failed:
    mov rsp, rbp
    pop rbp
    mov rdi, 99
    mov rax, 0
    int 0x80
.spawned_child:
    lea rdi, [rel .child_msg]
    mov rsi, .child_msg_len
    mov rax, 1                      ; SYS_WRITE
    int 0x80
    ; fall into the demo code: it prints its argv (passed by the parent)
    ; and exits 42, which the parent's waitpid must observe.
    jmp .after_child_msg
.child_msg: db "child process speaking", 10
.child_msg_len equ $ - .child_msg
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
    tree = os.path.join(work, "spawn")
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
        ok, shot = wait_for(qemu, tree, "child process speaking", 30)
        if not ok:
            return False, shot
        if "Hello from a genuine ELF64" not in shot:
            return False, shot
        # The child must echo argv[1] ("venom-ar") via the demo's argv loop -
        # proof the parent's args actually reached the child's stack.
        ok, shot = wait_for(qemu, tree, "venom-ar", 15)
        if not ok:
            return False, shot

        type_line(qemu, "wait")
        ok, shot = wait_for(qemu, tree, "exited with code 42", 30)
        if not ok:
            return False, shot

        type_line(qemu, "wait")
        ok, shot = wait_for(qemu, tree, "No child processes", 30)
        if not ok:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-spawn", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-6:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
