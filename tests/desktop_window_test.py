#!/usr/bin/env python3
"""Boot VenomOS with `desktop` boot.cfg and verify Stage 17.3 window management.

Covers:
  1. The shell's taskbar is fixed via win_set_flags (45): it has no close
     button drawn in its title bar and cannot be dragged by its title bar.
  2. Every regular window gets a close button ("X") at the right end of its
     title bar; pressing it shows the pressed fill and releasing it closes the
     window.
  3. Dragging a window by its title bar moves it live (window follows the
     pointer with clamping) and the new position persists after release.
  4. Closing the shell's launcher window with its close button leaves the
     shell alive; the shell notices the window is gone and "Launcher" opens a
     fresh launcher window at the default position again.
  5. Spawning gui.elf from the launcher and closing its window through the
     shell's window chrome leaves the shell's taskbar and launcher alive.
"""
import os, shutil, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BG = 0x00102040
ACTIVE_BODY = 0x001E3A5F
INACTIVE_BODY = 0x00151F2E
ACTIVE_TITLE = 0x002D6FB7
INACTIVE_TITLE = 0x00343B48
ACTIVE_BORDER = 0x00FFFFFF
INACTIVE_BORDER = 0x007A8494
ACTIVE_TEXT = 0x00FFFFFF
INACTIVE_TEXT = 0x00C8D0DC
BUTTON_BG = 0x003A6EA5
BUTTON_PRESSED = 0x001B3A5C
BUTTON_BORDER = 0x00D0D7DE

# Taskbar (0,712) 1024x56: left border (0,720), body (500,760). With width
# 1024 a close button would sit at (1008,715) 12x12; it must not be drawn.
TB_BORDER_L = (0, 720)
TB_BODY = (500, 760)
TB_LABEL = (9, 739, 100, 8)
TB_CLOSE_CANDIDATE = (1008, 715, 12, 12)

# Launcher window (200,200) 624x300: left border (200,300), body (500,300).
# Close button: bx = x + w - 16 = 808, by = y + 3 = 203, 12x12.
LN_BORDER_L = (200, 300)
LN_BODY = (500, 300)
LN_CLOSE = (808, 203)
LN_TITLE_DRAG = (400, 208)      # title bar, clear of label and close button
LN_CLOSE_FILL = (809, 204)      # fill pixel clear of the X glyph and cursor

# After dragging the launcher by (+100,+60): window at (300,260) 624x300.
LN2_BORDER_L = (300, 360)
LN2_BODY = (600, 400)           # body pixel clear of the launcher buttons
LN2_OLD_BODY = (250, 450)       # old-only area -> desktop background
LN2_CLOSE = (908, 263)
LN2_CLOSE_FILL = (909, 264)
LN2_CLOSE_CENTER = (913, 268)

# Reopened launcher at default (200,200): "gui.elf" button screen (211,227)
# 200x40, fill verified at (300,232) (below border, above caption rows).
GUI_BTN_AIM = (300, 255)
GUI_BTN_FILL = (300, 232)

# gui.elf window (100,100) 400x220: close button at
# bx = 100 + 400 - 16 = 484, by = 103, 12x12; fill pixel clear of X and cursor.
# (150,150) is inside its body and outside the launcher (200,200) window, so
# it is ACTIVE_BODY while gui.elf is active and BG after its window closes.
APP_CLOSE = (489, 108)
APP_CLOSE_FILL = (485, 104)
APP_ONLY = (150, 150)


def dump_mem(qemu, work, phys, size, name):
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


def count_region(work, rows, pitch, buf_y, x, y, w, h, color):
    if len(rows) < (y - buf_y + h) * pitch:
        return -1
    count = 0
    for row in range(h):
        base = (y - buf_y + row) * pitch + x * 4
        for col in range(w):
            if struct.unpack_from("<I", rows, base + col * 4)[0] == color:
                count += 1
    return count


def wait_pixel(qemu, work, phys, pitch, x, y, expected, seconds=15):
    deadline = time.time() + seconds
    got = None
    while time.time() < deadline:
        got = read_pixel(qemu, work, phys, pitch, x, y)
        if got == expected:
            return True, got
        time.sleep(0.2)
    return False, got


