#pragma once

#include "../include/stdint.hpp"

// Stage 15: GUI toolkit widget layer over the window/mouse stack. Fixed
// pool of MAX_WIDGETS widgets (ids 1..MAX_WIDGETS, 0 = none) attached to
// windows. Coordinates are relative to the owning window's client area
// (inside the border, below the title bar).
namespace widget {

constexpr uint32_t MAX_WIDGETS = 16;
constexpr uint32_t TEXT_MAX = 24;

constexpr uint32_t TYPE_LABEL = 1;
constexpr uint32_t TYPE_BUTTON = 2;

// Fixed 48-byte creation spec (syscall ABI): window id, client-relative
// position, widget type, size and a NUL-terminated label (max 23 chars).
struct Spec {
    int32_t window_id;
    int32_t x;
    int32_t y;
    uint32_t type;
    uint32_t w;
    uint32_t h;
    char text[TEXT_MAX];
};
static_assert(sizeof(Spec) == 48, "widget::Spec layout is part of the ABI");

// Fixed 20-byte event record (syscall ABI), delivered by the event loop.
constexpr uint32_t EVENT_CLICK = 1;

struct Event {
    uint32_t type;
    int32_t widget_id;
    int32_t window_id;
    int32_t x;
    int32_t y;
};
static_assert(sizeof(Event) == 20, "widget::Event layout is part of the ABI");

// Create a widget; returns its id (1..MAX_WIDGETS) or -1 on failure.
int32_t create(int32_t window_id, int32_t x, int32_t y, uint32_t type,
               uint32_t w, uint32_t h, const char* text);
bool set_text(int32_t id, const char* text);
bool close(int32_t id);
void close_window(int32_t window_id);

// Draw all widgets belonging to window_id at the given client origin.
void draw(int32_t window_id, int32_t origin_x, int32_t origin_y,
          uint32_t text_color);

// Stage 15.2 event loop: drain mouse events, update button/pressed state
// and report the next completed button click when one occurs.
bool poll(Event* out);

}  // namespace widget
