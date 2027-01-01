#pragma once

#include "../include/stdint.hpp"

// Stage 13: PS/2 mouse on the i8042 second (auxiliary) port, IRQ 12.
// Movement comes as signed 1:1 deltas in 3-byte packets; position is
// accumulated and clamped to the safe framebuffer area. The kernel renders a
// small cursor through the Stage 12 framebuffer and exposes position and
// button state to ring 3 via SYS_MOUSE_GET / SYS_MOUSE_CURSOR.
namespace mouse {

constexpr uint8_t BUTTON_LEFT   = 0x01;
constexpr uint8_t BUTTON_RIGHT  = 0x02;
constexpr uint8_t BUTTON_MIDDLE = 0x04;

// Event types delivered through the ring buffer (SYS_MOUSE_POLL).
constexpr uint8_t EVENT_MOVE        = 1;
constexpr uint8_t EVENT_BUTTON_DOWN = 2;
constexpr uint8_t EVENT_BUTTON_UP   = 3;

// Fixed 20-byte event layout (syscall ABI): type/button/buttons/reserved
// bytes followed by four signed 32-bit fields. x/y are screen coordinates;
// dx/dy are screen-space deltas (dx positive right, dy positive down).
struct Event {
    uint8_t type;
    uint8_t button;    // BUTTON_* for button events, 0 for EVENT_MOVE
    uint8_t buttons;   // live button mask after the event
    uint8_t reserved;
    int32_t x;
    int32_t y;
    int32_t dx;
    int32_t dy;
};
static_assert(sizeof(Event) == 20, "mouse::Event layout is part of the ABI");

void init();
bool ready();

// From IRQ 12 (timer-safe, no allocation).
void handle_irq();

// From the timer ISR: repaints the cursor when it moved.
void tick();

int32_t x();        // absolute cursor position, clamped to the screen
int32_t y();
uint8_t  buttons();  // live button state (bitmask of BUTTON_*)
bool     moved();    // true once movement has been received
void     mark_consumed();  // clear the moved flag

void set_cursor(bool visible);  // cursor hidden/visible (default visible)

// Dequeue the oldest movement/button event. Returns false when empty.
bool poll_event(Event* out);

// The framebuffer safe area or display mode changed: re-clamp the position
// and repaint (or forget) the saved background on the next timer tick.
void mode_changed();

}
