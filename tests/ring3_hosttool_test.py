#!/usr/bin/env python3
"""Boot VenomOS in QEMU and run a program placed on disk by the host-side tool.

Unlike the kernel-seeded demos (hello.elf, hellopie.elf), this test stages its
programs into the disk image *from the host*, with tools/mkvenomfs.py, before
booting. That proves the tool writes a VenomFS layout the kernel's own driver
understands:

  1. `make` builds the image (VenomFS seeded only by the kernel's formats),
  2. `make build/demo_piething_pie.elf` builds a second static PIE that is
     NEVER embedded in the kernel,
  3. `python3 tools/mkvenomfs.py` places `piething.elf` (the PIE) and a plain
     text file `hostnote.txt` onto the image,
  4. the kernel boots and mounts the same VenomFS it found on the host.

Expected on screen: the tool-placed PIE prints its own message and `wait`
reports its exit code 7; `cat hostnote.txt` prints the host-written text;
`ls` lists both tool-placed files alongside the kernel-seeded ones.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HOST_NOTE = ("hello from the host-side tool\n"
             "this file was written by tools/mkvenomfs.py, not the kernel\n")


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
    tree = os.path.join(work, "hosttool")
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stderr
    # The demo is only used by the host tool: never embedded in the kernel.
    pie = subprocess.run(["make", "-C", tree, "build/demo_piething_pie.elf"],
                         capture_output=True, text=True)
    if pie.returncode != 0:
        return False, pie.stderr

    with open(os.path.join(tree, "hostnote_src.txt"), "w",
              newline="\n") as f:
        f.write(HOST_NOTE)
    staged = subprocess.run(
        [sys.executable, "tools/mkvenomfs.py", "build/venomos.img",
         "piething.elf=build/demo_piething_pie.elf",
         "hostnote.txt=hostnote_src.txt"],
        capture_output=True, text=True, cwd=tree)
    if staged.returncode != 0:
        return False, ("mkvenomfs refused to stage programs: "
                       + staged.stderr)

    qemu = subprocess.Popen(
        ["qemu-system-x86_64",
         "-drive", "format=raw,file=build/venomos.img,if=ide",
         "-display", "none", "-serial", "none", "-monitor", "stdio", "-no-reboot"],
        cwd=tree, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    try:
        ok, shot = wait_for(qemu, tree, "VenomOS>")
        if not ok:
            return False, shot

        # 1. run the tool-placed PIE; it prints a unique message, exits 7.
        type_line(qemu, "run piething.elf")
        ok, shot = wait_for(qemu, tree,
                            "piething: this program came from the host-side tool", 30)
        if not ok:
            return False, shot
        type_line(qemu, "wait")
        ok, shot = wait_for(qemu, tree, "exited with code 7", 30)
        if not ok:
            return False, shot

        # 2. cat the plain text file the host tool put on disk.
        type_line(qemu, "cat hostnote.txt")
        ok, shot = wait_for(qemu, tree,
                            "this file was written by tools/mkvenomfs.py", 30)
        if not ok:
            return False, shot

        # 3. ls shows the tool-placed files next to the kernel-seeded
        #    ones. "piething.elf  (" (name + the listing's "  (N bytes)")
        #    marks real ls output - the bare name already appears in the
        #    "Loading piething.elf..." line from the run step.
        type_line(qemu, "ls")
        ok, shot = wait_for(qemu, tree, "piething.elf  (", 30)
        if not ok:
            return False, shot
        end = time.time() + 10
        while time.time() < end:
            shot = screen(qemu, tree)
            if all(n in shot for n in
                   ("hostnote.txt", "hello.elf", "hellopie.elf")):
                break
            time.sleep(0.3)
        for name in ("hostnote.txt", "hello.elf", "hellopie.elf"):
            if name not in shot:
                return False, shot
        return True, shot
    finally:
        qemu.kill()
        qemu.wait()


def main():
    with tempfile.TemporaryDirectory() as work:
        ok, detail = run_case(work)
        print(f"{'PASS' if ok else 'FAIL'}  ring3-hosttool", flush=True)
        if not ok:
            print("\n".join([l for l in detail.splitlines() if l][-6:]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
