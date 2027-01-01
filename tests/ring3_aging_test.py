#!/usr/bin/env python3
"""Boot VenomOS in QEMU and check that scheduler aging prevents starvation.

The injected hello.elf, as parent (started by the shell with no child
argument), raises its own priority to 15, spawns the child (which stays at
the default 0), and then spins, sleeping in 1-tick steps so it is always
Ready and always outranks the child by base priority. Without aging the
child would be starved forever; with aging it gains one effective step per
10 ticks spent Ready and reaches the parent's band within about 150 ticks,
so it runs, prints "aging-child-ran" and exits 42. The parent waits for that
exit code before exiting 42 itself. Failure exits 77/99, which the shell's
wait then reports.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INJECTED = f"""
    mov rax, [rsp]                   ; argc
    cmp rax, 2
    jb .aging_parent
    mov rax, [rsp + 16]              ; argv[1]
    movzx eax, byte [rax]
    cmp al, 'a'
    je .aging_child
    jmp .aging_fail_p
.aging_parent:
    push rbp
    mov rbp, rsp
    sub rsp, 80                      ; work area (stack must stay 16-aligned)
    mov rax, 0x6c652e6f6c6c6568      ; [rsp]     "hello.el"
    mov [rsp], rax
    mov word [rsp + 8], 0x0066       ; [rsp+8]   "f\\0"
    mov rax, 0x0000000000000061      ; [rsp+16]  "a\\0"
    mov [rsp + 16], rax
    lea rax, [rsp]
    mov [rsp + 24], rax              ; argv[0] = "hello.elf"
    lea rax, [rsp + 16]
    mov [rsp + 32], rax              ; argv[1] = "a"
    mov qword [rsp + 40], 0          ; argv[2] = NULL
    ; [rsp+48] int status (written by SYS_WAITPID)

    mov rsi, 15
    xor rdi, rdi                     ; SETPRIO(self, 15)
    mov rax, 26
    int 0x80
    test rax, rax
    jnz .aging_fail_p
    xor rdi, rdi
    mov rax, 27                      ; read it back
    int 0x80
    cmp rax, 15
    jne .aging_fail_p

    lea rsi, [rsp + 24]
    mov rdi, rsp
    xor rdx, rdx
    mov rax, 9                       ; SYS_SPAWN(hello.elf, argv)
    int 0x80
    test rax, rax
    js .aging_fail_p
    mov r10, rax

    mov rdi, r10                     ; the child keeps its base priority 0
    mov rax, 27
    int 0x80
    cmp rax, 0
    jne .aging_fail_p

    mov rax, 5                       ; SYS_UPTIME: spin for at most
    int 0x80                         ; 400 ticks, then wait for the child
.aging_spin:
    mov rax, 5
    int 0x80
    sub rax, r11                     ; 400 ticks is ~22s: far past the ~155
    cmp rax, 400                     ; ticks it takes the child to age up
    jae .aging_wait
    jmp .aging_spin
.aging_wait:
    mov rdi, r10
    lea rsi, [rsp + 48]
    mov rax, 10                      ; SYS_WAITPID
    int 0x80
    test rax, rax
    js .aging_fail_p
    cmp rax, r10
    jne .aging_fail_p
    cmp dword [rsp + 48], 42         ; child self-check passed
    jne .aging_fail_p

    mov rsp, rbp
    pop rbp
    mov rdi, 42
    mov rax, 0
    int 0x80
.aging_fail_p:
    mov rsp, rbp
    pop rbp
    mov rdi, 99
    mov rax, 0
    int 0x80
.aging_child:
    mov rdi, 5
    mov rax, 2                       ; SLEEP 5: be created, then go Ready
    int 0x80
    lea rdi, [rel .child_msg]
    mov rsi, .child_msg_len
    mov rax, 1                       ; SYS_WRITE: reached only via aging
    int 0x80
    jmp .after_child_msg             ; demo prints argv, exits 42
.child_msg: db "aging-child-ran", 10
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


def wait_for(qemu, work, text, seconds=120):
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
    tree = os.path.join(work, "aging")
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
        # The child can only print this via the aging bonus: its base
        # priority (0) stays far below the spinning parent's (15).
        ok, shot = wait_for(qemu, tree, "aging-child-ran", 180)
        if not ok:
            return False, shot
        # shell reaps the parent (its exit code is the test result)
        type_line(qemu, "wait")
        ok, shot = wait_for(qemu, tree, "exited with code 42", 60)
        if not ok:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-aging", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-6:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
