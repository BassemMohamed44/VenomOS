#!/usr/bin/env python3
"""Boot VenomOS in QEMU and run the Stage 16 GUI app end to end.

The real `gui.elf` seeded into VenomFS at boot is started with `run gui.elf`,
then the display switches to VBE graphics mode with `gfx`. The host checks:

  - the app creates its window and widgets in graphics mode,
  - clicking "Click me" shows the pressed state and updates the "Clicks: N"
    label live on release (twice, proving live recomposition),
  - clicking "Quit" shows the pressed state and closes the window (desktop
    background visible again).
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BG = 0x00102040
ACTIVE_BORDER = 0x00FFFFFF
ACTIVE_BODY = 0x001E3A5F
ACTIVE_TEXT = 0x00FFFFFF
BUTTON_BG = 0x003A6EA5
BUTTON_PRESSED = 0x001B3A5C
BUTTON_BORDER = 0x00D0D7DE
CURSOR_FG = 0x00FFFFFF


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


def dump_mem(qemu, work, phys, size, name="gui_app.bin"):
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


def crop(rows, pitch, x, y, w, h):
    if len(rows) < h * pitch:
        return b""
    out = bytearray()
    for row in range(h):
        base = row * pitch + x * 4
        out.extend(rows[base:base + w * 4])
    return bytes(out)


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


def click(qemu, tree, phys, pitch, press_x, press_y):
    monitor_cmd(qemu, "mouse_button 1")
    ok, got = wait_pixel(qemu, tree, phys, pitch, press_x, press_y,
                         BUTTON_PRESSED, 15)
    if not ok:
        return False, (f"pressed pixel({press_x},{press_y}) = {got!r}, "
                       f"expected {BUTTON_PRESSED:#x}")
    monitor_cmd(qemu, "mouse_button 0")
    ok, got = wait_pixel(qemu, tree, phys, pitch, press_x, press_y,
                         BUTTON_BG, 15)
    if not ok:
        return False, (f"released pixel({press_x},{press_y}) = {got!r}, "
                       f"expected {BUTTON_BG:#x}")
    return True, ""


def run_case(work):
    tree = os.path.join(work, "gui_app")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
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

        type_line(qemu, "run gui.elf")
        ok, shot = wait_until(
            qemu, tree, lambda s: "Process queued" in s, 30)
        if not ok:
            return False, "gui.elf did not start:\n" + shot

        type_line(qemu, "gfx")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 450, 300, ACTIVE_BODY, 30)
        if not ok:
            return False, (f"GUI app window did not compose: pixel(450,300) = "
                           f"{got!r}, expected {ACTIVE_BODY:#x}")

        if read_pixel(qemu, tree, phys, pitch, 800, 600) != BG:
            return False, "desktop background is wrong"
        if read_pixel(qemu, tree, phys, pitch, 100, 100) != ACTIVE_BORDER:
            return False, "active window border is wrong"
        if read_pixel(qemu, tree, phys, pitch, 120, 189) != BUTTON_BG:
            return False, "increment button did not start in normal state"
        if read_pixel(qemu, tree, phys, pitch, 300, 189) != BUTTON_BG:
            return False, "quit button did not start in normal state"
        if read_pixel(qemu, tree, phys, pitch, 111, 187) != BUTTON_BORDER:
            return False, "increment button border is wrong"
        if read_pixel(qemu, tree, phys, pitch, 291, 187) != BUTTON_BORDER:
            return False, "quit button border is wrong"

        # Title label "Stage 16 GUI" at (121,127) and counter at (121,157).
        rows = read_rows(qemu, tree, phys, pitch, 127, 8)
        title_px = count_color(rows, pitch, 121, 127, 96, 8, ACTIVE_TEXT)
        if title_px < 30:
            return False, f"title label only {title_px} white pixels"
        rows = read_rows(qemu, tree, phys, pitch, 157, 8)
        zero_px = count_color(rows, pitch, 121, 157, 72, 8, ACTIVE_TEXT)
        if zero_px < 20:
            return False, f"counter label only {zero_px} white pixels"
        counter_before = crop(rows, pitch, 121, 157, 72, 8)

        # Click "Click me" twice (the default pointer is inside the button).
        ok, detail = click(qemu, tree, phys, pitch, 120, 189)
        if not ok:
            return False, detail
        deadline = time.time() + 10
        counter_one = b""
        while time.time() < deadline:
            rows = read_rows(qemu, tree, phys, pitch, 157, 8)
            counter_one = crop(rows, pitch, 121, 157, 72, 8)
            if counter_one != counter_before:
                break
            time.sleep(0.2)
        if counter_one == counter_before:
            return False, "counter label did not change after first click"
        one_px = count_color(rows, pitch, 121, 157, 72, 8, ACTIVE_TEXT)
        if one_px < 15:
            return False, f"updated counter label only {one_px} white pixels"

        ok, detail = click(qemu, tree, phys, pitch, 120, 189)
        if not ok:
            return False, detail
        deadline = time.time() + 10
        counter_two = b""
        while time.time() < deadline:
            rows = read_rows(qemu, tree, phys, pitch, 157, 8)
            counter_two = crop(rows, pitch, 121, 157, 72, 8)
            if counter_two != counter_one:
                break
            time.sleep(0.2)
        if counter_two == counter_one:
            return False, "counter label did not change after second click"

        # Move from (160,200) to the Quit button center (351,207) in two steps:
        # right 191px and down 7px. The cursor's bottom-right glyph pixel at
        # (356,212) is below the button caption and must turn white only if
        # the pointer lands at the corrected Y coordinate (not y=193).
        monitor_cmd(qemu, "mouse_move 100 0")
        time.sleep(0.3)
        monitor_cmd(qemu, "mouse_move 91 7")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 356, 212,
                             CURSOR_FG, 15)
        if not ok:
            return False, (f"cursor not at Quit center (351,207): pixel(356,212) "
                           f"= {got!r}, expected {CURSOR_FG:#x}")
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 300, 189,
                             BUTTON_PRESSED, 15)
        if not ok:
            return False, (f"quit button pressed pixel(300,189) = {got!r}, "
                           f"expected {BUTTON_PRESSED:#x}")
        monitor_cmd(qemu, "mouse_button 0")

        ok, got = wait_pixel(qemu, tree, phys, pitch, 450, 300, BG, 15)
        if not ok:
            return False, (f"window did not close after Quit: pixel(450,300) = "
                           f"{got!r}, expected {BG:#x}")
        return True, ""
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  gui-app", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
