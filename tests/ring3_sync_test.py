#!/usr/bin/env python3
"""Boot VenomOS in QEMU and run the kernel sync primitives self-test command.

The image is built from a copy of the tree, booted to the shell prompt, the
screen is cleared so the boot-time self-test line cannot be mistaken for the
command result, and then `sync` is typed. The test passes only when the shell
prints "Sync primitives self-test: PASS".
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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
        time.sleep(0.3)
    return False, last


def type_line(qemu, line):
    for ch in line:
        key = {" ": "spc", ".": "dot"}.get(ch, ch)
        qemu.stdin.write(f"sendkey {key}\n".encode())
        qemu.stdin.flush()
        time.sleep(0.08)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def run_case(work):
    tree = os.path.join(work, "sync")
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
        ok, shot = wait_until(qemu, tree, lambda s: "VenomOS>" in s, 90)
        if not ok:
            return False, shot
        type_line(qemu, "clear")
        ok, shot = wait_until(
            qemu, tree, lambda s: "Sync primitives self-test" not in s, 15)
        if not ok:
            return False, shot
        type_line(qemu, "sync")
        ok, shot = wait_until(
            qemu, tree,
            lambda s: ("Sync primitives self-test: PASS" in s or
                       "Sync primitives self-test: FAIL" in s), 120)
        if not ok or "Sync primitives self-test: PASS" not in shot:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-sync", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-6:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
