#!/usr/bin/env python3
"""Boot VenomOS in QEMU and exercise the Stage 14.4 window manager.

An injected ring 3 program calls syscalls 35-40 (win_create, win_move,
win_close, win_active, win_get_active, win_info) and 45 (win_set_flags) and
checks:
  - initial state has no active window and invalid ids fail,
  - win_set_flags accepts a valid id and rejects an unknown one,
  - zero-width and oversized-height geometry is rejected,
  - create assigns ids 1..8, sets the new window active and clamps position,
  - the 24-byte info layout and active flag are correct,
  - move clamps to the screen, invalid ids fail,
  - set_active switches the active window; invalid ids fail,
  - a ninth window fails when the pool is full,
  - closing a non-active window frees its slot for reuse,
  - closing the active window falls back to the highest remaining id,
  - NULL/unmapped info pointers are rejected,
  - closing all windows returns the active id to 0.
Prints WPASS on success, WFAIL on failure, then falls through into the
normal demo program.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INJECTED = """
    ; --- Stage 14.4 window manager test (injected at _start).
    cld

    ; Initial state: no active window; info/close on id 1 fail.
    mov eax, 39
    int 0x80
    test rax, rax
    jnz .f
    mov edi, 1
    lea rsi, [rel .i]
    mov eax, 40
    int 0x80
    cmp rax, -1
    jne .f
    mov edi, 1
    mov eax, 37
    int 0x80
    cmp rax, -1
    jne .f

    ; Invalid geometry: zero width and oversized height are rejected.
    xor edi, edi
    xor esi, esi
    xor edx, edx
    mov r10d, 10
    mov eax, 35
    int 0x80
    cmp rax, -1
    jne .f
    mov edx, 10
    mov r10d, 769
    mov eax, 35
    int 0x80
    cmp rax, -1
    jne .f

    ; Window 1 at (10,20,100,80) becomes active.
    mov edi, 10
    mov esi, 20
    mov edx, 100
    mov r10d, 80
    mov eax, 35
    int 0x80
    cmp rax, 1
    jne .f

    ; Stage 17.3: win_set_flags(45) accepts a known window and rejects an
    ; unknown id; flags 0 clears the fixed flag again.
    mov edi, 9
    mov esi, 1
    mov eax, 45
    int 0x80
    cmp rax, -1
    jne .f
    mov edi, 1
    mov esi, 1
    mov eax, 45
    int 0x80
    test rax, rax
    jnz .f
    mov edi, 1
    xor esi, esi
    mov eax, 45
    int 0x80
    test rax, rax
    jnz .f

    mov eax, 39
    int 0x80
    cmp rax, 1
    jne .f
    mov edi, 1
    lea rdx, [rel .e1]
    call .b

    ; NULL and unmapped info pointers are rejected.
    xor esi, esi
    mov edi, 1
    mov eax, 40
    int 0x80
    cmp rax, -1
    jne .f
    mov rsi, 0x7FFF000000000000
    mov edi, 1
    mov eax, 40
    int 0x80
    cmp rax, -1
    jne .f

    ; Window 2 with negative coordinates clamps to (0,0) and is active.
    mov edi, -5
    mov esi, -6
    mov edx, 200
    mov r10d, 100
    mov eax, 35
    int 0x80
    cmp rax, 2
    jne .f
    mov eax, 39
    int 0x80
    cmp rax, 2
    jne .f
    mov edi, 2
    lea rdx, [rel .e2]
    call .b
    mov edi, 1
    call .a
    cmp dword [rel .i + 20], 0
    jne .f

    ; Move window 1 to (50,60), then clamp to (924,688).
    mov edi, 1
    mov esi, 50
    mov edx, 60
    mov eax, 36
    int 0x80
    test rax, rax
    jnz .f
    mov edi, 1
    call .a
    mov rax, 0x0000003C00000032
    cmp qword [rel .i + 4], rax
    jne .f
    mov edi, 1
    mov esi, 5000
    mov edx, 5000
    mov eax, 36
    int 0x80
    test rax, rax
    jnz .f
    mov edi, 1
    call .a
    mov rax, 0x000002B00000039C
    cmp qword [rel .i + 4], rax
    jne .f
    mov edi, 9
    xor esi, esi
    xor edx, edx
    mov eax, 36
    int 0x80
    cmp rax, -1
    jne .f

    ; set_active switches the active window; invalid id fails.
    mov edi, 1
    mov eax, 38
    int 0x80
    test rax, rax
    jnz .f
    mov eax, 39
    int 0x80
    cmp rax, 1
    jne .f
    mov edi, 1
    call .a
    cmp dword [rel .i + 20], 1
    jne .f
    mov edi, 9
    mov eax, 38
    int 0x80
    cmp rax, -1
    jne .f

    ; Fill the pool with windows 3..8.
    mov r12d, 3
