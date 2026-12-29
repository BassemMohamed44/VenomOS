#!/usr/bin/env python3
"""Boot VenomOS in QEMU and verify the Stage 14.2 double-buffered framebuffer.

Drawing operations render into an off-screen back buffer; only present() /
present_rect() copy pixels into the hardware linear frame. The `fbtest`
shell command runs the kernel's staging self-test (draw to back buffer ->
display unchanged -> present -> display updated) and then draws a demo
shape set (line, rectangle outline, filled rectangle) and flushes it with a
partial present_rect. This test checks both the PASS line in the VGA text
console and the exact pixels in the hardware framebuffer via pmemsave.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG = 0x00102040
BLACK = 0x00000000
RED = 0x00FF0000
GREEN = 0x0000FF00
BLUE = 0x000000FF
YELLOW = 0x00FFFF00

REGION_X, REGION_Y = 100, 600
REGION_W, REGION_H = 240, 100


def bresenham(x0, y0, x1, y1):
    dx = abs(x1 - x0)
    sx = 1 if x0 < x1 else -1
    dy = -abs(y1 - y0)
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    pts = []
    while True:
        pts.append((x0, y0))
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy
    return pts


def expected_region():
    px = {}
    for y in range(REGION_Y, REGION_Y + REGION_H):
        for x in range(REGION_X, REGION_X + REGION_W):
            px[(x, y)] = BLACK
    for x in range(110, 211):
        px[(x, 610)] = RED
    for x, y in bresenham(110, 620, 210, 670):
        px[(x, y)] = GREEN
    for x in range(250, 310):
        px[(x, 610)] = BLUE
        px[(x, 659)] = BLUE
    for y in range(610, 660):
        px[(250, y)] = BLUE
        px[(309, y)] = BLUE
    for y in range(625, 645):
        for x in range(270, 290):
            px[(x, y)] = YELLOW
    return px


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


def dump_mem(qemu, work, phys, size, name="mem.bin"):
    dump = os.path.join(work, name)
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(f"pmemsave {hex(phys)} {size} {name}\n".encode())
    qemu.stdin.flush()
    for _ in range(50):
        time.sleep(0.1)
        if os.path.exists(dump) and os.path.getsize(dump) == size:
            with open(dump, "rb") as f:
                return f.read()
    return b""


def wait_for_text(qemu, work, text, seconds=60):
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
        time.sleep(0.12)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def run_case(work):
    tree = os.path.join(work, "fbdb")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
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
        ok, shot = wait_for_text(qemu, tree, "VenomOS>")
        if not ok:
            return False, "no shell prompt:\n" + shot

        rec = dump_mem(qemu, tree, 0x8F00, 20, "rec.bin")
        if len(rec) != 20:
            return False, "pmemsave failed for boot framebuffer record"
        magic, phys, width, height, pitch, bpp, fb_ok, mode = struct.unpack(
            "<IIHHHBBH", rec[:18])
        if magic != 0x31424656 or fb_ok != 1 or width != 1024 or height != 768 or bpp != 32:
            return False, "bad boot framebuffer record: " + rec.hex()

        before = dump_mem(qemu, tree, phys + REGION_Y * pitch, pitch, "before.bin")
        if len(before) != pitch or struct.unpack_from("<I", before, REGION_X * 4)[0] != BG:
            return False, "demo region is not background before fbtest"

        type_line(qemu, "fbtest")
        ok, shot = wait_for_text(qemu, tree, "Framebuffer double-buffer self-test: PASS", 30)
        if not ok:
            return False, "double-buffer self-test did not PASS:\n" + shot

        data = dump_mem(qemu, tree, phys + REGION_Y * pitch, REGION_H * pitch, "region.bin")
        if len(data) != REGION_H * pitch:
            return False, "pmemsave failed for demo region"
        expected = expected_region()
        for y in range(REGION_Y, REGION_Y + REGION_H):
            row = data[(y - REGION_Y) * pitch:(y - REGION_Y + 1) * pitch]
            for x in range(REGION_X, REGION_X + REGION_W):
                got = struct.unpack_from("<I", row, x * 4)[0]
                want = expected[(x, y)]
                if got != want:
                    return False, f"pixel({x},{y}) = {hex(got)}, expected {hex(want)}"

        # A partial present must leave outside pixels untouched.
        for (x, y) in ((REGION_X - 1, 650), (REGION_X + REGION_W, 650),
                       (150, REGION_Y - 1), (150, REGION_Y + REGION_H)):
            data = dump_mem(qemu, tree, phys + y * pitch + x * 4, 4, "edge.bin")
            if len(data) != 4 or struct.unpack("<I", data)[0] != BG:
                return False, f"pixel({x},{y}) outside present rect was modified"
        return True, ""
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  fb-doublebuffer", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