def monitor_cmd(qemu, line):
    qemu.stdin.write((line + "\n").encode())
    qemu.stdin.flush()


# Guest cursor position after mouse::init() (kernel/mouse.cpp: g_x=160,
# g_y=200). mouse_move is relative, so the helpers track it here.
CURSOR = [160, 200]
CURSOR_MAX_X = 1024 - 6
CURSOR_MAX_Y = 768 - 6


def _move_to(qemu, x, y):
    """Move the cursor to (x, y) in <=100 px steps (PS/2 delta limit)."""
    for _ in range(64):
        dx = x - CURSOR[0]
        dy = y - CURSOR[1]
        if dx == 0 and dy == 0:
            return True
        sx = max(-100, min(100, dx))
        sy = max(-100, min(100, dy))
        monitor_cmd(qemu, f"mouse_move {sx} {sy}")
        time.sleep(0.12)
        CURSOR[0] = min(max(CURSOR[0] + sx, 0), CURSOR_MAX_X)
        CURSOR[1] = min(max(CURSOR[1] + sy, 0), CURSOR_MAX_Y)
    return False


def click_button(qemu, work, phys, pitch, x, y, vx, vy):
    """Move to (x,y), press, verify pressed fill at (vx,vy), release, verify
    the normal fill at (vx,vy)."""
    last = None
    for _ in range(3):
        _move_to(qemu, x, y)
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, work, phys, pitch, vx, vy, BUTTON_PRESSED, 8)
        last = got
        if ok:
            time.sleep(0.2)
            monitor_cmd(qemu, "mouse_button 0")
            ok, got = wait_pixel(qemu, work, phys, pitch, vx, vy, BUTTON_BG, 15)
            if not ok:
                return False, (f"released pixel({vx},{vy}) = {got!r}, "
                               f"expected {BUTTON_BG:#x}")
            return True, ""
        monitor_cmd(qemu, "mouse_button 0")
        time.sleep(0.4)
    return False, (f"pressed pixel({vx},{vy}) = {last!r}, expected "
                   f"{BUTTON_PRESSED:#x} (aim {x},{y}, cursor {CURSOR})")


def get_fb_record(qemu, work):
    deadline = time.time() + 60
    rec = b""
    while time.time() < deadline:
        rec = dump_mem(qemu, work, 0x8F00, 20, "rec.bin")
        if len(rec) == 20 and struct.unpack("<I", rec[:4])[0] == 0x31424656:
            break
        time.sleep(0.2)
    if len(rec) != 20 or struct.unpack("<I", rec[:4])[0] != 0x31424656:
        raise AssertionError("pmemsave failed for boot framebuffer record")
    magic, phys, width, height, pitch, bpp, fb_ok, mode = struct.unpack(
        "<IIHHHBBH", rec[:18])
    if magic != 0x31424656 or fb_ok != 1 or width != 1024 or height != 768 or bpp != 32:
        raise AssertionError("bad boot framebuffer record: " + rec.hex())
    return phys, pitch


def screen_text(qemu, work):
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


def wait_for_text(qemu, work, needle, seconds=90):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen_text(qemu, work)
        if needle in last:
            return True, last
        time.sleep(0.2)
    return False, last


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.12)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def start_qemu(tree):
    return subprocess.Popen(
        ["qemu-system-x86_64",
         "-drive", "format=raw,file=build/venomos.img,if=ide",
         "-display", "none", "-serial", "none", "-monitor", "stdio", "-no-reboot"],
        cwd=tree, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)


def shutdown(qemu):
    try:
        monitor_cmd(qemu, "quit")
        qemu.wait(timeout=10)
    except Exception:
        qemu.kill()
        qemu.wait()


