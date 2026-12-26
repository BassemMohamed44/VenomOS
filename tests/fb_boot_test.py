#!/usr/bin/env python3
"""Boot VenomOS in QEMU and verify the Stage 12.1 framebuffer setup.

Stage 2 probes the VBE BIOS for a 1024x768x32 linear-framebuffer mode
without switching to it, recording the physical address at 0x8F00. The
kernel reads that record, maps the frame into a kernel-only virtual window,
fills rows 64..767 (rows 0..63 stay reserved for legacy VGA text and font
VRAM while the display is still in text mode) with a known background color
(0x00102040) and self-tests pixel read-back.

The test:
  1. boots the image (QEMU's default std VGA provides VBE modes),
  2. reads the VGA text buffer in memory (the kernel still logs there),
  3. requires the "Framebuffer : PASS ... phys 0xXXXXXXXX" boot line and
     verifies the text screen has no background-color '@' corruption,
  4. dumps the framebuffer through QEMU's pmemsave and checks that the
     pixel at (0,64) (start of framebuffer row 64) holds the background color,
  5. checks that the 8x8 bitmap-font smoke text drawn at (8,64) left white
     pixels in framebuffer rows 64..71.
"""
import os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG_BYTES = bytes([0x40, 0x20, 0x10, 0x00])   # 0x00102040, little endian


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


def dump_mem(qemu, work, phys, size):
    dump = os.path.join(work, "mem.bin")
    if os.path.exists(dump):
        os.remove(dump)
    qemu.stdin.write(f"pmemsave {hex(phys)} {size} mem.bin\n".encode())
    qemu.stdin.flush()
    for _ in range(50):
        time.sleep(0.1)
        if os.path.exists(dump) and os.path.getsize(dump) == size:
            with open(dump, "rb") as f:
                return f.read()
    return b""


def wait_for(qemu, work, text, seconds=60):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen(qemu, work)
        if text in last:
            return True, last
        time.sleep(0.3)
    return False, last


def run_case(work):
    tree = os.path.join(work, "fb")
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
        ok, shot = wait_for(qemu, tree, "VenomOS>")
        if not ok:
            return False, shot
        m = re.search(r"Framebuffer\s*:\s*PASS.*phys 0x([0-9A-Fa-f]{8})", shot)
        if not m:
            return False, shot
        if "@@@@" in shot:
            return False, "text console was overwritten by framebuffer fill:\n" + shot
        phys = int(m.group(1), 16)
        # Rows 0..63 are reserved for legacy VGA text/font VRAM; row 64 is at +0x40000.
        data = dump_mem(qemu, tree, phys + 64 * 0x1000, 64)
        if len(data) != 64:
            return False, "pmemsave failed for fb at " + hex(phys)
        if data[0:4] != BG_BYTES:
            return False, "pixel(0,64) bytes " + data[0:4].hex() + " != " + BG_BYTES.hex()
        # Smoke text drawn by fb::init at (8,64): white pixels in rows 64..71.
        rows = 8 * 0x1000
        text = dump_mem(qemu, tree, phys + 64 * 0x1000, rows)
        if len(text) != rows:
            return False, "pmemsave failed for smoke text region"
        white = sum(1 for i in range(0, len(text), 4)
                    if text[i:i + 4] == bytes([0xFF, 0xFF, 0xFF, 0x00]))
        if white < 100:
            return False, f"smoke text rendered only {white} white pixels"
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  fb-boot", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-6:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
