#!/usr/bin/env python3
"""Boot VenomOS in QEMU and check that a faulting ring 3 program only kills itself.

Each case injects a few instructions at the top of kernel/demo_elf.asm in a
temporary copy of the tree, builds it, runs hello.elf, then asks the shell to
`wait` for the child. Any extra arguments are passed to make, e.g.
    python3 tests/ring3_fault_test.py CXX=x86_64-elf-g++
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# name, injected instructions, expected exit code
CASES = [
    ("divide-error",   "xor edx, edx\n xor ecx, ecx\n div ecx", -1),
    ("debug-tf",       "pushfq\n or qword [rsp], 0x100\n popfq\n nop", -1),
    ("invalid-opcode", "ud2", -1),
    ("sse-disabled",   "movaps xmm0, xmm0", -1),
    ("privileged",     "cli", -1),
    ("page-fault",     "mov rax, [abs 0]", -1),
    ("df-set-syscall", "std", 42),   # regression only: must still run to the end
]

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

def run_case(name, code, expected, work):
    tree = os.path.join(work, name)
    shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
    asm = os.path.join(tree, "kernel", "demo_elf.asm")
    with open(asm, newline="") as f:
        source = f.read()
    with open(asm, "w", newline="") as f:
        f.write(source.replace("_start:", "_start:\n " + code, 1))
    built = subprocess.run(["make", "-C", tree] + sys.argv[1:],
                           capture_output=True, text=True)
    if built.returncode != 0:
        return False, built.stderr
    # cache=unsafe: keeps slow host flushes from tripping the ATA driver's timeout.
    qemu = subprocess.Popen(
        ["qemu-system-x86_64",
         "-drive", "format=raw,file=build/venomos.img,if=ide,cache=unsafe",
         "-display", "none", "-serial", "none", "-monitor", "stdio", "-no-reboot"],
        cwd=tree, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    try:
        ok, shot = wait_for(qemu, tree, "VenomOS>")
        if not ok:
            return False, shot
        type_line(qemu, "run hello.elf")
        time.sleep(2)
        type_line(qemu, "wait")
        return wait_for(qemu, tree, f"exited with code {expected}", 20)
    finally:
        qemu.kill()
        qemu.wait()

def main():
    failed = 0
    with tempfile.TemporaryDirectory() as work:
        for name, code, expected in CASES:
            ok, detail = run_case(name, code, expected, work)
            print(f"{'PASS' if ok else 'FAIL'}  {name}", flush=True)
            if not ok:
                failed += 1
                print("\n".join([l for l in detail.splitlines() if l][-4:]))
    print(f"{len(CASES) - failed}/{len(CASES)} passed")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
