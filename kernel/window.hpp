#pragma once

#include "../include/stdint.hpp"

// Stage 14.4: window management (metadata only; drawing and Z-order come
// with the Stage 14.5 compositor). Fixed pool of MAX_WINDOWS windows with
// slots 1..MAX_WINDOWS (0 means no window). Positions are clamped so the
// whole window stays inside the framebuffer.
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

// Create a window; it becomes active. Returns its id, or -1 on failure
// (framebuffer not ready, zero/oversized geometry, or pool full).
int32_t create(int32_t x, int32_t y, uint32_t w, uint32_t h);
bool move(int32_t id, int32_t x, int32_t y);
bool close(int32_t id);
bool set_active(int32_t id);
int32_t active();  // 0 when no window exists
bool info(int32_t id, Info* out);

}  // namespace window
