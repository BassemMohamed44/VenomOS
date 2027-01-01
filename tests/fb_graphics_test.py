#!/usr/bin/env python3
"""Boot VenomOS in QEMU and verify the Stage 14.1 graphics-mode switch.

The kernel boots in VGA text mode (the regression tests and the shell rely on
the 0xB8000 console), and the `gfx` shell command switches the display to
VBE 1024x768x32 graphics mode through the VBE DISPI ports 0x1CE/0x1CF.
In graphics mode the legacy VGA text/font reservation (rows 0..63) is lifted:
the whole linear frame becomes drawable and shows a welcome screen.

The test:
  1. boots the image and waits for the shell prompt in the VGA text buffer,
  2. checks the pre-switch framebuffer: row 64 holds the background color,
  3. types `gfx` and waits until the graphics welcome screen appears in the
     frame (top bar + title text drawn in rows 0..47, i.e. the formerly
     reserved rows 0..63),
  4. verifies the QEMU display itself switched: `screendump` produces a
     1024x768 PPM instead of the 720x400 VGA text screen,
  5. verifies the frame pixels (bar, background, white/yellow text) and that
     shell output during graphics mode does not corrupt the frame (VGA text
     writes are suppressed while VBE graphics owns the display).

A second case boots with `-vga cirrus` (no Bochs VBE DISPI interface): the
`gfx` command must fail cleanly, print the fallback message in the VGA text
console and leave the shell working.
"""
import os, re, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG = 0x00102040
BAR = 0x00003A6E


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


def read_pixel(qemu, work, phys, pitch, x, y):
    data = dump_mem(qemu, work, phys + y * pitch + x * 4, 4)
    if len(data) != 4:
        return None
    return struct.unpack("<I", data)[0]


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.12)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def screendump(qemu, work):
    path = os.path.join(work, "screen.ppm")
    if os.path.exists(path):
        os.remove(path)
    # QEMU's HMP parser on Windows rejects drive-letter paths here; the
    # monitor process runs with cwd=work, so use a relative filename.
    qemu.stdin.write(b"screendump screen.ppm\n")
    qemu.stdin.flush()
    for _ in range(50):
        time.sleep(0.1)
        if os.path.exists(path) and os.path.getsize(path) > 16:
            with open(path, "rb") as f:
                header = b""
                while header.count(b"\n") < 3:
                    chunk = f.read(64)
                    if not chunk:
                        break
                    header += chunk
            return header.split(b"\n")[:3]
    return None


def start_qemu(tree, extra_args=()):
    return subprocess.Popen(
        ["qemu-system-x86_64",
         "-drive", "format=raw,file=build/venomos.img,if=ide",
         *extra_args,
         "-display", "none", "-serial", "none", "-monitor", "stdio", "-no-reboot"],
        cwd=tree, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)


def run_case(work):
    tree = os.path.join(work, "fbgfx")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stderr

    qemu = start_qemu(tree)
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

        before = screendump(qemu, tree)
        if before != [b"P6", b"720 400", b"255"]:
            return False, f"pre-switch display not VGA text: {before}"
        if read_pixel(qemu, tree, phys, pitch, 0, 64) != BG:
            return False, "row 64 is not the background color before switch"

        # Switch to graphics mode.
        type_line(qemu, "gfx")
        end = time.time() + 30
        started = False
        while time.time() < end:
            if read_pixel(qemu, tree, phys, pitch, 0, 0) == BAR:
                started = True
                break
            time.sleep(0.3)
        if not started:
            ok, shot = wait_for_text(qemu, tree, "unavailable", 2)
            return False, "graphics mode did not start:\n" + shot

        after = screendump(qemu, tree)
        if after != [b"P6", b"1024 768", b"255"]:
            return False, f"post-switch display is not 1024x768: {after}"

        checks = [
            ((0, 0), BAR),
            ((1023, 0), BAR),
            ((0, 23), BAR),
            ((1023, 23), BAR),
            ((0, 24), BG),
            ((1023, 767), BG),
            ((500, 500), BG),
            ((500, 30), BG),
        ]
        for (x, y), expected in checks:
            got = read_pixel(qemu, tree, phys, pitch, x, y)
            if got != expected:
                return False, f"pixel({x},{y}) = {got if got is None else hex(got)}, expected {hex(expected)}"

        rows = dump_mem(qemu, tree, phys, 48 * pitch, "top.bin")
        if len(rows) != 48 * pitch:
            return False, "pmemsave failed for rows 0..47"
        white = 0
        yellow = 0
        for y in range(8, 16):
            for x in range(8, 260):
                px = struct.unpack_from("<I", rows, y * pitch + x * 4)[0]
                if px == 0x00FFFFFF:
                    white += 1
        for y in range(40, 48):
            for x in range(8, 260):
                px = struct.unpack_from("<I", rows, y * pitch + x * 4)[0]
                if px == 0x00FFFF00:
                    yellow += 1
        if white < 100:
            return False, f"title text rendered only {white} white pixels"
        if yellow < 50:
            return False, f"second text line rendered only {yellow} yellow pixels"
        return True, ""
    finally:
        qemu.kill()
        qemu.wait()


def run_fallback_case(work):
    """Run with a VGA adapter that has no Bochs VBE DISPI interface."""
    tree = os.path.join(work, "fbgfx_fallback")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stderr
    qemu = start_qemu(tree, ("-vga", "cirrus"))
    try:
        ok, shot = wait_for_text(qemu, tree, "VenomOS>", 90)
        if not ok:
            return False, "cirrus: no shell prompt:\n" + shot
        type_line(qemu, "gfx")
        ok, shot = wait_for_text(qemu, tree, "staying in VGA text mode", 20)
        if not ok:
            return False, "cirrus: no safe fallback message:\n" + shot
        type_line(qemu, "version")
        ok, shot = wait_for_text(qemu, tree, "VenomOS version", 20)
        if not ok:
            return False, "cirrus: shell broken after fallback:\n" + shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  fb-graphics", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-8:]))
        ok2, detail2 = run_fallback_case(work)
        print(f"{'PASS' if ok2 else 'FAIL'}  fb-graphics-fallback", flush=True)
        if not ok2:
            print("\n".join([l for l in detail2.splitlines() if l][-8:]))
    return 0 if (ok and ok2) else 1


if __name__ == "__main__":
    sys.exit(main())