def check_box(tree, qemu, phys, pitch, bx, by, fill_color):
    """Check a 12x12 close box: border color around, fill pixel, white X."""
    border = read_pixel(qemu, tree, phys, pitch, bx, by)
    if border != BUTTON_BORDER:
        fill = read_pixel(qemu, tree, phys, pitch, bx + 1, by + 1)
        title = read_pixel(qemu, tree, phys, pitch, bx - 2, by)
        return False, (f"close box border pixel({bx},{by}) = {border!r}, "
                       f"expected {BUTTON_BORDER:#x} "
                       f"(fill={fill!r}, left_of_box={title!r})")
    fill = read_pixel(qemu, tree, phys, pitch, bx + 1, by + 1)
    if fill != fill_color:
        return False, (f"close box fill pixel({bx + 1},{by + 1}) = "
                       f"{fill!r}, expected {fill_color:#x}")
    rows = read_rows(qemu, tree, phys, pitch, by - 1, 14)
    n = count_region(tree, rows, pitch, by - 1, bx, by, 12, 12, ACTIVE_TEXT)
    if n < 8:
        return False, f"close box X glyph only {n} white pixels"
    return True, ""


def run_case(work):
    tree = os.path.join(work, "desktop_window")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stdout + "\n" + built.stderr

    qemu = start_qemu(tree)
    try:
        ok, shot = wait_for_text(qemu, tree, "VenomOS>")
        if not ok:
            return False, "no shell prompt at first boot:\n" + shot
        type_line(qemu, "write boot.cfg desktop")
        ok, shot = wait_for_text(qemu, tree, "Wrote 7 bytes to boot.cfg", 20)
        if not ok:
            return False, "could not persist boot.cfg desktop:\n" + shot
    finally:
        shutdown(qemu)

    qemu = start_qemu(tree)
    try:
        phys, pitch = get_fb_record(qemu, tree)
        ok, got = wait_pixel(qemu, tree, phys, pitch, *TB_BODY, ACTIVE_BODY, 60)
        if not ok:
            return False, f"taskbar did not compose: pixel{TB_BODY} = {got!r}"

        # Wait for the shell to finish initializing the taskbar: its "VenomOS"
        # label widget is created after win_set_flags (45), so its appearance
        # guarantees the fixed flag has been applied and recomposed.
        deadline = time.time() + 15
        label_pixels = 0
        while time.time() < deadline:
            rows = read_rows(qemu, tree, phys, pitch, TB_LABEL[1] - 1, 10)
            label_pixels = count_region(work, rows, pitch, TB_LABEL[1] - 1,
                                        *TB_LABEL[:2], TB_LABEL[2],
                                        TB_LABEL[3], ACTIVE_TEXT)
            if label_pixels >= 20:
                break
            time.sleep(0.2)
        if label_pixels < 20:
            return False, (f"taskbar 'VenomOS' label did not render "
                           f"({label_pixels} text pixels)")

        # 1a. The taskbar is fixed: no close button is drawn on its title bar
        # (a regular window would have one at (1008,715) 12x12).
        rows = read_rows(qemu, tree, phys, pitch, TB_CLOSE_CANDIDATE[1],
                         14)
        n_title = count_region(work, rows, pitch, TB_CLOSE_CANDIDATE[1],
                               *TB_CLOSE_CANDIDATE[:4], ACTIVE_TITLE)
        n_button = count_region(work, rows, pitch, TB_CLOSE_CANDIDATE[1],
                                *TB_CLOSE_CANDIDATE[:4], BUTTON_BG)
        if n_title != 12 * 12 or n_button != 0:
            return False, (f"taskbar shows a close button (title={n_title}, "
                           f"button={n_button}), expected 144 title pixels")

        # 1b. The taskbar cannot be dragged by its title bar.
        _move_to(qemu, 600, 720)
        monitor_cmd(qemu, "mouse_button 1")
        time.sleep(0.2)
        _move_to(qemu, 600, 620)
        monitor_cmd(qemu, "mouse_button 0")
        time.sleep(0.3)
        if read_pixel(qemu, tree, phys, pitch, 600, 720) != ACTIVE_TITLE:
            return False, (f"fixed taskbar moved: pixel(600,720) = "
                           f"{read_pixel(qemu, tree, phys, pitch, 600, 720)!r}")
        # If the taskbar had been dragged up by 100px it would cover
        # (500,640); keep clear of the cursor glyph at (600,620).
        if read_pixel(qemu, tree, phys, pitch, 500, 640) != BG:
            return False, (f"fixed taskbar dragged: pixel(500,640) = "
                           f"{read_pixel(qemu, tree, phys, pitch, 500, 640)!r}")

        # 2. Open the launcher; check its close button and title bar.
        ok, detail = click_button(qemu, tree, phys, pitch, 170, 750,
                                  170, 740)
        if not ok:
            return False, detail
        ok, got = wait_pixel(qemu, tree, phys, pitch, *LN_BODY, ACTIVE_BODY, 15)
        if not ok:
            return False, f"launcher window did not open: pixel{LN_BODY} = {got!r}"
        ok, detail = check_box(tree, qemu, phys, pitch, *LN_CLOSE, BUTTON_BG)
        if not ok:
            return False, detail

        # 3. Drag the launcher by its title bar (+100,+60): the window moves
        # live while the button is held and stays at (300,260) after release.
        _move_to(qemu, *LN_TITLE_DRAG)
        monitor_cmd(qemu, "mouse_button 1")
        time.sleep(0.25)
        _move_to(qemu, 500, 268)
        ok, got = wait_pixel(qemu, tree, phys, pitch, *LN2_BORDER_L,
                             ACTIVE_BORDER, 10)
        if not ok:
            return False, (f"window did not move live during drag: "
                           f"pixel{LN2_BORDER_L} = {got!r}, expected "
                           f"{ACTIVE_BORDER:#x}")
        monitor_cmd(qemu, "mouse_button 0")
        time.sleep(0.3)
        if read_pixel(qemu, tree, phys, pitch, *LN2_BODY) != ACTIVE_BODY:
            return False, (f"moved launcher body pixel{LN2_BODY} = "
                           f"{read_pixel(qemu, tree, phys, pitch, *LN2_BODY)!r}")
        if read_pixel(qemu, tree, phys, pitch, *LN2_OLD_BODY) != BG:
            return False, (f"old launcher area pixel{LN2_OLD_BODY} = "
                           f"{read_pixel(qemu, tree, phys, pitch, *LN2_OLD_BODY)!r}, "
                           f"expected {BG:#x}")
        # (500,300) lies inside the moved window's gui.elf button, so check
        # the old-only strip at x=250 instead.
        old_strip = (250, 300)
        if read_pixel(qemu, tree, phys, pitch, *old_strip) != BG:
            return False, (f"old launcher strip pixel{old_strip} did not clear: "
                           f"{read_pixel(qemu, tree, phys, pitch, *old_strip)!r}")
        ok, detail = check_box(tree, qemu, phys, pitch, *LN2_CLOSE, BUTTON_BG)
        if not ok:
            return False, "moved launcher: " + detail

        # 4. Close the moved launcher via its close button: pressed feedback,
        # then the window disappears and the taskbar becomes active again.
        _move_to(qemu, *LN2_CLOSE_CENTER)
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, tree, phys, pitch, *LN2_CLOSE_FILL,
                             BUTTON_PRESSED, 10)
        if not ok:
            monitor_cmd(qemu, "mouse_button 0")
            return False, (f"close button pressed fill pixel{LN2_CLOSE_FILL} = "
                           f"{got!r}, expected {BUTTON_PRESSED:#x}")
        monitor_cmd(qemu, "mouse_button 0")
        ok, got = wait_pixel(qemu, tree, phys, pitch, *LN2_BODY, BG, 10)
        if not ok:
            return False, (f"launcher did not close: pixel{LN2_BODY} = {got!r}, "
                           f"expected {BG:#x}")
        ok, got = wait_pixel(qemu, tree, phys, pitch, *TB_BORDER_L,
                             ACTIVE_BORDER, 10)
        if not ok:
            return False, (f"taskbar did not become active after closing the "
                           f"launcher: pixel{TB_BORDER_L} = {got!r}")

        # The shell stays alive and can open the launcher again at (200,200).
        ok, detail = click_button(qemu, tree, phys, pitch, 170, 750,
                                  170, 740)
        if not ok:
            return False, "reopen launcher: " + detail
        ok, got = wait_pixel(qemu, tree, phys, pitch, *LN_BODY, ACTIVE_BODY, 15)
        if not ok:
            return False, (f"launcher did not reopen after being closed: "
                           f"pixel{LN_BODY} = {got!r}, expected "
                           f"{ACTIVE_BODY:#x}")
        if read_pixel(qemu, tree, phys, pitch, *LN_BORDER_L) != ACTIVE_BORDER:
            return False, (f"reopened launcher border pixel{LN_BORDER_L} = "
                           f"{read_pixel(qemu, tree, phys, pitch, *LN_BORDER_L)!r}")
        ok, detail = check_box(tree, qemu, phys, pitch, *LN_CLOSE, BUTTON_BG)
        if not ok:
            return False, "reopened launcher: " + detail

        # 5. Spawn gui.elf, then close its window through the close button:
        # the shell's taskbar and launcher must remain on screen. The spawned
        # window covers the launcher button, so only check the pressed fill
        # before release (not the normal fill afterwards).
        _move_to(qemu, *GUI_BTN_AIM)
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, tree, phys, pitch, *GUI_BTN_FILL,
                             BUTTON_PRESSED, 10)
        if not ok:
            monitor_cmd(qemu, "mouse_button 0")
            return False, (f"gui.elf button pressed fill = {got!r}, "
                           f"expected {BUTTON_PRESSED:#x}")
        monitor_cmd(qemu, "mouse_button 0")
        ok, got = wait_pixel(qemu, tree, phys, pitch, *APP_ONLY, ACTIVE_BODY, 60)
        if not ok:
            return False, (f"gui.elf window did not appear: pixel{APP_ONLY} = "
                           f"{got!r}, expected {ACTIVE_BODY:#x}")
        ok, detail = check_box(tree, qemu, phys, pitch, 484, 103, BUTTON_BG)
        if not ok:
            return False, "gui.elf window: " + detail
        _move_to(qemu, *APP_CLOSE)
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, tree, phys, pitch, *APP_CLOSE_FILL,
                             BUTTON_PRESSED, 10)
        if not ok:
            monitor_cmd(qemu, "mouse_button 0")
            return False, (f"gui.elf close button pressed fill = {got!r}, "
                           f"expected {BUTTON_PRESSED:#x}")
        monitor_cmd(qemu, "mouse_button 0")
        ok, got = wait_pixel(qemu, tree, phys, pitch, *APP_ONLY, BG, 10)
        if not ok:
            return False, (f"gui.elf window did not close: pixel{APP_ONLY} = "
                           f"{got!r}, expected {BG:#x}")
        # Shell survives: launcher becomes active again, taskbar still there.
        ok, got = wait_pixel(qemu, tree, phys, pitch, *LN_BORDER_L,
                             ACTIVE_BORDER, 10)
        if not ok:
            return False, (f"launcher not active after gui.elf window closed: "
                           f"pixel{LN_BORDER_L} = {got!r}")
        if read_pixel(qemu, tree, phys, pitch, *TB_BORDER_L) != INACTIVE_BORDER:
            return False, (f"taskbar border after gui.elf close = "
                           f"{read_pixel(qemu, tree, phys, pitch, *TB_BORDER_L)!r}")
        rows = read_rows(qemu, tree, phys, pitch, TB_LABEL[1] - 1, 10)
        n = count_region(work, rows, pitch, TB_LABEL[1] - 1, *TB_LABEL[:2],
                         TB_LABEL[2], TB_LABEL[3], INACTIVE_TEXT)
        if n < 20:
            return False, f"taskbar 'VenomOS' label only {n} text pixels"
        return True, ""
    finally:
        shutdown(qemu)


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  desktop-window", flush=True)
        if not ok:
            print("\n".join(detail.splitlines()[-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
