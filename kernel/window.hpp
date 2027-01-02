#pragma once

#include "../include/stdint.hpp"

// Stage 14.4/14.5: window management and compositor. Fixed pool of
// MAX_WINDOWS windows with slots 1..MAX_WINDOWS (0 means no window).
// Positions are clamped so the whole window stays inside the framebuffer.
// Windows are metadata only until the compositor draws them in graphics mode.
namespace window {

constexpr uint32_t MAX_WINDOWS = 8;

// Fixed 24-byte layout (syscall ABI): id, x, y followed by w, h and the
// active flag (1 for the active window, 0 otherwise).
struct Info {
    int32_t id;
    int32_t x;
    int32_t y;
    uint32_t w;
    uint32_t h;
    uint32_t active;
};
static_assert(sizeof(Info) == 24, "window::Info layout is part of the ABI");

// Stage 17.3 window flags (syscall 45 win_set_flags): a fixed window (the
// shell's taskbar) has no title-bar drag and no close button.
constexpr uint32_t FLAG_FIXED = 1;

// Create a window; it becomes active. Returns its id, or -1 on failure
// (framebuffer not ready, zero/oversized geometry, or pool full).
int32_t create(int32_t x, int32_t y, uint32_t w, uint32_t h);
bool move(int32_t id, int32_t x, int32_t y);
bool close(int32_t id);
bool set_active(int32_t id);
int32_t active();  // 0 when no window exists
bool info(int32_t id, Info* out);

// Stage 15: client-area rectangle (inside border, below title bar). Returns
// false for an unknown window or a window too small to have a client area.
bool client_rect(int32_t id, int32_t* x, int32_t* y, uint32_t* w, uint32_t* h);

// Stage 14.5 compositor: redraw the desktop and all windows into the
// framebuffer back buffer, then present it. No-op outside graphics mode.
// Inactive windows are drawn in ascending id order and the active window
// last (focus is top of the Z-order).
void compose();

// Stage 17.3: window flags (FLAG_FIXED disables title-bar drag and the
// close button). Returns false for an unknown window.
bool set_flags(int32_t id, uint32_t flags);

// Topmost window containing screen point (px, py): the active window first,
// otherwise the highest valid id. 0 when no window is hit.
int32_t topmost(int32_t px, int32_t py);

// Stage 17.3 interactive title-bar chrome, driven by the GUI event pump
// (widget::poll) from raw mouse events. chrome_down starts a title-bar drag
// or arms the close button, chrome_move drags the window, chrome_up ends the
// drag or closes the window when released on its close button. Each returns
// true when the event was consumed (so client-widget handling is skipped).
bool chrome_down(int32_t px, int32_t py);
bool chrome_move(int32_t px, int32_t py, bool left_down);
bool chrome_up(int32_t px, int32_t py);

}  // namespace window
