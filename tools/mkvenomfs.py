#!/usr/bin/env python3
"""Add (or replace) files inside the VenomFS area of a VenomOS disk image.

usage: mkvenomfs.py DISKIMG NAME1=SRC1 [NAME2=SRC2 ...]

The image is a raw disk: VenomFS occupies the first 16 MiB (sectors 0..32767)
right after the bootloader and kernel; the FAT32 volume starts at sector
32768 and is left byte-for-byte untouched. This tool works on that copy in
place - build the image first (make all), then add files:

    python3 tools/mkvenomfs.py build/venomos.img calcpie.elf=build/calcpie.elf

It mirrors the kernel's on-disk format exactly (kernel/fs.cpp):

  - the VenomFS superblock lives at sector 256 (magic "VNFS", version 2).
    A brand-new image has no superblock, in which case the tool formats the
    whole VenomFS area the same way the kernel's first-boot format() does.
  - up to 64 file entries (packed: 32-byte NUL-terminated name, u32 size,
    u8 extent count, u8 used, u16 reserved, four 8-byte extents of
    {u32 start_lba, u32 block_count}) fill sectors 257..265;
  - the bitmap covers the 32494 data blocks starting at sector 274 and
    fills sectors 266..273; bit set = in use;
  - allocation uses one contiguous run when possible, otherwise up to
    4 runs taken from the front of the free list - the same policy as
    fs::write (find_free_run, then find_free_extents).

Validation fails before the image is modified when a name would not be
accepted by the kernel (31 characters max), the file table is full, or no
(single-run or 4-run) space exists for a file.
"""
import struct
import sys

SECTOR = 512
VENOMFS_SECTORS = 32768          # first 16 MiB of the image
FAT_START_SECTOR = 32768         # sector where the FAT32 volume begins

SUPERBLOCK_LBA = 256
FILE_TABLE_LBA = 257
FILE_TABLE_SECTORS = 9
BITMAP_LBA = 266
BITMAP_SECTORS = 8
DATA_START_LBA = 274

MAGIC = b"VNFS"
VENOMFS_VERSION = 2
MAX_FILES = 64
MAX_NAME = 31                    # 32-byte field, NUL-terminated
MAX_EXTENTS = 4
TOTAL_DATA_BLOCKS = VENOMFS_SECTORS - DATA_START_LBA

# FileEntry, 72 bytes packed. The eight extent fields are INTERLEAVED
# (start0,count0,start1,count1,...) because the C struct holds
# `Extent{start_lba; block_count} extents[4]` - not "4 starts then 4 counts".
ENTRY = struct.Struct("<32sIBB2x8I")


def extents(entry):
    """The (start_lba, block_count) pairs of a FileEntry tuple.

    The C layout is `Extent extents[4]` with `Extent{start, block_count}`,
    so the eight extent fields are interleaved: start0,count0,start1,count1,
    ...  They are NOT "4 starts then 4 counts".
    """
    out = []
    for k in range(4):
        start_lba = entry[4 + 2 * k]
        block_count = entry[5 + 2 * k]
        if block_count:
            out.append((start_lba, block_count))
    return out


def superblock_bytes():
    sb = struct.pack(
        "4s7I", MAGIC, VENOMFS_VERSION, TOTAL_DATA_BLOCKS,
        FILE_TABLE_LBA, FILE_TABLE_SECTORS, BITMAP_LBA, BITMAP_SECTORS,
        DATA_START_LBA)
    return sb.ljust(SECTOR, b"\0")


def read_entries(buf):
    raw = buf[FILE_TABLE_LBA * SECTOR:
              (FILE_TABLE_LBA + FILE_TABLE_SECTORS) * SECTOR]
    return [ENTRY.unpack(raw[i * 72:(i + 1) * 72]) for i in range(MAX_FILES)]


def write_entries(buf, entries):
    raw = b"".join(ENTRY.pack(*e) for e in entries)
    buf[FILE_TABLE_LBA * SECTOR:
        (FILE_TABLE_LBA + FILE_TABLE_SECTORS) * SECTOR] = raw


