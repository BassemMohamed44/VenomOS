#!/usr/bin/env python3
"""Boot VenomOS in QEMU and verify the Stage 15.2 GUI event loop.

An injected ring 3 program creates two overlapping windows with labels and
buttons, then blocks in a polling loop on SYS_GUI_POLL (44). The host switches
to VBE graphics mode with `gfx`, clicks the button under the default cursor
position via QEMU's monitor, and checks:

  - the topmost (active) window receives the click, not the overlapping
    inactive window's button behind it,
  - the button shows its pressed color while the left button is held and
    returns to the normal color on release,
  - SYS_GUI_POLL delivers the click only after the release, with the correct
    widget id, window id and screen coordinates (160, 200),
  - the program's reaction (SYS_WIDGET_SET_TEXT updating a label and the
    button caption) is recomposited live.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BG = 0x00102040
ACTIVE_BODY = 0x001E3A5F
INACTIVE_BODY = 0x00151F2E
ACTIVE_TEXT = 0x00FFFFFF
BUTTON_BG = 0x003A6EA5
BUTTON_PRESSED = 0x001B3A5C
BUTTON_TEXT = 0x00FFFFFF

INJECTED = """
    ; --- Stage 15.2 GUI event loop test (injected at _start).
    cld

    ; Hide the cursor so timer repaints do not perturb pixel checks.
    xor edi, edi
    mov eax, 33
    int 0x80

    ; SYS_GUI_POLL rejects NULL and unmapped output pointers.
    xor edi, edi
    mov eax, 44
    int 0x80
    cmp rax, -1
    jne .e_fail
    mov rdi, 0x7FFF000000000000
    mov eax, 44
    int 0x80
    cmp rax, -1
    jne .e_fail

    ; Active window 1 (100,100,400,240), client origin (101,117).
    mov edi, 100
    mov esi, 100
    mov edx, 400
    mov r10d, 240
    mov eax, 35
    int 0x80
    cmp rax, 1
    jne .e_fail

    ; Inactive window 2 (0,0,500,400) placed behind it.
    xor edi, edi
    xor esi, esi
    mov edx, 500
    mov r10d, 400
    mov eax, 35
    int 0x80
    cmp rax, 2
    jne .e_fail
    mov edi, 1
    mov eax, 38
    int 0x80
    test rax, rax
    jnz .e_fail

    ; Window 1: marker label id 1, button id 2 covering (160,200).
    lea rdi, [rel .spec_l1]
    mov eax, 41
    int 0x80
    cmp rax, 1
    jne .e_fail
    lea rdi, [rel .spec_b1]
    mov eax, 41
    int 0x80
    cmp rax, 2
    jne .e_fail

    ; Window 2: label id 3 and a button id 4 behind window 1's button.
    lea rdi, [rel .spec_l2]
    mov eax, 41
    int 0x80
    cmp rax, 3
    jne .e_fail
    lea rdi, [rel .spec_b2]
    mov eax, 41
    int 0x80
    cmp rax, 4
    jne .e_fail

    lea rdi, [rel .grdy]
    mov esi, 5
    mov eax, 1
    int 0x80

.e_loop:
    lea rdi, [rel .e_ev]
    mov eax, 44
    int 0x80
    cmp rax, -1
    je .e_bad
    test rax, rax
    jz .e_sleep

    ; A click event: type 1, widget 2, window 1, screen (160,200).
    cmp dword [rel .e_ev], 1
    jne .e_bad
    cmp dword [rel .e_ev + 4], 2
    jne .e_bad
    cmp dword [rel .e_ev + 8], 1
    jne .e_bad
    cmp dword [rel .e_ev + 12], 160
    jne .e_bad
    cmp dword [rel .e_ev + 16], 200
    jne .e_bad

    ; Clear the marker label and relabel the clicked button.
    mov edi, 1
    lea rsi, [rel .empty]
    mov eax, 42
    int 0x80
    test rax, rax
    jnz .e_bad
    mov edi, 2
    lea rsi, [rel .done]
    mov eax, 42
    int 0x80
    test rax, rax
    jnz .e_bad
    xor edi, edi
    xor eax, eax
    int 0x80

.e_sleep:
    mov edi, 1
    mov eax, 2
    int 0x80
    jmp .e_loop

.e_bad:
    mov edi, 99
    xor eax, eax
    int 0x80

.e_fail:
    lea rdi, [rel .efail]
    mov esi, 6
    mov eax, 1
    int 0x80
    mov edi, 99
    xor eax, eax
    int 0x80

    section .rodata
    align 4
    .spec_l1: dd 1, 10, 10, 1, 140, 16
              db "WAIT", 0
              times 19 db 0
    .spec_b1: dd 1, 10, 60, 2, 140, 32
              db "Press", 0
              times 18 db 0
    .spec_l2: dd 2, 10, 10, 1, 120, 16
              db "Back", 0
              times 19 db 0
    .spec_b2: dd 2, 100, 150, 2, 200, 80
              db "Hidden", 0
              times 17 db 0
    .empty: db 0
    .done:  db "Done", 0
    .grdy:  db "GRDY", 10
    .efail: db "EFAIL", 10

    section .bss
    align 4
    .e_ev: resb 20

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


def dump_mem(qemu, work, phys, size, name="gui_event.bin"):
    dump = os.path.join(work, name)
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(f"pmemsave {hex(phys)} {size} {name}\n".encode())
    qemu.stdin.flush()
    for _ in range(80):
        time.sleep(0.1)
        if os.path.exists(dump) and os.path.getsize(dump) == size:
            with open(dump, "rb") as f:
                return f.read()
    return b""


