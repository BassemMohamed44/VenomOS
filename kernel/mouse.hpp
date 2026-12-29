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

// The framebuffer safe area or display mode changed: re-clamp the position
// and repaint (or forget) the saved background on the next timer tick.
void mode_changed();

}
