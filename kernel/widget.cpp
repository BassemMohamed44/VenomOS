#include "widget.hpp"

#include "fb.hpp"
#include "mouse.hpp"
#include "window.hpp"

namespace widget {

namespace {

constexpr uint32_t BUTTON_BG = 0x003A6EA5u;
constexpr uint32_t BUTTON_PRESSED = 0x001B3A5Cu;
constexpr uint32_t BUTTON_BORDER = 0x00D0D7DEu;
constexpr uint32_t BUTTON_TEXT = 0x00FFFFFFu;
constexpr uint32_t MIN_SIZE = 8;

struct Slot {
    int32_t window_id;
    int32_t x;
    int32_t y;
    uint32_t type;
    uint32_t w;
    uint32_t h;
    uint8_t pressed;
    char text[TEXT_MAX];
};

// BSS, zero-initialized at boot.
Slot slots[MAX_WIDGETS];
int32_t g_pressed;  // widget id currently held down by the left button

bool valid(int32_t id) {
    return id >= 1 && id <= static_cast<int32_t>(MAX_WIDGETS) &&
           slots[id - 1].window_id != 0;
}

void copy_text(char* dst, const char* src) {
    uint32_t i = 0;
    if (src) {
        for (; i < TEXT_MAX - 1 && src[i] != '\0'; ++i) dst[i] = src[i];
    }
    dst[i] = '\0';
}

void draw_text_clipped(uint32_t x, uint32_t y, const char* src,
                       uint32_t max_w, uint32_t color) {
    char buf[TEXT_MAX];
    const uint32_t limit = max_w / 8;
    uint32_t i = 0;
    for (; i < limit && i < TEXT_MAX - 1 && src[i] != '\0'; ++i) buf[i] = src[i];
    if (i == 0) return;
    buf[i] = '\0';
    fb::draw_text(x, y, buf, color);
}

bool window_contains(int32_t id, int32_t px, int32_t py, window::Info* out) {
    if (!window::info(id, out)) return false;
    return px >= out->x && py >= out->y &&
           px < out->x + static_cast<int32_t>(out->w) &&
           py < out->y + static_cast<int32_t>(out->h);
}

int32_t topmost_window(int32_t px, int32_t py) {
    window::Info info = {};
    const int32_t active = window::active();
    if (active != 0 && window_contains(active, px, py, &info)) return active;
    for (int32_t id = static_cast<int32_t>(window::MAX_WINDOWS); id >= 1; --id) {
        if (id != active && window_contains(id, px, py, &info)) return id;
    }
    return 0;
}

int32_t button_at(int32_t window_id, int32_t px, int32_t py) {
    int32_t origin_x = 0;
    int32_t origin_y = 0;
    uint32_t client_w = 0;
    uint32_t client_h = 0;
    if (!window::client_rect(window_id, &origin_x, &origin_y,
                             &client_w, &client_h))
        return 0;
    if (px < origin_x || py < origin_y) return 0;
    const uint32_t lx = static_cast<uint32_t>(px - origin_x);
    const uint32_t ly = static_cast<uint32_t>(py - origin_y);
    if (lx >= client_w || ly >= client_h) return 0;
    for (int32_t id = static_cast<int32_t>(MAX_WIDGETS); id >= 1; --id) {
        const Slot& slot = slots[id - 1];
        if (slot.window_id != window_id || slot.type != TYPE_BUTTON) continue;
        if (lx >= static_cast<uint32_t>(slot.x) &&
            ly >= static_cast<uint32_t>(slot.y) &&
            lx < static_cast<uint32_t>(slot.x) + slot.w &&
            ly < static_cast<uint32_t>(slot.y) + slot.h)
            return id;
    }
    return 0;
}

void handle_down(int32_t px, int32_t py) {
    const int32_t win = topmost_window(px, py);
    if (g_pressed != 0) {
        slots[g_pressed - 1].pressed = 0;
        g_pressed = 0;
    }
    if (win != 0 && win != window::active()) window::set_active(win);
    const int32_t btn = (win != 0) ? button_at(win, px, py) : 0;
    if (btn != 0) {
        g_pressed = btn;
        slots[btn - 1].pressed = 1;
    }
    window::compose();
}

bool handle_up(int32_t px, int32_t py, Event* out) {
    if (g_pressed == 0) return false;
    const int32_t id = g_pressed;
    const int32_t win = slots[id - 1].window_id;
    slots[id - 1].pressed = 0;
    g_pressed = 0;
    const bool clicked = topmost_window(px, py) == win &&
                         button_at(win, px, py) == id;
    if (clicked) {
        out->type = EVENT_CLICK;
        out->widget_id = id;
        out->window_id = win;
        out->x = px;
        out->y = py;
    }
    window::compose();
    return clicked;
}

}  // namespace

int32_t create(int32_t window_id, int32_t x, int32_t y, uint32_t type,
               uint32_t w, uint32_t h, const char* text) {
    int32_t origin_x = 0;
    int32_t origin_y = 0;
    uint32_t client_w = 0;
    uint32_t client_h = 0;
    if (!window::client_rect(window_id, &origin_x, &origin_y,
                             &client_w, &client_h))
        return -1;
    if (type != TYPE_LABEL && type != TYPE_BUTTON) return -1;
    if (x < 0 || y < 0 || w < MIN_SIZE || h < MIN_SIZE) return -1;
    if (static_cast<uint32_t>(x) > client_w ||
        static_cast<uint32_t>(y) > client_h)
        return -1;
    if (w > client_w - static_cast<uint32_t>(x) ||
        h > client_h - static_cast<uint32_t>(y))
        return -1;

    for (uint32_t i = 0; i < MAX_WIDGETS; ++i) {
        if (slots[i].window_id != 0) continue;
        Slot& slot = slots[i];
        slot.window_id = window_id;
        slot.x = x;
        slot.y = y;
        slot.type = type;
        slot.w = w;
        slot.h = h;
        slot.pressed = 0;
        copy_text(slot.text, text);
        window::compose();
        return static_cast<int32_t>(i + 1);
    }
    return -1;
}

bool set_text(int32_t id, const char* text) {
    if (!valid(id) || !text) return false;
    copy_text(slots[id - 1].text, text);
    window::compose();
    return true;
}

bool close(int32_t id) {
    if (!valid(id)) return false;
    if (g_pressed == id) g_pressed = 0;
    slots[id - 1].window_id = 0;
    window::compose();
    return true;
}

void close_window(int32_t window_id) {
    for (uint32_t i = 0; i < MAX_WIDGETS; ++i) {
        if (slots[i].window_id != window_id) continue;
        if (g_pressed == static_cast<int32_t>(i + 1)) g_pressed = 0;
        slots[i].window_id = 0;
    }
}

void draw(int32_t window_id, int32_t origin_x, int32_t origin_y,
          uint32_t text_color) {
    for (uint32_t i = 0; i < MAX_WIDGETS; ++i) {
        const Slot& slot = slots[i];
        if (slot.window_id != window_id) continue;
        const uint32_t x = static_cast<uint32_t>(origin_x + slot.x);
        const uint32_t y = static_cast<uint32_t>(origin_y + slot.y);
        if (slot.type == TYPE_LABEL) {
            draw_text_clipped(x, y, slot.text, slot.w, text_color);
            continue;
        }
        fb::fill_rect(x, y, slot.w, slot.h,
                      slot.pressed ? BUTTON_PRESSED : BUTTON_BG);
        fb::draw_rect(x, y, slot.w, slot.h, BUTTON_BORDER);
        if (slot.w > 8) {
            draw_text_clipped(x + 4,
                              y + (slot.h - 8) / 2,
                              slot.text, slot.w - 8, BUTTON_TEXT);
        }
    }
}

bool poll(Event* out) {
    if (!out) return false;
    out->type = 0;
    mouse::Event event = {};
    while (mouse::poll_event(&event)) {
        if (event.type == mouse::EVENT_BUTTON_DOWN &&
            event.button == mouse::BUTTON_LEFT) {
            handle_down(event.x, event.y);
        } else if (event.type == mouse::EVENT_BUTTON_UP &&
                   event.button == mouse::BUTTON_LEFT) {
            if (handle_up(event.x, event.y, out)) return true;
        }
    }
    return false;
}

}  // namespace widget
