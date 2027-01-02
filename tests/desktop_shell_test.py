#!/usr/bin/env python3
"""Boot VenomOS with `desktop` boot.cfg and verify the Stage 17.2 Desktop Shell.

Covers:
  1. Boot with `write boot.cfg desktop` + reboot: the kernel auto-enters
     graphics mode and launches the standalone desktop shell (desktop.elf).
     The thin taskbar window appears with its body/title/border colors and
     the desktop background is visible everywhere else.
  2. Clicking the "Launcher" button opens the launcher window (pixel checks),
     and clicking it again does not open a second one.
  3. Clicking the "missing.elf" button (a file that does not exist) fails the
     spawn: the button caption changes to "Failed" and the shell keeps
     running (taskbar + launcher stay on screen afterwards).
  4. Clicking "gui.elf" spawns the Stage 16 GUI app: its window composes on
     screen, while the shell's taskbar/launcher pixels persist afterwards,
     proving the shell stayed alive with other apps running.
  5. On a VGA adapter without VBE DISPI (-vga cirrus), `desktop` mode falls
     back to the CLI shell which still works.

Note on event ownership: all GUI tasks share one mouse event FIFO; a task
only sees an event if it polls first. All shell clicks therefore happen in
step 2/3, before any GUI app exists; after spawning gui.elf in step 4 only
pixels (not further clicks) are verified.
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
CURSOR_FG = 0x00FFFFFF

# Taskbar window (0,712) 1024x56: left border (0,720), title (40,714),
# body (500,760), right border (1023,720).
TB_BORDER_L = (0, 720)
TB_BORDER_R = (1023, 720)
TB_TITLE = (40, 714)
TB_BODY = (500, 760)
# "VenomOS" label client (8,10) -> screen (9,739), rows 739..746.
TB_LABEL = (9, 739, 100, 8)
# Launcher button client (120,8) 100x24 -> screen (121,737)..(220,760);
# its border top is at (121,737).
TB_LAUNCH_BG = (170, 750)
TB_LAUNCH_BORDER = (121, 737)
# Launcher window (200,200) 624x300: left border (200,300), body (500,300),
# right border (823,300). "gui.elf" button screen (211,737+...)->(211,235).
LN_BORDER_L = (200, 300)
LN_BODY = (500, 300)
LN_BORDER_R = (823, 300)
LN_GUI_BTN = (300, 255)      # inside "gui.elf" button (211..410, 227..267)
LN_HELL_BTN = (300, 305)     # inside "hello.elf" button (211..410, 277..317)
LN_MISS_BTN = (300, 355)     # inside "missing.elf" button (211..410, 327..367)
# "missing.elf"/"Failed" caption: button screen (211,327) 200x40, fill starts
# x+4, text row = button_y + (40-8)/2 = 343. Region (215,343,90,8) captures
# the caption (old "missing.elf" and new "Failed" share its left x).
LN_MISS_TEXT = (215, 343, 90, 8)
# gui.elf app window (100,100) 400x220: body center (450,300), border (100,200).
APP_BODY = (450, 300)
APP_BORDER_L = (100, 150)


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


def crop_region(work, rows, pitch, buf_y, x, y, w, h):
    if len(rows) < (y - buf_y + h) * pitch:
        return b""
    out = bytearray()
    for row in range(h):
        base = (y - buf_y + row) * pitch + x * 4
        out.extend(rows[base:base + w * 4])
    return bytes(out)


def wait_pixel(qemu, work, phys, pitch, x, y, expected, seconds=15, label=""):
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
    """Move the cursor to (x, y) in small relative steps.

    A single HMP mouse_move with a big delta overflows the PS/2 packet
    (the guest drops the movement when the overflow bits are set), so the
    total delta is split into <=100 px steps with a short settle between
    them. CURSOR is updated with the guest's edge clamping.
    """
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


def click_button(qemu, work, phys, pitch, x, y, vx=None, vy=None):
    """Move to (x,y), press, verify pressed state, release, verify normal.

    (x,y) is where the *mouse* goes; (vx,vy) is where the fill colour is
    verified and deliberately points at a text-free, cursor-free fill pixel
    (the caption and the 6x6 OS cursor both corrupt the pixel directly
    under the cursor).
    """
    if vx is None:
        vx, vy = x, y
    last = None
    for attempt in range(3):
        _move_to(qemu, x, y)
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, work, phys, pitch, vx, vy, BUTTON_PRESSED, 8)
        last = got
        if ok:
            time.sleep(0.2)
            monitor_cmd(qemu, "mouse_button 0")
            ok, got = wait_pixel(qemu, work, phys, pitch, vx, vy, BUTTON_BG, 15)
            if not ok:
                return False, f"released pixel({vx},{vy}) = {got!r}, expected {BUTTON_BG:#x}"
            return True, ""
        # Release so a stray hold can't wedge the button before retrying.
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


def screendump(qemu, work):
    path = os.path.join(work, "screen.ppm")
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


def check_taskbar(qemu, work, phys, pitch, active=True):
    """Shared taskbar pixel assertions; `active` = taskbar is active window."""
    body = ACTIVE_BODY if active else INACTIVE_BODY
    title = ACTIVE_TITLE if active else INACTIVE_TITLE
    border = ACTIVE_BORDER if active else INACTIVE_BORDER
    text = ACTIVE_TEXT if active else INACTIVE_TEXT
    for (x, y), (name, color) in [
        (TB_BORDER_L, ("taskbar left border", border)),
        (TB_BORDER_R, ("taskbar right border", border)),
        (TB_TITLE, ("taskbar title bar", title)),
        (TB_BODY, ("taskbar body", body)),
    ]:
        if read_pixel(qemu, work, phys, pitch, x, y) != color:
            return False, f"{name} pixel({x},{y}) != {color:#x}"
    rows = read_rows(qemu, work, phys, pitch, TB_LABEL[1] - 1, 10)
    n = count_region(work, rows, pitch, TB_LABEL[1] - 1, *TB_LABEL[:2],
                     TB_LABEL[2], TB_LABEL[3], text)
    if n < 20:
        return False, f"taskbar 'VenomOS' label only {n} text pixels"
    return True, ""


def run_case(work):
    tree = os.path.join(work, "desktop_shell")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stdout + "\n" + built.stderr

    # Write `desktop` into boot.cfg via the CLI shell, then reboot.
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

    # 1-4: reboot into desktop mode.
    qemu = start_qemu(tree)
    try:
        phys, pitch = get_fb_record(qemu, tree)

        # Taskbar appears automatically (shell is the only active window at
        # first, so it composes in active colors).
        ok, got = wait_pixel(qemu, tree, phys, pitch, *TB_BODY, ACTIVE_BODY, 60)
        if not ok:
            return False, f"taskbar did not compose: pixel{TB_BODY} = {got!r}"
        if screendump(qemu, tree) != [b"P6", b"1024 768", b"255"]:
            return False, "desktop boot did not switch display to 1024x768"
        ok, detail = check_taskbar(qemu, tree, phys, pitch)
        if not ok:
            return False, detail
        # Desktop background shows everywhere the taskbar is absent.
        for (x, y) in ((800, 400), (512, 100), (50, 300), (1010, 701)):
            got = read_pixel(qemu, tree, phys, pitch, x, y)
            if got != BG:
                return False, f"desktop background pixel({x},{y}) = {got!r}, expected {BG:#x}"

        # 2. Click "Launcher": launcher window opens below the taskbar.
        # The fill is verified at (170,740): between the button top edge
        # (738) and the caption rows (745-752), so glyph/cursor never touch
        # it.
        ok, detail = click_button(qemu, tree, phys, pitch, *TB_LAUNCH_BG,
                                  vx=170, vy=740)
        if not ok:
            return False, detail
        ok, got = wait_pixel(qemu, tree, phys, pitch, *LN_BODY, ACTIVE_BODY, 15)
        if not ok:
            return False, f"launcher window did not open: pixel{LN_BODY} = {got!r}"
        for (x, y), name in [(LN_BORDER_L, "launcher left border"),
                             (LN_BORDER_R, "launcher right border")]:
            got = read_pixel(qemu, tree, phys, pitch, x, y)
            if got != ACTIVE_BORDER:
                return False, f"{name} pixel({x},{y}) = {got!r}"
        # App buttons are up (launcher window is active).
        for (x, y), name in [(LN_GUI_BTN, "gui.elf button"),
                             (LN_HELL_BTN, "hello.elf button"),
                             (LN_MISS_BTN, "missing.elf button")]:
            got = read_pixel(qemu, tree, phys, pitch, x, y)
            if got != BUTTON_BG:
                return False, f"{name} pixel({x},{y}) = {got!r}, expected {BUTTON_BG:#x}"

        # 2b. Clicking "Launcher" again must not create a second launcher
        # window: the shell's guard ignores the repeat click. The press still
        # lands on the taskbar's Launcher button (shows pressed) and activates
        # the taskbar (handle_down activates the clicked window). A second
        # window would instead become active (window::create always sets
        # g_active), leaving the taskbar inactive.
        monitor_cmd(qemu, "mouse_button 1")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 170, 740, BUTTON_PRESSED, 10)
        if not ok:
            monitor_cmd(qemu, "mouse_button 0")
            return False, (f"second Launcher press not seen: pixel(170,740) = "
                           f"{got!r}, expected {BUTTON_PRESSED:#x}")
        monitor_cmd(qemu, "mouse_button 0")
        ok, got = wait_pixel(qemu, tree, phys, pitch, 170, 740, BUTTON_BG, 10)
        if not ok:
            return False, (f"second Launcher release not seen: pixel(170,740) = "
                           f"{got!r}, expected {BUTTON_BG:#x}")
        deadline = time.time() + 10
        while time.time() < deadline:
            if (read_pixel(qemu, tree, phys, pitch, *TB_BORDER_L) == ACTIVE_BORDER
                    and read_pixel(qemu, tree, phys, pitch, *LN_BODY) == INACTIVE_BODY):
                break
            time.sleep(0.2)
        if read_pixel(qemu, tree, phys, pitch, *TB_BORDER_L) != ACTIVE_BORDER:
            return False, ("second Launcher click did not return focus to the "
                           "taskbar (a second launcher window may have opened)")
        if read_pixel(qemu, tree, phys, pitch, *LN_BODY) != INACTIVE_BODY:
            return False, (f"launcher window not inactive after second click: "
                           f"pixel{LN_BODY} = "
                           f"{read_pixel(qemu, tree, phys, pitch, *LN_BODY)!r}")

        # 3. Click "missing.elf": spawn fails, caption becomes "Failed".
        miss_before = crop_region(tree, read_rows(qemu, tree, phys, pitch,
                                                  LN_MISS_TEXT[1] - 1, 10),
                                  pitch, LN_MISS_TEXT[1] - 1,
                                  *LN_MISS_TEXT[:4])
        # Fill verified at (300,332): below the button top border (327),
        # above the caption rows (343-350) and clear of the 6x6 cursor.
        ok, detail = click_button(qemu, tree, phys, pitch, *LN_MISS_BTN,
                                  vx=300, vy=332)
        if not ok:
            return False, detail
        deadline = time.time() + 15
        miss_after = b""
        while time.time() < deadline:
            miss_after = crop_region(tree, read_rows(qemu, tree, phys, pitch,
                                                     LN_MISS_TEXT[1] - 1, 10),
                                     pitch, LN_MISS_TEXT[1] - 1,
                                     *LN_MISS_TEXT[:4])
            if miss_after != miss_before:
                break
            time.sleep(0.2)
        if miss_after == miss_before:
            return False, "missing.elf button caption did not change to 'Failed'"

        # Shell is still alive: taskbar + launcher windows still on screen.
        time.sleep(1.0)
        ok, detail = check_taskbar(qemu, tree, phys, pitch, active=False)
        if not ok:
            return False, "shell dead after failed spawn: " + detail
        got = read_pixel(qemu, tree, phys, pitch, *LN_BODY)
        if got != ACTIVE_BODY:
            return False, (f"launcher window gone after failed spawn: "
                           f"pixel{LN_BODY} = {got!r}, expected {ACTIVE_BODY:#x}")

        # 4. Click "gui.elf": the Stage 16 app spawns; the shell persists.
        # Fill verified at (300,232): below the button top border (227),
        # above the caption rows (243-250) and clear of the 6x6 cursor.
        ok, detail = click_button(qemu, tree, phys, pitch, *LN_GUI_BTN,
                                  vx=300, vy=232)
        if not ok:
            return False, detail
        ok, got = wait_pixel(qemu, tree, phys, pitch, *APP_BODY, ACTIVE_BODY, 60)
        if not ok:
            return False, (f"gui.elf window did not appear: pixel{APP_BODY} = "
                           f"{got!r}, expected {ACTIVE_BODY:#x}")
        got = read_pixel(qemu, tree, phys, pitch, *APP_BORDER_L)
        if got != ACTIVE_BORDER:
            return False, f"gui.elf window border pixel = {got!r}"
        # Shell still alive: taskbar border and taskbar body still present.
        time.sleep(2.0)
        ok, detail = check_taskbar(qemu, tree, phys, pitch, active=False)
        if not ok:
            return False, "shell died while gui.elf was running: " + detail
        got = read_pixel(qemu, tree, phys, pitch, *TB_BODY)
        if got != INACTIVE_BODY:
            return False, f"taskbar body lost while gui.elf ran: {got!r}"
        # Background between windows still shows.
        got = read_pixel(qemu, tree, phys, pitch, 950, 400)
        if got != BG:
            return False, f"background pixel(950,400) = {got!r}"
    finally:
        shutdown(qemu)

    # 5. Same image (boot.cfg still `desktop`) on a VGA adapter without DISPI:
    #    graphical init fails, the system falls back to the CLI shell.
    qemu = start_qemu(tree, ("-vga", "cirrus"))
    try:
        ok, shot = wait_for_text(qemu, tree, "VenomOS>", 90)
        if not ok:
            return False, "cirrus: no shell prompt after desktop fallback:\n" + shot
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
        print(f"{'PASS' if ok else 'FAIL'}  desktop-shell", flush=True)
        if not ok:
            print("\n".join(detail.splitlines()[-8:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
