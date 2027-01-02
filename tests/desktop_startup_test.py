#!/usr/bin/env python3
"""Boot VenomOS and verify the Stage 17.1 boot-mode / desktop startup flow.

Covers:
  1. Default boot (no boot.cfg) stays in CLI mode with the VGA shell prompt.
  2. Explicit `write boot.cfg cli` persists across a reboot and stays CLI.
  3. `write boot.cfg gui` persists across a reboot; the next boot switches to
     VBE 1024x768x32 graphics automatically, launches gui.elf without typing
     `gfx`/`run`, and the Stage 16 GUI app remains interactive.
  4. With a VGA adapter lacking the VBE DISPI interface (-vga cirrus), GUI
     mode prints a fallback message, stays in VGA text mode, and the CLI shell
     still works.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BG = 0x00102040
ACTIVE_BORDER = 0x00FFFFFF
ACTIVE_BODY = 0x001E3A5F
ACTIVE_TEXT = 0x00FFFFFF
BUTTON_BG = 0x003A6EA5
BUTTON_PRESSED = 0x001B3A5C
CURSOR_FG = 0x00FFFFFF


def start_qemu(tree, extra_args=()):
    return subprocess.Popen(
        ["qemu-system-x86_64",
         "-drive", "format=raw,file=build/venomos.img,if=ide",
         *extra_args,
         "-display", "none", "-serial", "none", "-monitor", "stdio", "-no-reboot"],
        cwd=tree, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)


def shutdown(qemu):
    try:
        monitor_cmd(qemu, "quit")
        qemu.wait(timeout=10)
    except Exception:
        qemu.kill()
        qemu.wait()


def monitor_cmd(qemu, line):
    qemu.stdin.write((line + "\n").encode())
    qemu.stdin.flush()


def screen(qemu, tree):
    dump = os.path.join(tree, "vga.bin")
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


def wait_for_text(qemu, tree, needle, seconds=90):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen(qemu, tree)
        if needle in last:
            return True, last
        time.sleep(0.2)
    return False, last


def dump_mem(qemu, tree, phys, size, name):
    dump = os.path.join(tree, name)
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


def read_pixel(qemu, tree, phys, pitch, x, y):
    data = dump_mem(qemu, tree, phys + y * pitch + x * 4, 4, "px.bin")
    if len(data) != 4:
        return None
    return struct.unpack("<I", data)[0]


def read_rows(qemu, tree, phys, pitch, y, rows):
    return dump_mem(qemu, tree, phys + y * pitch, rows * pitch, "rows.bin")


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


def wait_pixel(qemu, tree, phys, pitch, x, y, expected, seconds=15):
    deadline = time.time() + seconds
    got = None
    while time.time() < deadline:
        got = read_pixel(qemu, tree, phys, pitch, x, y)
        if got == expected:
            return True, got
        time.sleep(0.2)
    return False, got


def click(qemu, tree, phys, pitch, x, y):
    monitor_cmd(qemu, "mouse_button 1")
    ok, got = wait_pixel(qemu, tree, phys, pitch, x, y, BUTTON_PRESSED, 15)
    if not ok:
        return False, f"pressed pixel({x},{y}) = {got!r}, expected {BUTTON_PRESSED:#x}"
    monitor_cmd(qemu, "mouse_button 0")
    ok, got = wait_pixel(qemu, tree, phys, pitch, x, y, BUTTON_BG, 15)
    if not ok:
        return False, f"released pixel({x},{y}) = {got!r}, expected {BUTTON_BG:#x}"
    return True, ""


def screendump(qemu, tree):
    path = os.path.join(tree, "screen.ppm")
    if os.path.exists(path):
        os.remove(path)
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


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.12)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def boot_cli(tree):
    qemu = start_qemu(tree)
    ok, shot = wait_for_text(qemu, tree, "VenomOS>")
    if not ok:
        shutdown(qemu)
        return False, "no shell prompt:\n" + shot
    if "Boot mode" in shot or "GUI startup failed" in shot:
        shutdown(qemu)
        return False, "unexpected GUI boot text in CLI mode:\n" + shot
    type_line(qemu, "version")
    ok, shot = wait_for_text(qemu, tree, "VenomOS version", 20)
    if not ok:
        shutdown(qemu)
        return False, "CLI shell did not run version:\n" + shot
    return qemu, ""


def run_case(work):
    tree = os.path.join(work, "desktop_startup")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stdout + "\n" + built.stderr

    # 1. Default boot: no boot.cfg -> CLI mode.
    qemu, detail = boot_cli(tree)
    if detail:
        return False, detail
    try:
        if screendump(qemu, tree) != [b"P6", b"720 400", b"255"]:
            return False, "default boot display is not VGA text mode"
        type_line(qemu, "write boot.cfg cli")
        ok, shot = wait_for_text(qemu, tree, "Wrote 3 bytes to boot.cfg", 20)
        if not ok:
            return False, "could not persist boot.cfg cli:\n" + shot
    finally:
        shutdown(qemu)

    # 2. Reboot: explicit CLI config persists.
    qemu, detail = boot_cli(tree)
    if detail:
        return False, "after cli config: " + detail
    try:
        type_line(qemu, "write boot.cfg gui")
        ok, shot = wait_for_text(qemu, tree, "Wrote 3 bytes to boot.cfg", 20)
        if not ok:
            return False, "could not persist boot.cfg gui:\n" + shot
    finally:
        shutdown(qemu)

    # 3. Reboot: GUI mode starts graphics and gui.elf automatically.
    qemu = start_qemu(tree)
    try:
        deadline = time.time() + 60
        rec = b""
        while time.time() < deadline:
            rec = dump_mem(qemu, tree, 0x8F00, 20, "rec.bin")
            if len(rec) == 20 and struct.unpack("<I", rec[:4])[0] == 0x31424656:
                break
            time.sleep(0.2)
        if len(rec) != 20 or struct.unpack("<I", rec[:4])[0] != 0x31424656:
            return False, "pmemsave failed for boot framebuffer record"
        magic, phys, width, height, pitch, bpp, fb_ok, mode = struct.unpack(
            "<IIHHHBBH", rec[:18])
        if magic != 0x31424656 or fb_ok != 1 or width != 1024 or height != 768 or bpp != 32:
            return False, "bad boot framebuffer record: " + rec.hex()

        ok, got = wait_pixel(qemu, tree, phys, pitch, 450, 300, ACTIVE_BODY, 60)
        if not ok:
            last = screen(qemu, tree)
            return False, (f"GUI window did not appear automatically: pixel(450,300) = "
                           f"{got!r}, expected {ACTIVE_BODY:#x}\n{last}")
        if screendump(qemu, tree) != [b"P6", b"1024 768", b"255"]:
            return False, "automatic GUI boot did not switch display to 1024x768"
        ok, got = wait_pixel(qemu, tree, phys, pitch, 800, 600, BG, 15)
        if not ok:
            return False, f"desktop background is wrong: {got!r}"
        ok, got = wait_pixel(qemu, tree, phys, pitch, 100, 100, ACTIVE_BORDER, 15)
        if not ok:
            return False, f"active window border is wrong: {got!r}"
        ok, got = wait_pixel(qemu, tree, phys, pitch, 120, 189, BUTTON_BG, 15)
        if not ok:
            return False, f"increment button did not start in normal state: {got!r}"
        ok, got = wait_pixel(qemu, tree, phys, pitch, 300, 189, BUTTON_BG, 15)
        if not ok:
            return False, f"quit button did not start in normal state: {got!r}"

        rows = read_rows(qemu, tree, phys, pitch, 157, 8)
        zero_px = count_color(rows, pitch, 121, 157, 72, 8, ACTIVE_TEXT)
        if zero_px < 20:
            return False, f"counter label only {zero_px} white pixels"
        counter_before = crop(rows, pitch, 121, 157, 72, 8)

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
            return False, "counter label did not change after click"

        # Move to the Quit button center (351,207) and verify the app exits.
        monitor_cmd(qemu, "mouse_move 100 0")
        time.sleep(0.3)
        monitor_cmd(qemu, "mouse_move 91 7")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 356, 212, CURSOR_FG, 15)
        if not ok:
            return False, f"cursor not at Quit center (351,207): pixel(356,212) = {got!r}"
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 300, 189, BUTTON_PRESSED, 15)
        if not ok:
            return False, f"quit button pressed pixel(300,189) = {got!r}"
        monitor_cmd(qemu, "mouse_button 0")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 450, 300, BG, 15)
        if not ok:
            return False, f"window did not close after Quit: pixel(450,300) = {got!r}"
    finally:
        shutdown(qemu)

    # 4. Same image (boot.cfg still "gui") on a VGA adapter without DISPI:
    #    graphical initialization fails and the system falls back to CLI.
    qemu = start_qemu(tree, ("-vga", "cirrus"))
    try:
        ok, shot = wait_for_text(qemu, tree, "VenomOS>", 90)
        if not ok:
            return False, "cirrus: no shell prompt after GUI fallback:\n" + shot
        fallback_seen = any(needle in shot for needle in (
            "GUI startup failed", "VBE graphics mode unavailable",
            "falling back to CLI", "framebuffer unavailable"))
        if not fallback_seen:
            return False, f"cirrus: missing fallback text:\n" + shot
        if screendump(qemu, tree) != [b"P6", b"720 400", b"255"]:
            return False, "cirrus: fallback display is not VGA text mode"
        type_line(qemu, "version")
        ok, shot = wait_for_text(qemu, tree, "VenomOS version", 20)
        if not ok:
            return False, "cirrus: CLI shell broken after fallback:\n" + shot
        return True, ""
    finally:
        shutdown(qemu)


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  desktop-startup", flush=True)
        if not ok:
            print(detail)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
