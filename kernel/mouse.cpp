#include "mouse.hpp"

#include "../include/io.hpp"
#include "fb.hpp"

namespace mouse {

namespace {

constexpr uint8_t DATA_PORT = 0x60;
constexpr uint8_t STATUS_PORT = 0x64;
constexpr uint8_t STATUS_OUTPUT_FULL = 0x01;
constexpr uint8_t STATUS_INPUT_FULL = 0x02;

constexpr uint8_t CMD_READ_CONFIG = 0x20;
constexpr uint8_t CMD_WRITE_CONFIG = 0x60;
constexpr uint8_t CMD_ENABLE_PORT2 = 0xA8;
constexpr uint8_t CMD_WRITE_PORT2 = 0xD4;
constexpr uint8_t CONFIG_PORT2_IRQ = 0x02;
constexpr uint8_t CONFIG_PORT2_CLOCK_DISABLED = 0x20;
constexpr uint8_t MOUSE_SET_DEFAULTS = 0xF6;
constexpr uint8_t MOUSE_ENABLE_REPORTING = 0xF4;
constexpr uint8_t MOUSE_ACK = 0xFA;

// Small white triangle; the top-left pixel is the pointer tip, so the
// reported (x, y) is exactly the pixel the user aims at.
constexpr uint32_t CURSOR_W = 6;
constexpr uint32_t CURSOR_H = 6;
constexpr uint32_t CURSOR_FG = 0x00FFFFFFu;
// MSB-first bit per column (paint_glyph tests 0x80 >> col), so a row that
// fills columns 0..k has bits 7..7-k set: the triangle grows right/down.
const uint8_t cursor_glyph[CURSOR_H] = { 0x80, 0xC0, 0xE0, 0xF0, 0xF8, 0xFC };

// All state lives in BSS; init() (ring 0, before any IRQ 12 can fire) sets
// the defaults, so nothing needs .data storage.
bool g_ready;
bool g_visible;
bool g_dirty;
bool g_moved;
bool have_old;
int32_t g_x;
int32_t g_y;
uint8_t g_buttons;
uint32_t old_x;
uint32_t old_y;
uint32_t old_px[CURSOR_W * CURSOR_H];

// Ring buffer of movement and button events (Stage 14.3). IRQ 12 is the
// only producer; SYS_MOUSE_POLL is the consumer. Both sides use a brief
// CLI/STI critical section or run with interrupts disabled.
constexpr uint8_t EVENT_QUEUE_SIZE = 64;
Event event_queue[EVENT_QUEUE_SIZE];
volatile uint8_t event_head = 0;
volatile uint8_t event_tail = 0;

// PS/2 mouse packet assembly (3 bytes). The i8042 can deliver one byte
// per IRQ 12, so bytes are collected across interrupts.
uint8_t packet[3];
uint8_t packet_index = 0;

void enqueue_event(uint8_t type, uint8_t button, int32_t dx, int32_t dy) {
    const uint8_t next = static_cast<uint8_t>((event_head + 1) % EVENT_QUEUE_SIZE);
    if (next == event_tail) return;   // queue full: drop the newest event
    Event& ev = event_queue[event_head];
    ev.type = type;
    ev.button = button;
    ev.buttons = g_buttons;
    ev.reserved = 0;
    ev.x = g_x;
    ev.y = g_y;
    ev.dx = dx;
    ev.dy = dy;
    event_head = next;
}

// Polls the i8042 status port until bit is (want ? set : clear).
bool wait_flag(uint8_t bit, bool want) {
    for (int i = 0; i < 100000; ++i) {
        if (((io::inb(STATUS_PORT) & bit) != 0) == want) return true;
    }
    return false;
}

void clamp_position() {
    if (g_x < 0) g_x = 0;
    if (g_x > static_cast<int32_t>(fb::width()) - int32_t(CURSOR_W))
        g_x = static_cast<int32_t>(fb::width()) - int32_t(CURSOR_W);
    if (g_y < static_cast<int32_t>(fb::safe_first_row())) g_y = static_cast<int32_t>(fb::safe_first_row());
    if (g_y > static_cast<int32_t>(fb::height()) - int32_t(CURSOR_H))
        g_y = static_cast<int32_t>(fb::height()) - int32_t(CURSOR_H);
}

void copy_block(uint32_t x, uint32_t y, uint32_t out[CURSOR_W * CURSOR_H]) {
    for (uint32_t i = 0; i < CURSOR_W * CURSOR_H; ++i)
        out[i] = fb::read_pixel(x + i % CURSOR_W, y + i / CURSOR_W);
}

void put_block(uint32_t x, uint32_t y) {
    for (uint32_t i = 0; i < CURSOR_W * CURSOR_H; ++i)
        fb::put_pixel(x + i % CURSOR_W, y + i / CURSOR_W, old_px[i]);
}

void paint_glyph(uint32_t x, uint32_t y) {
    for (uint32_t row = 0; row < CURSOR_H; ++row) {
        const uint8_t bits = cursor_glyph[row];
        for (uint32_t col = 0; col < CURSOR_W; ++col)
            if (bits & (0x80u >> col)) fb::put_pixel(x + col, y + row, CURSOR_FG);
    }
}

// Timer context only. Moves the repaint from the old position to the new
// one: restore remembered pixels, remember the current ones, paint the
// glyph (if visible) at the new position. Each changed 6x6 area is flushed
// to the display from the back buffer.
void redraw_cursor() {
    if (!fb::ready()) return;
    if (have_old) {
        put_block(old_x, old_y);
        fb::present_rect(old_x, old_y, CURSOR_W, CURSOR_H);
        have_old = false;
    }
    if (g_visible) {
        copy_block(g_x, g_y, old_px);
        old_x = g_x;
        old_y = g_y;
        paint_glyph(g_x, g_y);
        fb::present_rect(g_x, g_y, CURSOR_W, CURSOR_H);
        have_old = true;
    }
}

}  // namespace

bool ready() { return g_ready; }
int32_t x() { return g_x; }
int32_t y() { return g_y; }
uint8_t  buttons() { return g_buttons; }
bool moved() { return g_moved; }
void mark_consumed() { g_moved = false; }

void set_cursor(bool visible) {
    if (visible == g_visible) return;
    g_visible = visible;
    g_dirty = true;   // the timer ISR performs all pixel writes
    if (!g_ready || !fb::ready()) return;
    if (visible && !have_old) {
        // (Re)paint at the current spot and remember the pixels that sit
        // under it so a later move/hide can restore them cleanly.
        copy_block(g_x, g_y, old_px);
        old_x = g_x;
        old_y = g_y;
        paint_glyph(g_x, g_y);
        fb::present_rect(g_x, g_y, CURSOR_W, CURSOR_H);
        have_old = true;
    } else if (!visible && have_old) {
        put_block(old_x, old_y);
        fb::present_rect(old_x, old_y, CURSOR_W, CURSOR_H);
        have_old = false;
    }
}

void mode_changed() {
    clamp_position();
    have_old = false;
    g_dirty = true;
}

bool poll_event(Event* out) {
    if (!out) return false;
    uint64_t flags;
    asm volatile("pushfq; pop %0; cli" : "=r"(flags) : : "memory");
    bool have = false;
    if (event_head != event_tail) {
        *out = event_queue[event_tail];
        event_tail = static_cast<uint8_t>((event_tail + 1) % EVENT_QUEUE_SIZE);
        have = true;
    }
    if (flags & (1ull << 9)) asm volatile("sti" : : : "memory");
    return have;
}

// Discards stale controller/device replies (e.g. the ACK left behind by
// keyboard::init()'s enable-scanning command) so they are not mistaken for
// the response to a mouse command.
void drain_output() {
    for (int i = 0; i < 8 && (io::inb(STATUS_PORT) & STATUS_OUTPUT_FULL) != 0; ++i)
        io::inb(DATA_PORT);
}

// Sends one byte to the auxiliary (mouse) device through the i8042 and
// waits for its ACK (0xFA). Returns false on timeout or a non-ACK reply.
bool mouse_command(uint8_t command) {
    drain_output();
    if (!wait_flag(STATUS_INPUT_FULL, false)) return false;
    io::outb(STATUS_PORT, CMD_WRITE_PORT2);
    if (!wait_flag(STATUS_INPUT_FULL, false)) return false;
    io::outb(DATA_PORT, command);
    if (!wait_flag(STATUS_OUTPUT_FULL, true)) return false;
    return io::inb(DATA_PORT) == MOUSE_ACK;
}

void init() {
    // Standard i8042 port 2 setup. Runs after keyboard::init(), and only
    // sets the port 2 bits in the controller config byte so keyboard IRQ1
    // and translation stay intact. Drain first: the keyboard may have left
    // a pending ACK in the output buffer.
    drain_output();
    if (wait_flag(STATUS_INPUT_FULL, false)) io::outb(STATUS_PORT, CMD_ENABLE_PORT2);

    if (wait_flag(STATUS_INPUT_FULL, false)) {
        io::outb(STATUS_PORT, CMD_READ_CONFIG);
        if (wait_flag(STATUS_OUTPUT_FULL, true)) {
            uint8_t config = io::inb(DATA_PORT);
            config |= CONFIG_PORT2_IRQ;
            config &= static_cast<uint8_t>(~CONFIG_PORT2_CLOCK_DISABLED);
            if (wait_flag(STATUS_INPUT_FULL, false)) {
                io::outb(STATUS_PORT, CMD_WRITE_CONFIG);
                if (wait_flag(STATUS_INPUT_FULL, false)) io::outb(DATA_PORT, config);
            }
        }
    }

    // Reset to defaults (stream mode, 1:1, 3-byte packets) and enable
    // data reporting so IRQ 12 delivers movement/button packets.
    mouse_command(MOUSE_SET_DEFAULTS);
    mouse_command(MOUSE_ENABLE_REPORTING);

    // Discard any stale bytes left in the output buffer.
    drain_output();

    g_x = 160;  // default pointer position (inside the safe fb area)
    g_y = 200;
    g_buttons = 0;
    g_ready = true;
    g_visible = true;
    g_dirty = true;
    event_head = 0;
    event_tail = 0;
    packet_index = 0;
}

void tick() {
    if (!g_ready || !g_dirty) return;
    // Keep the dirty flag until the framebuffer is online: init() runs
    // before fb::init(), so early ticks must not consume the flag.
    if (!fb::ready()) return;
    redraw_cursor();
    g_dirty = false;
}

void handle_packet(uint8_t b1, uint8_t b2, uint8_t b3) {
    const uint8_t previous_buttons = g_buttons;
    g_buttons = static_cast<uint8_t>(b1 & 0x07);

    // Bits 7 (Y overflow) and 6 (X overflow): the delta is unreliable, but
    // the button bits are still valid, so only the movement part is dropped.
    if ((b1 & 0xC0) == 0) {
        // 9-bit signed deltas: byte 1 carries the sign bits (bit 4 = X,
        // bit 5 = Y), bytes 2/3 carry the low 8 bits. PS/2 Y is positive
        // upward, but screen Y grows downward, so negate packet Y for both
        // the cursor position and the screen-space event delta.
        const int32_t dx = (b1 & 0x10) ? static_cast<int32_t>(b2) - 256 : static_cast<int32_t>(b2);
        const int32_t packet_dy = (b1 & 0x20) ? static_cast<int32_t>(b3) - 256 : static_cast<int32_t>(b3);
        const int32_t dy = -packet_dy;
        if (dx != 0 || dy != 0) {
            g_moved = true;
            g_x += dx;
            g_y += dy;
            clamp_position();
            enqueue_event(EVENT_MOVE, 0, dx, dy);
        }
    }

    const uint8_t changed = static_cast<uint8_t>(previous_buttons ^ g_buttons);
    for (uint8_t bit = BUTTON_LEFT; bit <= BUTTON_MIDDLE; bit = static_cast<uint8_t>(bit << 1)) {
        if (changed & bit) {
            enqueue_event((g_buttons & bit) ? EVENT_BUTTON_DOWN : EVENT_BUTTON_UP, bit, 0, 0);
        }
    }
    g_dirty = true;
}

void handle_irq() {
    // Drain up to one full packet from the controller; QEMU may present
    // either a whole packet at once or one byte per interrupt.
    for (int i = 0; i < 3; ++i) {
        if ((io::inb(STATUS_PORT) & STATUS_OUTPUT_FULL) == 0) break;
        const uint8_t byte = io::inb(DATA_PORT);
        if (packet_index == 0) {
            // First packet byte always has bit 3 set; resync if not.
            if ((byte & 0x08) == 0) continue;
            packet[0] = byte;
            packet_index = 1;
        } else {
            packet[packet_index++] = byte;
            if (packet_index == 3) {
                packet_index = 0;
                handle_packet(packet[0], packet[1], packet[2]);
            }
        }
    }
}

}  // namespace mouse