def read_pixel(qemu, work, phys, pitch, x, y):
    data = dump_mem(qemu, work, phys + y * pitch + x * 4, 4, "px.bin")
    if len(data) != 4:
        return None
    return struct.unpack("<I", data)[0]


def read_rows(qemu, work, phys, pitch, y, rows):
    return dump_mem(qemu, work, phys + y * pitch, rows * pitch, "rows.bin")


def count_color(rows, pitch, x, y, w, h, color):
    if len(rows) < h * pitch:
        return -1
    count = 0
    for row in range(h):
        base = row * pitch + x * 4
        for col in range(w):
            px = struct.unpack_from("<I", rows, base + col * 4)[0]
            if px == color:
                count += 1
    return count


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.09)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def monitor_cmd(qemu, line):
    qemu.stdin.write((line + "\n").encode())
    qemu.stdin.flush()


def wait_pixel(qemu, tree, phys, pitch, x, y, expected, seconds=15):
    deadline = time.time() + seconds
    got = None
    while time.time() < deadline:
        got = read_pixel(qemu, tree, phys, pitch, x, y)
        if got == expected:
            return True, got
        time.sleep(0.2)
    return False, got


def run_case(work):
    tree = os.path.join(work, "gui_event")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    asm = os.path.join(tree, "kernel", "demo_elf.asm")
    with open(asm, newline="") as f:
        source = f.read()
    with open(asm, "w", newline="") as f:
        f.write(source.replace("_start:", "_start:\n" + INJECTED, 1))
    # Zero the embedded PIE blob so the injected ET_EXEC program stays inside
    # the kernel .rodata page (PIE loading is covered by ring3_pie_test.py).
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
            return False, "no shell prompt:\n" + shot

        rec = dump_mem(qemu, tree, 0x8F00, 20, "rec.bin")
        if len(rec) != 20:
            return False, "pmemsave failed for boot framebuffer record"
        magic, phys, width, height, pitch, bpp, fb_ok, mode = struct.unpack(
            "<IIHHHBBH", rec[:18])
        if magic != 0x31424656 or fb_ok != 1 or width != 1024 or height != 768 or bpp != 32:
            return False, "bad boot framebuffer record: " + rec.hex()

        type_line(qemu, "run hello.elf")
        ok, shot = wait_until(
            qemu, tree, lambda s: "GRDY" in s or "EFAIL" in s, 30)
        if not ok or "GRDY" not in shot or "EFAIL" in shot:
            return False, "GUI event setup failed:\n" + shot

        # The polling program is alive; switch the display to graphics.
        type_line(qemu, "gfx")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 450, 250, ACTIVE_BODY, 30)
        if not ok:
            return False, (f"GUI scene did not compose: pixel(450,250) = {got!r}, "
                           f"expected {ACTIVE_BODY:#x}")

        if read_pixel(qemu, tree, phys, pitch, 450, 50) != INACTIVE_BODY:
            return False, "inactive window background is wrong"
        if read_pixel(qemu, tree, phys, pitch, 1023, 767) != BG:
            return False, "desktop background is wrong"

        # Marker label "WAIT" at (111,127), white on the active window.
        rows = read_rows(qemu, tree, phys, pitch, 127, 8)
        wait_px = count_color(rows, pitch, 111, 127, 32, 8, ACTIVE_TEXT)
        if wait_px < 10:
            return False, f"marker label only {wait_px} white pixels"

        # Button starts in its normal state at (120,180).
        if read_pixel(qemu, tree, phys, pitch, 120, 180) != BUTTON_BG:
            return False, "button did not start in normal state"
        rows = read_rows(qemu, tree, phys, pitch, 189, 8)
        press_px = count_color(rows, pitch, 115, 189, 40, 8, BUTTON_TEXT)
        if press_px < 20:
            return False, f"button caption only {press_px} white pixels"

        # Press and hold the left button at the default cursor position.
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 120, 180,
                             BUTTON_PRESSED, 15)
        if not ok:
            return False, (f"button did not draw pressed state: pixel(120,180) = "
                           f"{got!r}, expected {BUTTON_PRESSED:#x}")

        # Release: click event must be delivered and the UI updated.
        monitor_cmd(qemu, "mouse_button 0")
        deadline = time.time() + 15
        marker = 1
        while time.time() < deadline:
            if read_pixel(qemu, tree, phys, pitch, 120, 180) == BUTTON_BG:
                rows = read_rows(qemu, tree, phys, pitch, 127, 8)
                marker = count_color(rows, pitch, 111, 127, 32, 8, ACTIVE_TEXT)
                if marker == 0:
                    break
            time.sleep(0.2)
        if marker != 0:
            return False, f"marker label was not cleared after click (pixels={marker})"
        if read_pixel(qemu, tree, phys, pitch, 120, 180) != BUTTON_BG:
            return False, "button did not return to normal state after release"

        # Caption "Done" is 32px wide; the old fifth glyph must be gone.
        rows = read_rows(qemu, tree, phys, pitch, 189, 8)
        done_px = count_color(rows, pitch, 115, 189, 32, 8, BUTTON_TEXT)
        stale_px = count_color(rows, pitch, 147, 189, 8, 8, BUTTON_TEXT)
        if done_px < 15 or stale_px != 0:
            return False, (f"button caption update failed: kept={done_px}, "
                           f"stale={stale_px}")
        return True, ""
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-gui-event", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
