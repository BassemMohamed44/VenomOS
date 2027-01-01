#include "window.hpp"

#include "fb.hpp"
#include "mouse.hpp"
#include "widget.hpp"

namespace window {

namespace {

constexpr uint32_t DESKTOP_COLOR = 0x00102040u;
constexpr uint32_t ACTIVE_BODY = 0x001E3A5Fu;
constexpr uint32_t INACTIVE_BODY = 0x00151F2Eu;
constexpr uint32_t ACTIVE_TITLE = 0x002D6FB7u;
constexpr uint32_t INACTIVE_TITLE = 0x00343B48u;
constexpr uint32_t ACTIVE_BORDER = 0x00FFFFFFu;
constexpr uint32_t INACTIVE_BORDER = 0x007A8494u;
constexpr uint32_t ACTIVE_TEXT = 0x00FFFFFFu;
constexpr uint32_t INACTIVE_TEXT = 0x00C8D0DCu;
constexpr uint32_t TITLE_HEIGHT = 16;

struct Slot {
    int32_t x;
    int32_t y;
    uint32_t w;
    uint32_t h;
};

// BSS, zero-initialized at boot.
Slot slots[MAX_WINDOWS];
int32_t g_active;

bool valid(int32_t id) {
    return id >= 1 && id <= static_cast<int32_t>(MAX_WINDOWS) && slots[id - 1].w != 0;
}

void clamp_into(Slot& slot) {
    int32_t max_x = static_cast<int32_t>(fb::width()) - static_cast<int32_t>(slot.w);
    if (slot.x < 0) slot.x = 0;
    else if (slot.x > max_x) slot.x = max_x;
    int32_t max_y = static_cast<int32_t>(fb::height()) - static_cast<int32_t>(slot.h);
    if (slot.y < 0) slot.y = 0;
    else if (slot.y > max_y) slot.y = max_y;
}

bool slot_client_rect(const Slot& slot, int32_t& x, int32_t& y,
                      uint32_t& w, uint32_t& h) {
    if (slot.w < 2 || slot.h < 2) return false;
    uint32_t title_h = slot.h - 2;
    if (title_h > TITLE_HEIGHT) title_h = TITLE_HEIGHT;
    const uint32_t used_h = 2 + title_h;
    if (slot.h <= used_h) return false;
    w = slot.w - 2;
    h = slot.h - used_h;
    x = slot.x + 1;
    y = slot.y + 1 + static_cast<int32_t>(title_h);
    return w != 0 && h != 0;
}

void draw_window(int32_t id, const Slot& slot, bool is_active) {
    const uint32_t x = static_cast<uint32_t>(slot.x);
    const uint32_t y = static_cast<uint32_t>(slot.y);
    const uint32_t w = slot.w;
    const uint32_t h = slot.h;
    const uint32_t body = is_active ? ACTIVE_BODY : INACTIVE_BODY;
    const uint32_t title = is_active ? ACTIVE_TITLE : INACTIVE_TITLE;
    const uint32_t border = is_active ? ACTIVE_BORDER : INACTIVE_BORDER;
    const uint32_t text = is_active ? ACTIVE_TEXT : INACTIVE_TEXT;

    fb::fill_rect(x, y, w, h, body);
    if (w < 2 || h < 2) return;

    uint32_t title_h = h - 2;
    if (title_h > TITLE_HEIGHT) title_h = TITLE_HEIGHT;
    const uint32_t title_w = w - 2;
    fb::fill_rect(x + 1, y + 1, title_w, title_h, title);
    fb::fill_rect(x, y, w, 1, border);
    fb::fill_rect(x, y + h - 1, w, 1, border);
    fb::fill_rect(x, y + 1, 1, h - 2, border);
    fb::fill_rect(x + w - 1, y + 1, 1, h - 2, border);

    if (title_h >= 8 && title_w >= 72) {
        char label[9] = {'W', 'i', 'n', 'd', 'o', 'w', ' ',
                         static_cast<char>('0' + id), '\0'};
        fb::draw_text(x + 5, y + 1 + (title_h - 8) / 2, label, text);
    }

    int32_t client_x = 0;
    int32_t client_y = 0;
    uint32_t client_w = 0;
    uint32_t client_h = 0;
    if (slot_client_rect(slot, client_x, client_y, client_w, client_h))
        widget::draw(id, client_x, client_y, text);
}

}  // namespace

int32_t create(int32_t x, int32_t y, uint32_t w, uint32_t h) {
    if (!fb::ready() || w == 0 || h == 0 || w > fb::width() || h > fb::height())
        return -1;
    for (uint32_t i = 0; i < MAX_WINDOWS; ++i) {
        if (slots[i].w != 0) continue;
        Slot& slot = slots[i];
        slot.w = w;
        slot.h = h;
        slot.x = x;
        slot.y = y;
        clamp_into(slot);
        g_active = static_cast<int32_t>(i + 1);
        compose();
        return g_active;
    }
    return -1;
}

bool move(int32_t id, int32_t x, int32_t y) {
    if (!valid(id)) return false;
    Slot& slot = slots[id - 1];
    slot.x = x;
    slot.y = y;
    clamp_into(slot);
    compose();
    return true;
}

bool close(int32_t id) {
    if (!valid(id)) return false;
    widget::close_window(id);
    slots[id - 1].w = 0;
    if (g_active == id) {
        g_active = 0;
        for (int32_t i = static_cast<int32_t>(MAX_WINDOWS); i >= 1; --i) {
            if (slots[i - 1].w != 0) {
                g_active = i;
                break;
            }
        }
    }
    compose();
    return true;
}

bool set_active(int32_t id) {
    if (!valid(id)) return false;
    g_active = id;
    compose();
    return true;
}

int32_t active() { return g_active; }

bool client_rect(int32_t id, int32_t* x, int32_t* y, uint32_t* w, uint32_t* h) {
    if (!valid(id) || !x || !y || !w || !h) return false;
    return slot_client_rect(slots[id - 1], *x, *y, *w, *h);
}

bool info(int32_t id, Info* out) {
    if (!out || !valid(id)) return false;
    const Slot& slot = slots[id - 1];
    out->id = id;
    out->x = slot.x;
    out->y = slot.y;
    out->w = slot.w;
    out->h = slot.h;
    out->active = (g_active == id) ? 1u : 0u;
    return true;
}

void compose() {
    if (!fb::ready() || !fb::graphics_mode()) return;
    fb::fill_rect(0, 0, fb::width(), fb::height(), DESKTOP_COLOR);
    for (int32_t i = 1; i <= static_cast<int32_t>(MAX_WINDOWS); ++i) {
        if (i == g_active || !valid(i)) continue;
        draw_window(i, slots[i - 1], false);
    }
    if (valid(g_active)) draw_window(g_active, slots[g_active - 1], true);
    fb::present();
    if (mouse::ready()) mouse::mode_changed();
}

}  // namespace window
