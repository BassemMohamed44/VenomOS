#!/usr/bin/env python3
"""Boot VenomOS in QEMU and verify PS/2 mouse movement directions and clamping.

Uses the normal build (no injected program): boots to the shell, switches to
VBE graphics mode with `gfx`, then drives QEMU's emulated PS/2 mouse through
the HMP `mouse_move dx dy` command while reading the 6x6 arrow cursor from the
framebuffer with pmemsave.

Checks:
  - physical UP (monitor dy < 0) decreases screen Y,
  - physical DOWN (monitor dy > 0) increases screen Y,
  - physical LEFT (monitor dx < 0) decreases screen X,
  - physical RIGHT (monitor dx > 0) increases screen X,
  - the cursor is clamped inside the 1024x768 frame on all four edges and
    the old cursor position is restored to the desktop/header color.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG = 0x00102040
BAR = 0x00003A6E
CURSOR_FG = 0x00FFFFFF
CURSOR_W = 6
CURSOR_H = 6
GLYPH = [0x80, 0xC0, 0xE0, 0xF0, 0xF8, 0xFC]
WIDTH = 1024
HEIGHT = 768
START_X = 160
START_Y = 200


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


def wait_until(qemu, work, predicate, seconds=90):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen(qemu, work)
        if predicate(last):
            return True, last
        time.sleep(0.2)
    return False, last


def dump_mem(qemu, work, addr, size, name):
    dump = os.path.join(work, name)
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(f"pmemsave {hex(addr)} {size} {name}\n".encode())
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


def expected_bg(x, y):
    # Rows 0..23 hold the solid graphics-mode header bar; no test position
    # overlaps the welcome text at (8,8)/(8,40).
    return BAR if y < 24 else BG


def check_glyph(qemu, work, phys, pitch, x, y):
    rows = dump_mem(qemu, work, phys + y * pitch, CURSOR_H * pitch, "glyph.bin")
    if len(rows) != CURSOR_H * pitch:
        return False, f"pmemsave failed at cursor ({x},{y})"
    for row in range(CURSOR_H):
        for col in range(CURSOR_W):
            got = struct.unpack_from("<I", rows, row * pitch + (x + col) * 4)[0]
            on = (GLYPH[row] & (0x80 >> col)) != 0
            exp = CURSOR_FG if on else expected_bg(x + col, y + row)
            if got != exp:
                return False, (f"cursor pixel({x + col},{y + row}) = {got:#x}, "
                               f"expected {exp:#x} at cursor ({x},{y})")
    return True, ""


def wait_glyph(qemu, work, phys, pitch, x, y, seconds=10):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        ok, last = check_glyph(qemu, work, phys, pitch, x, y)
        if ok:
            return True, ""
        time.sleep(0.15)
    return False, last


def wait_pixel(qemu, work, phys, pitch, x, y, expected, seconds=10):
    end = time.time() + seconds
    got = None
    while time.time() < end:
        got = read_pixel(qemu, work, phys, pitch, x, y)
        if got == expected:
            return True, got
        time.sleep(0.15)
    return False, got


def move_and_check(qemu, work, phys, pitch, x, y, dx, dy, old_pos=None):
    monitor_cmd(qemu, f"mouse_move {dx} {dy}")
    ok, detail = wait_glyph(qemu, work, phys, pitch, x, y)
    if not ok:
        return False, f"after mouse_move {dx} {dy}: {detail}"
    if old_pos is not None and old_pos != (x, y):
        ox, oy = old_pos
        exp = expected_bg(ox, oy)
        ok, got = wait_pixel(qemu, work, phys, pitch, ox, oy, exp)
        if not ok:
            return False, (f"old cursor pixel({ox},{oy}) = {got!r}, "
                           f"expected restored {exp:#x} after mouse_move {dx} {dy}")
    return True, ""


def run_case(work):
    tree = os.path.join(work, "mouse_dir")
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
        if (magic != 0x31424656 or fb_ok != 1 or width != WIDTH or
                height != HEIGHT or bpp != 32):
            return False, "bad boot framebuffer record: " + rec.hex()

        type_line(qemu, "gfx")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 500, 1, BAR, 15)
        if not ok:
            return False, (f"graphics mode header pixel(500,1) = {got!r}, "
                           f"expected {BAR:#x}")
        ok, detail = wait_glyph(qemu, tree, phys, pitch, START_X, START_Y)
        if not ok:
            return False, "default cursor: " + detail

        x, y = START_X, START_Y

        # UP decreases screen Y, DOWN increases screen Y (each old position
        # must be restored to the background).
        ok, detail = move_and_check(qemu, tree, phys, pitch, x, y - 30,
                                    0, -30, (x, y))
        if not ok:
            return False, "UP: " + detail
        old = (x, y - 30)
        ok, detail = move_and_check(qemu, tree, phys, pitch, x, y + 20,
                                    0, 50, old)
        if not ok:
            return False, "DOWN: " + detail
        y = y + 20

        # LEFT decreases screen X, RIGHT increases screen X.
        ok, detail = move_and_check(qemu, tree, phys, pitch, x - 40, y,
                                    -40, 0, (x, y))
        if not ok:
            return False, "LEFT: " + detail
        x -= 40
        ok, detail = move_and_check(qemu, tree, phys, pitch, x + 70, y,
                                    70, 0, (x, y))
        if not ok:
            return False, "RIGHT: " + detail
        x += 70

        # Left boundary: x clamps to 0.
        for _ in range(3):
            ok, detail = move_and_check(qemu, tree, phys, pitch, 0, y,
                                        -200, 0, (x, y))
            if not ok:
                return False, "LEFT clamp: " + detail
            x = 0
        ok, detail = move_and_check(qemu, tree, phys, pitch, 0, y,
                                    -100, 0, (x, y))
        if not ok:
            return False, "LEFT clamp (extra): " + detail

        # Top boundary: y clamps to 0 in graphics mode.
        ok, detail = move_and_check(qemu, tree, phys, pitch, 0, 20,
                                    0, -200, (0, y))
        if not ok:
            return False, "UP clamp: " + detail
        ok, detail = move_and_check(qemu, tree, phys, pitch, 0, 0,
                                    0, -200, (0, 20))
        if not ok:
            return False, "UP clamp to 0: " + detail
        y = 0
        ok, detail = move_and_check(qemu, tree, phys, pitch, 0, 0,
                                    0, -100, (0, 0))
        if not ok:
            return False, "UP clamp (extra): " + detail

        # Bottom boundary: y clamps to height - 6 = 762.
        for _ in range(4):
            new_y = min(y + 200, 762)
            ok, detail = move_and_check(qemu, tree, phys, pitch, 0, new_y,
                                        0, 200, (0, y))
            if not ok:
                return False, "DOWN clamp: " + detail
            y = new_y
        ok, detail = move_and_check(qemu, tree, phys, pitch, 0, 762,
                                    0, 100, (0, 762))
        if not ok:
            return False, "DOWN clamp (extra): " + detail

        # Right boundary: x clamps to width - 6 = 1018.
        for _ in range(6):
            new_x = min(x + 200, 1018)
            ok, detail = move_and_check(qemu, tree, phys, pitch, new_x, 762,
                                        200, 0, (x, 762))
            if not ok:
                return False, "RIGHT clamp: " + detail
            x = new_x
        ok, detail = move_and_check(qemu, tree, phys, pitch, 1018, 762,
                                    100, 0, (1018, 762))
        if not ok:
            return False, "RIGHT clamp (extra): " + detail

        # A final interior move back up-left confirms recovery from the edges.
        ok, detail = move_and_check(qemu, tree, phys, pitch, 800, 300,
                                    -218, -462, (1018, 762))
        if not ok:
            return False, "interior recovery: " + detail
        return True, ""
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  mouse-direction", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
