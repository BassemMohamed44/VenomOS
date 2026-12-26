#!/usr/bin/env python3
"""Boot VenomOS in QEMU and run a position-independent (ET_DYN) executable.

The kernel seeds `hellopie.elf` on VenomFS at boot: it is the demo program
linked with `ld -pie -static` (genuine ET_DYN, no relocations, no
interpreter). Running it end to end proves the ELF loader:
  - accepts ET_DYN (not just ET_EXEC)
  - applies the fixed load delta (PIE_BASE - USER_SPACE_MIN) to every
    PT_LOAD segment and to the entry point
  - runs the relocated entry in ring 3 with the standard argv/exit-code ABI

Expected on screen: the demo message, then `wait` reports exit code 42.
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


def wait_for(qemu, work, text, seconds=60):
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
        time.sleep(0.08)
    qemu.stdin.write(b"sendkey ret\n")
    qemu.stdin.flush()


def run_case(work):
    tree = os.path.join(work, "pie")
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
        type_line(qemu, "run hellopie.elf")
        ok, shot = wait_for(qemu, tree, "Hello from a genuine ELF64", 30)
        if not ok:
            return False, shot
        # the shell reaps the PIE process; its exit code is the demo's 42
        type_line(qemu, "wait")
        ok, shot = wait_for(qemu, tree, "exited with code 42", 30)
        if not ok:
            return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-pie", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-6:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
