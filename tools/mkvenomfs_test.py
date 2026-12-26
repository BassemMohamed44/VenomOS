#!/usr/bin/env python3
"""Host-side test of tools/mkvenomfs.py. Runs in plain python3, no QEMU.

It builds throwaway disk images, mutates them with the tool (run as a
subprocess exactly as the Makefile does), and re-parses the on-disk
layout with struct code written independently of the tool. Covers:

  - a fresh (zeroed) image gets a superblock stamped, files are written,
    data comes back byte-identical;
  - replacing a file reuses the same table slot and frees the old
    blocks exactly like the kernel's fs::write;
  - a name the kernel would reject (32 chars) is refused and leaves the
    image completely untouched;
  - with exactly four isolated 1-block free islands, a 4-block file is
    written as four extents (mirrors find_free_extents), and a 20-block
    file is refused without touching the image;
  - the region right after the 16 MiB VenomFS area (the place of the
    FAT32 volume) is never modified;
  - an image too small to hold the VenomFS area is refused.
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "mkvenomfs.py")

# On-disk layout, copied from kernel/fs.cpp - the source of truth.
SECTOR = 512
VENOMFS_SECTORS = 32768
VENOMFS_BYTES = VENOMFS_SECTORS * SECTOR          # 16 MiB
TAIL_LEN = 8192                                   # stand-in for FAT32
IMAGE_LEN = VENOMFS_BYTES + TAIL_LEN

SUPERBLOCK_LBA = 256
FILE_TABLE_LBA = 257
FILE_TABLE_SECTORS = 9
BITMAP_LBA = 266
BITMAP_SECTORS = 8
DATA_START_LBA = 274

MAX_FILES = 64
TOTAL_DATA_BLOCKS = VENOMFS_SECTORS - DATA_START_LBA
MAGIC = b"VNFS"
TAIL_MARKER = bytes([0xF1, 0xE2, 0x0D, 0x15]) * (TAIL_LEN // 4)

# FileEntry, 72 bytes packed (re-declared here, not imported from the tool).
# The eight extent fields are INTERLEAVED (start0,count0,start1,count1, ...)
# because the C struct is `Extent{start_lba; block_count} extents[4]`.
ENTRY = struct.Struct("<32sIBB2x8I")

FAILS = []


def check(cond, what):
    if not cond:
        FAILS.append(what)
        print("FAIL: " + what)


def write_src(path, data):
    with open(path, "wb") as f:
        f.write(data)
    return path


def fresh_image(path):
    with open(path, "wb") as f:
        f.write(bytes(IMAGE_LEN))
    with open(path, "r+b") as f:
        f.seek(VENOMFS_BYTES)
        f.write(TAIL_MARKER)


def read_image(path):
    with open(path, "rb") as f:
        return f.read()


def tail_unchanged(buf):
    return buf[VENOMFS_BYTES:VENOMFS_BYTES + TAIL_LEN] == TAIL_MARKER


def superblock_ok(buf):
    sb = struct.unpack_from("4s7I", buf, SUPERBLOCK_LBA * SECTOR)
    return (sb[0] == MAGIC and sb[1] == 2 and sb[2] == TOTAL_DATA_BLOCKS
            and sb[3] == FILE_TABLE_LBA and sb[4] == FILE_TABLE_SECTORS
            and sb[5] == BITMAP_LBA and sb[6] == BITMAP_SECTORS
            and sb[7] == DATA_START_LBA)


def table(buf):
    raw = buf[FILE_TABLE_LBA * SECTOR:
              (FILE_TABLE_LBA + FILE_TABLE_SECTORS) * SECTOR]
    return [ENTRY.unpack(raw[i * 72:(i + 1) * 72])
            for i in range(MAX_FILES)]


def bitmap_of(buf):
    return buf[BITMAP_LBA * SECTOR:(BITMAP_LBA + BITMAP_SECTORS) * SECTOR]


def extents_of(entry):
    out = []
    for k in range(4):
        s, c = entry[4 + 2 * k], entry[5 + 2 * k]
        if c:
            out.append((s, c))
    return out


def find_name(buf, name):
    n = name.encode("ascii")
    for i, e in enumerate(table(buf)):
        if e[3] and e[0].rstrip(b"\0") == n:
            return i, e
    return None, None


def read_file(buf, name):
    """Logical content, consumed the way fs::read does."""
    _i, e = find_name(buf, name)
    if e is None:
        return None, b""
    out = b""
    for start_lba, count in extents_of(e):
        for i in range(count):
            out += buf[(start_lba + i) * SECTOR: (start_lba + i + 1) * SECTOR]
    return e, out[:e[1]]


def expected_bitmap(entries):
    bits = bytearray(BITMAP_SECTORS * SECTOR)
    for e in entries:
        if not e[3] or not e[2]:
            continue
        for start_lba, count in extents_of(e):
            first = start_lba - DATA_START_LBA
            for b in range(first, first + count):
                bits[b // 8] |= 1 << (b % 8)
    return bytes(bits)


def bitmap_consistent(buf):
    return bitmap_of(buf) == expected_bitmap(table(buf))


def run_tool(disk, *specs):
    return subprocess.run([sys.executable, TOOL, disk] + list(specs),
                          capture_output=True, text=True)


def expect_ok(proc, what):
    if proc.returncode != 0:
        check(False, "tool rejected %s: %s" % (what, proc.stderr.strip()))
        return False
    return True


def run_all(work):
    # ---------- 1. a fresh image has no superblock --------------------
    disk = os.path.join(work, "disk.img")
    fresh_image(disk)
    buf0 = read_image(disk)
    check(buf0[SUPERBLOCK_LBA * SECTOR:
                SUPERBLOCK_LBA * SECTOR + 4] != MAGIC,
          "fresh image unexpectedly has a superblock")

    # ---------- 2. first write: fresh format + two files --------------
    data_a = bytes((i % 256 for i in range(1000)))        # 2 blocks
    data_big = bytes([0x5C] * 2050)               # 5 blocks
    src_a = write_src(os.path.join(work, "a.bin"), data_a)
    src_a_new = write_src(os.path.join(work, "a_new.bin"), bytes([0xAB] * 1500))
    src_big = write_src(os.path.join(work, "big.bin"), data_big)

    proc = run_tool(disk, "alpha.elf=" + src_a, "notes.txt=" + src_big)
    if not expect_ok(proc, "first write"):
        return 1

    buf = read_image(disk)
    check(superblock_ok(buf), "superblock is wrong after fresh format")
    check(tail_unchanged(buf), "FAT32 region was modified")

    i_a, e_a = find_name(buf, "alpha.elf")
    _i, e_n = find_name(buf, "notes.txt")
    _e, got_a = read_file(buf, "alpha.elf")
    _e, got_big = read_file(buf, "notes.txt")
    check(e_a is not None and got_a == data_a,
          "alpha.elf data wrong after first write")
    check(e_n is not None and got_big == data_big,
          "notes.txt data wrong after first write")
    check(e_a is not None and e_a[1] == len(data_a) and e_a[2] == 1,
          "alpha.elf entry size/extent_count wrong")
    check(e_n is not None and e_n[1] == len(data_big) and e_n[2] == 1,
          "notes.txt entry size/extent_count wrong")
    check(bitmap_consistent(buf),
          "bitmap does not match the file table after first write")

    # ---------- 3. replace alpha.elf ----------------------------------
    proc = run_tool(disk, "alpha.elf=" + src_a_new)
    if not expect_ok(proc, "replace alpha.elf"):
        return 1
    buf = read_image(disk)
    slot2, e2 = find_name(buf, "alpha.elf")
    _e, got2 = read_file(buf, "alpha.elf")
    _i, e3 = find_name(buf, "notes.txt")
    _e, got3 = read_file(buf, "notes.txt")
    check(e2 is not None and got2 == bytes([0xAB] * 1500),
          "alpha.elf data wrong after replace")
    check(e3 is not None and got3 == data_big, "notes.txt damaged by replace")
    check(slot2 == i_a,
          "replace took a different slot (fs::write reuses the freed one)")
    check(bitmap_consistent(buf),
          "bitmap does not match the file table after replace")

    # ---------- 4. over-long name: refused, image untouched -----------
    before = read_image(disk)
    proc = run_tool(disk, "x" * 32 + ".elf=" + src_a)
    check(proc.returncode != 0, "32-char name was accepted")
    check("name too long" in proc.stderr, "long-name refusal message missing")
    check(read_image(disk) == before, "refused write touched the image")

    # ---------- 5. four isolated 1-block free islands -----------------
    # Eight 1-block seeds take blocks 0..7; one filler file takes blocks
    # 8..32493 (everything else). Shrinking seeds 1,3,5,7 to zero bytes
    # leaves exactly four isolated free blocks: 1, 3, 5, 7.
    disk2 = os.path.join(work, "disk2.img")
    fresh_image(disk2)
    specs = []
    for i in range(8):
        n = "seed%d" % i
        specs.append(n + ".bin=" + write_src(
            os.path.join(work, n + ".bin"), bytes([0x30 + i]) * SECTOR))
    filler_blocks = TOTAL_DATA_BLOCKS - 8
    specs.append("fill.bin=" + write_src(
        os.path.join(work, "fill.bin"),
        bytes((i * 7 + 1) & 0xFF for i in range(filler_blocks * SECTOR))))
    if not expect_ok(run_tool(disk2, *specs), "seed + filler files"):
        return 1

    empty = write_src(os.path.join(work, "empty.bin"), b"")
    for i in (1, 3, 5, 7):
        if not expect_ok(run_tool(disk2, "seed%d.bin=%s" % (i, empty)),
                         "shrink seed%d" % i):
            return 1

    # A 20-block file can take at most the four isolated blocks: refused.
    before5 = read_image(disk2)
    big20 = write_src(os.path.join(work, "twenty.bin"),
                      bytes([0x77]) * (20 * SECTOR))
    proc = run_tool(disk2, "nofit.elf=" + big20)
    check(proc.returncode != 0, "20-block file fit into four islands")
    check("not enough free space" in proc.stderr,
          "no-space refusal message missing")
    check(read_image(disk2) == before5,
          "refused write left the image modified")

    # A 4-block file must take those four blocks as four 1-block extents.
    frag4 = bytes(range(256)) * 8                  # exactly 4 blocks
    frag4_src = os.path.join(work, "four.bin")
    write_src(frag4_src, frag4)
    if not expect_ok(run_tool(disk2, "frag4.elf=" + frag4_src),
                     "4-extent write"):
        return 1
    buf2 = read_image(disk2)
    _i, e4 = find_name(buf2, "frag4.elf")
    _e, got4 = read_file(buf2, "frag4.elf")
    check(e4 is not None and got4 == frag4, "frag4.elf data wrong")
    want = [DATA_START_LBA + b for b in (1, 3, 5, 7)]
    got = [s for s, _c in extents_of(e4)] if e4 else []
    cnt = [c for _s, c in extents_of(e4)] if e4 else []
    check(e4 is not None and e4[1] == len(frag4) and e4[2] == 4
          and cnt == [1, 1, 1, 1],
          "frag4.elf expected four 1-block extents, got %r" % cnt)
    check(e4 is not None and sorted(got) == want,
          "frag4.elf extents %r, expected %r" % (got, want))
    check(bitmap_consistent(buf2),
          "bitmap does not match the file table after 4-extent write")
    check(tail_unchanged(buf2), "FAT32 region was modified (disk2)")

    # ---------- 6. an image too small is refused ----------------------
    small = os.path.join(work, "small.img")
    write_src(small, bytes(SECTOR))
    proc = run_tool(small, "alpha.elf=" + src_a)
    check(proc.returncode != 0, "too-small image was accepted")
    check("image too small" in proc.stderr, "small-image refusal missing")
    return 0


def main():
    work = tempfile.mkdtemp(prefix="mkvenomfs_test_")
    try:
        rc = run_all(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if FAILS:
        for f in FAILS:
            print("  - " + f)
        print("%d check(s) FAILED" % len(FAILS))
        return 1
    if rc:
        return rc
    print("PASS  mkvenomfs host test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