def rebuild_bitmap(entries):
    bits = bytearray(BITMAP_SECTORS * SECTOR)
    for e in entries:
        if not e[3] or not e[2]:
            continue
        for start_lba, block_count in extents(e):
            first = start_lba - DATA_START_LBA
            for b in range(first, first + block_count):
                bits[b // 8] |= 1 << (b % 8)
    return bytes(bits)


def find_free_run(bitmap, needed):
    """Mirror of find_free_run: the first run of `needed` free blocks."""
    if needed == 0:
        return 0
    run_start, run_length = 0, 0
    for b in range(TOTAL_DATA_BLOCKS):
        if bitmap[b // 8] & (1 << (b % 8)):
            run_length = 0
        else:
            if run_length == 0:
                run_start = b
            run_length += 1
            if run_length == needed:
                return run_start
    return None


def find_free_runs(bitmap, needed, max_extents):
    """Mirror of find_free_extents: up to max_extents runs (no set bits)."""
    extents = []
    block, remaining = 0, needed
    while block < TOTAL_DATA_BLOCKS and remaining > 0 and len(extents) < max_extents:
        if bitmap[block // 8] & (1 << (block % 8)):
            block += 1
            continue
        start = block
        length = 0
        while (block < TOTAL_DATA_BLOCKS
               and not (bitmap[block // 8] & (1 << (block % 8)))
               and length < remaining):
            length += 1
            block += 1
        extents.append((DATA_START_LBA + start, length))
        remaining -= length
    if remaining > 0:
        return None
    # The kernel marks the bitmap as it allocates; so do we.
    for start_lba, count in extents:
        first = start_lba - DATA_START_LBA
        for b in range(first, first + count):
            bitmap[b // 8] |= 1 << (b % 8)
    return extents


def parse_args(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    disk = argv[0]
    files = []
    for spec in argv[1:]:
        name, sep, src = spec.partition("=")
        if not sep or not name:
            raise SystemExit("need NAME=SRC, got %r" % spec)
        if len(name) > MAX_NAME:
            raise SystemExit(
                "name too long (%d > %d) - the kernel stores 31 chars: %r"
                % (len(name), MAX_NAME, name))
        files.append((name, src))
    return disk, files


def main(argv):
    if len(argv) < 1:
        raise SystemExit(__doc__)
    disk, files = parse_args(argv)

    with open(disk, "rb") as f:
        buf = bytearray(f.read())
    if len(buf) < FAT_START_SECTOR * SECTOR:
        raise SystemExit(
            "image too small: %d bytes, need at least %d"
            % (len(buf), FAT_START_SECTOR * SECTOR))

    formatted = not buf[SUPERBLOCK_LBA * SECTOR:
                        (SUPERBLOCK_LBA + 1) * SECTOR][:4] == MAGIC
    if formatted:
        buf[SUPERBLOCK_LBA * SECTOR:
            (SUPERBLOCK_LBA + 1) * SECTOR] = superblock_bytes()

    entries = read_entries(buf)
    # Trust the file table as the source of truth and rebuild the bitmap,
    # exactly like fs::init does on every mount.
    bitmap = bytearray(rebuild_bitmap(entries))

    def set_bit(b):
        bitmap[b // 8] |= 1 << (b % 8)

    def clear_bit(b):
        bitmap[b // 8] &= ~(1 << (b % 8)) & 0xFF

    # Stage everything in memory first; the image is written only if all
    # files fit, so a failure never leaves the disk half-modified.
    planned = {}   # name -> (src_bytes, extents, slot)
    for name, src in files:
        with open(src, "rb") as f:
            data = f.read()
        blocks_needed = (len(data) + SECTOR - 1) // SECTOR

        # replace-or-create, like fs::write: free the old extents first.
        existing = next((i for i, e in enumerate(entries)
                         if e[3] and e[0].rstrip(b"\0") == name.encode("ascii")),
                        None)
        if existing is not None:
            for start_lba, count in extents(entries[existing]):
                first = start_lba - DATA_START_LBA
                for b in range(first, first + count):
                    clear_bit(b)
            entries[existing] = (b"", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        else:
            existing = next((i for i, e in enumerate(entries) if not e[3]), None)
            if existing is None:
                raise SystemExit("file table full (%d files)" % MAX_FILES)
        # fs::write keeps the freed slot when the name already existed.
        slot = existing
        # Reserve the slot immediately (like fs::write updates the table
        # in place), or a later file in this same call would claim it too.
        e = entries[slot]
        entries[slot] = (e[0], e[1], e[2], 1,
                         e[4], e[5], e[6], e[7], e[8], e[9], e[10], e[11])

        if blocks_needed == 0:
            exts = []
        else:
            run_start = find_free_run(bitmap, blocks_needed)
            if run_start is not None:
                exts = [(run_start + DATA_START_LBA, blocks_needed)]
            else:
                exts = find_free_runs(bitmap, blocks_needed, MAX_EXTENTS)
            if exts is None:
                raise SystemExit(
                    "not enough free space for %r (%d blocks, at most "
                    "%d extents)" % (name, blocks_needed, MAX_EXTENTS))
            for start_lba, count in exts:
                first = start_lba - DATA_START_LBA
                for b in range(first, first + count):
                    set_bit(b)
        planned[name] = (data, exts, slot)

    # Commit: file data, then table, then bitmap.
    for _name, (data, exts, _slot) in planned.items():
        off = 0
        for start_lba, count in exts:
            for i in range(count):
                chunk = data[off:off + SECTOR]
                buf[(start_lba + i) * SECTOR:
                    (start_lba + i + 1) * SECTOR] = chunk.ljust(SECTOR, b"\0")
                off += SECTOR

    for _name, (data, exts, slot) in planned.items():
        name32 = _name.encode("ascii").ljust(32, b"\0")[:32]
        count = len(exts)
        exts = list(exts) + [(0, 0)] * (4 - count)
        entries[slot] = (name32, len(data), count, 1,
                         *sum((list(t) for t in exts), []))

    write_entries(buf, entries)
    buf[BITMAP_LBA * SECTOR:
        (BITMAP_LBA + BITMAP_SECTORS) * SECTOR] = bitmap

    with open(disk, "wb") as f:
        f.write(buf)
    for name, _ in planned.items():
        print("wrote %s" % name)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
