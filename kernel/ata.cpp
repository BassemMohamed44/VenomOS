#include "ata.hpp"
#include "../include/io.hpp"

namespace ata {

namespace {

constexpr uint16_t PORT_DATA        = 0x1F0;
constexpr uint16_t PORT_ERROR       = 0x1F1;
constexpr uint16_t PORT_FEATURES    = 0x1F1;
constexpr uint16_t PORT_SECTOR_COUNT = 0x1F2;
constexpr uint16_t PORT_LBA_LOW      = 0x1F3;
constexpr uint16_t PORT_LBA_MID      = 0x1F4;
constexpr uint16_t PORT_LBA_HIGH     = 0x1F5;
constexpr uint16_t PORT_DRIVE_HEAD   = 0x1F6;
constexpr uint16_t PORT_STATUS       = 0x1F7;
constexpr uint16_t PORT_COMMAND      = 0x1F7;
constexpr uint16_t PORT_ALT_STATUS   = 0x3F6;

constexpr uint8_t STATUS_ERR = 1 << 0;
constexpr uint8_t STATUS_DRQ = 1 << 3;
constexpr uint8_t STATUS_DF  = 1 << 5;
constexpr uint8_t STATUS_BSY = 1 << 7;

constexpr uint8_t CMD_READ_SECTORS  = 0x20;
constexpr uint8_t CMD_WRITE_SECTORS = 0x30;
constexpr uint8_t CMD_CACHE_FLUSH   = 0xE7;
constexpr uint8_t CMD_IDENTIFY      = 0xEC;

constexpr uint8_t DRIVE_MASTER_LBA = 0xE0;

void io_delay_400ns() {
    io::inb(PORT_ALT_STATUS);
    io::inb(PORT_ALT_STATUS);
    io::inb(PORT_ALT_STATUS);
    io::inb(PORT_ALT_STATUS);
}

// Timeouts are measured with the TSC: syscalls run with interrupts off, so the
// timer tick count does not advance while they wait for the disk.
constexpr uint32_t PIT_HZ = 1193182;
constexpr uint16_t PIT_CHANNEL2 = 0x42;
constexpr uint16_t PIT_COMMAND = 0x43;
constexpr uint16_t PORT_PIT_GATE = 0x61;
constexpr uint32_t CALIBRATION_MS = 10;
// ATA allows a cache flush to take up to 30 seconds.
constexpr uint64_t TIMEOUT_MS = 30000;

// Used if calibration fails. Deliberately high: a long timeout is the safe error.
uint64_t tsc_per_ms = 5000000;

uint64_t read_tsc() {
    uint32_t low, high;
    asm volatile("rdtsc" : "=a"(low), "=d"(high));
    return (static_cast<uint64_t>(high) << 32) | low;
}

// Counts TSC cycles across one PIT channel 2 countdown. Interrupts are held off
// so that being preempted cannot inflate the measurement.
void calibrate_tsc() {
    constexpr uint16_t count = PIT_HZ / (1000 / CALIBRATION_MS);

    uint64_t flags;
    asm volatile("pushfq; pop %0; cli" : "=r"(flags) : : "memory");

    const uint8_t gate = io::inb(PORT_PIT_GATE);
    io::outb(PORT_PIT_GATE, static_cast<uint8_t>((gate & ~0x02) | 0x01));   // gate on, speaker off
    io::outb(PIT_COMMAND, 0xB0);                                            // channel 2, mode 0
    io::outb(PIT_CHANNEL2, static_cast<uint8_t>(count & 0xFF));
    io::outb(PIT_CHANNEL2, static_cast<uint8_t>(count >> 8));

    const uint64_t start = read_tsc();
    bool expired = false;
    for (uint32_t i = 0; i < 10000000 && !expired; ++i) {
        expired = (io::inb(PORT_PIT_GATE) & 0x20) != 0;
    }
    const uint64_t cycles = read_tsc() - start;
    io::outb(PORT_PIT_GATE, gate);

    if (flags & (1ull << 9)) {
        asm volatile("sti" : : : "memory");
    }

    if (expired && cycles >= CALIBRATION_MS) tsc_per_ms = cycles / CALIBRATION_MS;
}

// Waits until the drive is not busy and, if `required` is non-zero, also reports
// those bits. The other status bits are only meaningful once BSY is clear.
bool wait_status(uint8_t required) {
    const uint64_t start = read_tsc();
    const uint64_t limit = tsc_per_ms * TIMEOUT_MS;
    do {
        const uint8_t status = io::inb(PORT_STATUS);
        if (status & STATUS_BSY) continue;
        if (required == 0) return true;
        if (status & (STATUS_ERR | STATUS_DF)) return false;
        if (status & required) return true;
    } while (read_tsc() - start < limit);
    return false;
}

bool wait_not_busy() { return wait_status(0); }

bool wait_for_data() {
    io_delay_400ns();   // give the drive time to update its status
    return wait_status(STATUS_DRQ);
}

void select_drive_lba(uint32_t lba) {
    io::outb(PORT_DRIVE_HEAD, static_cast<uint8_t>(DRIVE_MASTER_LBA | ((lba >> 24) & 0x0F)));
    io_delay_400ns();
}

int fault_countdown = -1;

bool should_inject_fault() {
    if (fault_countdown < 0) return false;
    if (fault_countdown == 0) {
        fault_countdown = -1;
        return true;
    }
    --fault_countdown;
    return false;
}

}

void debug_fail_next(int calls_until_failure) {
    fault_countdown = calls_until_failure;
}

bool init() {
    calibrate_tsc();
    select_drive_lba(0);

    io::outb(PORT_SECTOR_COUNT, 0);
    io::outb(PORT_LBA_LOW, 0);
    io::outb(PORT_LBA_MID, 0);
    io::outb(PORT_LBA_HIGH, 0);
    io::outb(PORT_COMMAND, CMD_IDENTIFY);

    uint8_t status = io::inb(PORT_STATUS);
    if (status == 0 || status == 0xFF) return false;   // no drive / floating bus

    if (!wait_not_busy()) return false;

    if (io::inb(PORT_LBA_MID) != 0 || io::inb(PORT_LBA_HIGH) != 0) return false;

    if (!wait_for_data()) return false;

    for (int i = 0; i < 256; ++i) {
        io::inw(PORT_DATA);
    }

    return true;
}

bool read_sectors(uint32_t lba, uint32_t count, void* buffer) {
    if (count == 0) return true;
    if (should_inject_fault()) return false;

    select_drive_lba(lba);
    if (!wait_not_busy()) return false;

    io::outb(PORT_SECTOR_COUNT, static_cast<uint8_t>(count));
    io::outb(PORT_LBA_LOW, static_cast<uint8_t>(lba & 0xFF));
    io::outb(PORT_LBA_MID, static_cast<uint8_t>((lba >> 8) & 0xFF));
    io::outb(PORT_LBA_HIGH, static_cast<uint8_t>((lba >> 16) & 0xFF));
    io::outb(PORT_COMMAND, CMD_READ_SECTORS);

    uint16_t* words = reinterpret_cast<uint16_t*>(buffer);
    for (uint32_t sector = 0; sector < count; ++sector) {
        if (!wait_for_data()) return false;
        for (uint32_t i = 0; i < SECTOR_SIZE / 2; ++i) {
            words[sector * (SECTOR_SIZE / 2) + i] = io::inw(PORT_DATA);
        }
    }

    return true;
}

bool write_sectors(uint32_t lba, uint32_t count, const void* buffer) {
    if (count == 0) return true;
    if (should_inject_fault()) return false;

    select_drive_lba(lba);
    if (!wait_not_busy()) return false;

    io::outb(PORT_SECTOR_COUNT, static_cast<uint8_t>(count));
    io::outb(PORT_LBA_LOW, static_cast<uint8_t>(lba & 0xFF));
    io::outb(PORT_LBA_MID, static_cast<uint8_t>((lba >> 8) & 0xFF));
    io::outb(PORT_LBA_HIGH, static_cast<uint8_t>((lba >> 16) & 0xFF));
    io::outb(PORT_COMMAND, CMD_WRITE_SECTORS);

    const uint16_t* words = reinterpret_cast<const uint16_t*>(buffer);
    for (uint32_t sector = 0; sector < count; ++sector) {
        if (!wait_for_data()) return false;
        for (uint32_t i = 0; i < SECTOR_SIZE / 2; ++i) {
            io::outw(PORT_DATA, words[sector * (SECTOR_SIZE / 2) + i]);
        }
    }

    // The last sector must be accepted before the next command is issued.
    if (!wait_not_busy()) return false;
    io::outb(PORT_COMMAND, CMD_CACHE_FLUSH);
    io_delay_400ns();
    if (!wait_not_busy()) return false;

    return (io::inb(PORT_STATUS) & (STATUS_ERR | STATUS_DF)) == 0;
}

}