.l:
    xor edi, edi
    xor esi, esi
    mov edx, 10
    mov r10d, 10
    mov eax, 35
    int 0x80
    cmp rax, r12
    jne .f
    inc r12d
    cmp r12d, 9
    jne .l

    ; Pool is full: a ninth window fails and the active id stays 8.
    xor edi, edi
    xor esi, esi
    mov edx, 10
    mov r10d, 10
    mov eax, 35
    int 0x80
    cmp rax, -1
    jne .f
    mov eax, 39
    int 0x80
    cmp rax, 8
    jne .f

    ; Closing non-active window 4 frees its slot for reuse.
    mov edi, 4
    mov eax, 37
    int 0x80
    test rax, rax
    jnz .f
    mov edi, 4
    mov eax, 37
    int 0x80
    cmp rax, -1
    jne .f
    xor edi, edi
    xor esi, esi
    mov edx, 10
    mov r10d, 10
    mov eax, 35
    int 0x80
    cmp rax, 4
    jne .f
    mov eax, 39
    int 0x80
    cmp rax, 4
    jne .f
    mov edi, 4
    lea rdx, [rel .e3]
    call .b

    ; Closing the active window falls back to the highest remaining id.
    mov edi, 4
    mov eax, 37
    int 0x80
    test rax, rax
    jnz .f
    mov eax, 39
    int 0x80
    cmp rax, 8
    jne .f
    mov edi, 8
    mov eax, 37
    int 0x80
    test rax, rax
    jnz .f
    mov eax, 39
    int 0x80
    cmp rax, 7
    jne .f

    ; Close all ids (2, 4 and 8 are already closed and return -1).
    mov r12d, 1
.m:
    mov edi, r12d
    mov eax, 37
    int 0x80
    inc r12d
    cmp r12d, 9
    jne .m
    mov eax, 39
    int 0x80
    test rax, rax
    jnz .f

    ; Empty pool can be reused from id 1 and closed again.
    xor edi, edi
    xor esi, esi
    mov edx, 10
    mov r10d, 10
    mov eax, 35
    int 0x80
    cmp rax, 1
    jne .f
    mov edi, 1
    mov eax, 37
    int 0x80
    test rax, rax
    jnz .f
    mov eax, 39
    int 0x80
    test rax, rax
    jnz .f

    lea rdi, [rel .p]
    mov esi, 6
    mov eax, 1
    int 0x80
    jmp .d

.f:
    lea rdi, [rel .q]
    mov esi, 6
    mov eax, 1
    int 0x80
    mov edi, 99
    xor eax, eax
    int 0x80

    ; Helper: edi = id, reads Info into .i and fails unless the call works.
.a:
    lea rsi, [rel .i]
    mov eax, 40
    int 0x80
    test rax, rax
    jnz .f
    ret

    ; Helper: edi = id, rdx = expected 24-byte Info.
.b:
    call .a
    lea rsi, [rel .i]
    mov rdi, rdx
    mov ecx, 6
    repe cmpsd
    jne .f
    ret

.d:

    section .bss
    align 4
    .i: resb 24

    section .rodata
    .e1: dd 1, 10, 20, 100, 80, 1
    .e2: dd 2, 0, 0, 200, 100, 1
    .e3: dd 4, 0, 0, 10, 10, 1
    .p: db "WPASS", 10
    .q: db "WFAIL", 10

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
        time.sleep(0.2)
    return False, last


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.09)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def run_case(work):
    tree = os.path.join(work, "window")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    asm = os.path.join(tree, "kernel", "demo_elf.asm")
    with open(asm, newline="") as f:
        source = f.read()
    with open(asm, "w", newline="") as f:
        f.write(source.replace("_start:", "_start:\n" + INJECTED, 1))
    # Keep the PIE demo uninjected and zero the embedded PIE blob in this
    # temp tree so the injected ET_EXEC test program stays inside the kernel
    # .rodata page (PIE loading itself is covered by ring3_pie_test.py).
    with open(os.path.join(tree, "kernel", "demo_pie_elf.asm"), "w",
              newline="") as f:
        f.write(source)
    with open(os.path.join(tree, "kernel", "demo_pie_hello_blob.asm"), "w",
              newline="") as f:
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
    mk_path = os.path.join(tree, "Makefile")
    with open(mk_path, newline="") as f:
        makefile = f.read()
    nl = "\r\n" if "\r\n" in makefile else "\n"
    old_rule = (
        "$(BUILD_DIR)/demo_hello_pie.elf: $(BUILD_DIR)/demo_elf_obj.o | $(BUILD_DIR)\n"
        "\t$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack -o $(BUILD_DIR)/demo_hello_pie.elf $(BUILD_DIR)/demo_elf_obj.o"
    ).replace("\n", nl)
    new_rule = (
        "$(BUILD_DIR)/demo_pie_elf_obj.o: $(KERNEL_DIR)/demo_pie_elf.asm | $(BUILD_DIR)\n"
        "\t$(ASM) -f elf64 $(KERNEL_DIR)/demo_pie_elf.asm -o $(BUILD_DIR)/demo_pie_elf_obj.o\n\n"
        "$(BUILD_DIR)/demo_hello_pie.elf: $(BUILD_DIR)/demo_pie_elf_obj.o | $(BUILD_DIR)\n"
        "\t$(LD) -m elf_x86_64 -pie -static --no-dynamic-linker -z noexecstack -o $(BUILD_DIR)/demo_hello_pie.elf $(BUILD_DIR)/demo_pie_elf_obj.o"
    ).replace("\n", nl)
    if old_rule not in makefile:
        return False, "PIE demo Makefile rule not found"
    with open(mk_path, "w", newline="") as f:
        f.write(makefile.replace(old_rule, new_rule, 1))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stdout + "\n" + built.stderr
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
        ok, shot = wait_until(qemu, tree, lambda s: "Loading hello.elf" in s, 30)
        if not ok:
            return False, "run command not accepted:\n" + shot
        ok, shot = wait_until(
            qemu, tree, lambda s: "WPASS" in s or "WFAIL" in s, 30)
        if not ok or "WPASS" not in shot or "WFAIL" in shot:
            return False, "window test failed:\n" + shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-window", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
