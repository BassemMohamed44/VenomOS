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
// Stage 17.3 title-bar close button palette (matches widget buttons).
constexpr uint32_t CLOSE_BG = 0x003A6EA5u;
constexpr uint32_t CLOSE_PRESSED = 0x001B3A5Cu;
constexpr uint32_t CLOSE_BORDER = 0x00D0D7DEu;
constexpr uint32_t CLOSE_TEXT = 0x00FFFFFFu;
constexpr int32_t CLOSE_SIZE = 12;
constexpr int32_t CLOSE_MARGIN = 3;

struct Slot {
    int32_t x;
    int32_t y;
    uint32_t w;
    uint32_t h;
    uint32_t flags;
};

// BSS, zero-initialized at boot.
Slot slots[MAX_WINDOWS];
int32_t g_active;

// Stage 17.3 interactive title-bar state (shared by every GUI task through
// the kernel event pump).
enum ChromeMode : uint32_t {
    CHROME_NONE = 0,
    CHROME_DRAG = 1,
    CHROME_CLOSE = 2,
};
struct ChromeState {
    uint32_t mode;
    int32_t window;
    int32_t off_x;
    int32_t off_y;
};
ChromeState g_chrome;

bool valid(int32_t id) {
    return id >= 1 && id <= static_cast<int32_t>(MAX_WINDOWS) && slots[id - 1].w != 0;
}

bool contains(const Slot& slot, int32_t px, int32_t py) {
    return px >= slot.x && py >= slot.y &&
           px < slot.x + static_cast<int32_t>(slot.w) &&
           py < slot.y + static_cast<int32_t>(slot.h);
}

// Title-bar strip of a window (inside the 1px border, clipped to 16px).
bool title_rect(const Slot& slot, int32_t& tx, int32_t& ty,
                uint32_t& tw, uint32_t& th) {
    if (slot.w < 2 || slot.h < 2) return false;
    th = slot.h - 2;
    if (th > TITLE_HEIGHT) th = TITLE_HEIGHT;
    if (th == 0) return false;
    tx = slot.x + 1;
    ty = slot.y + 1;
    tw = slot.w - 2;
    return true;
}

// Close-button rectangle (12x12) at the right end of the title bar, or
// false for fixed windows and windows too small to show it.
bool close_rect(const Slot& slot, int32_t& bx, int32_t& by) {
    if (slot.flags & FLAG_FIXED) return false;
    int32_t tx = 0, ty = 0;
    uint32_t tw = 0, th = 0;
    if (!title_rect(slot, tx, ty, tw, th)) return false;
    if (th < CLOSE_SIZE || tw < static_cast<uint32_t>(CLOSE_SIZE + 2)) return false;
    bx = tx + static_cast<int32_t>(tw) - CLOSE_MARGIN - CLOSE_SIZE;
    by = ty + static_cast<int32_t>(th - CLOSE_SIZE) / 2;
    return true;
}

int32_t topmost_id(int32_t px, int32_t py) {
    if (valid(g_active) && contains(slots[g_active - 1], px, py)) return g_active;
    for (int32_t id = static_cast<int32_t>(MAX_WINDOWS); id >= 1; --id) {
        if (id != g_active && valid(id) && contains(slots[id - 1], px, py))
            return id;
    }
    return 0;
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

    // Stage 17.3: close button at the right end of the title bar.
    int32_t bx = 0, by = 0;
    if (close_rect(slot, bx, by)) {
        const bool pressed =
            g_chrome.mode == CHROME_CLOSE && g_chrome.window == id;
        const uint32_t bxu = static_cast<uint32_t>(bx);
        const uint32_t byu = static_cast<uint32_t>(by);
        fb::fill_rect(bxu, byu, static_cast<uint32_t>(CLOSE_SIZE),
                      static_cast<uint32_t>(CLOSE_SIZE),
                      pressed ? CLOSE_PRESSED : CLOSE_BG);
        fb::draw_rect(bxu, byu, static_cast<uint32_t>(CLOSE_SIZE),
                      static_cast<uint32_t>(CLOSE_SIZE), CLOSE_BORDER);
        fb::draw_text(bxu + 2, byu + 2, "X", CLOSE_TEXT);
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
        slot.flags = 0;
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
    if (g_chrome.window == id) {
        g_chrome.mode = CHROME_NONE;
        g_chrome.window = 0;
    }
    widget::close_window(id);
    slots[id - 1].w = 0;
    slots[id - 1].flags = 0;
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

bool set_flags(int32_t id, uint32_t flags) {
    if (!valid(id)) return false;
    slots[id - 1].flags = flags;
    compose();
    return true;
}

int32_t topmost(int32_t px, int32_t py) { return topmost_id(px, py); }

bool chrome_down(int32_t px, int32_t py) {
    const int32_t id = topmost_id(px, py);
    if (id == 0) return false;
    Slot& slot = slots[id - 1];
    int32_t bx = 0, by = 0;
    if (close_rect(slot, bx, by) &&
        px >= bx && py >= by && px < bx + CLOSE_SIZE && py < by + CLOSE_SIZE) {
        g_chrome.mode = CHROME_CLOSE;
        g_chrome.window = id;
        if (g_active != id) set_active(id);
        else compose();
        return true;
    }
    int32_t tx = 0, ty = 0;
    uint32_t tw = 0, th = 0;
    if (!title_rect(slot, tx, ty, tw, th) ||
        px < tx || py < ty ||
        px >= tx + static_cast<int32_t>(tw) ||
        py >= ty + static_cast<int32_t>(th))
        return false;  // client area: normal widget handling
    if (g_active != id) set_active(id);
    if ((slot.flags & FLAG_FIXED) == 0) {
        g_chrome.mode = CHROME_DRAG;
        g_chrome.window = id;
        g_chrome.off_x = px - slot.x;
        g_chrome.off_y = py - slot.y;
    }
    return true;
}

bool chrome_move(int32_t px, int32_t py, bool left_down) {
    if (g_chrome.mode == CHROME_NONE) return false;
    if (!left_down) {
        // The button-up event was lost; stop the interaction safely.
        const uint32_t mode = g_chrome.mode;
        const int32_t id = g_chrome.window;
        g_chrome.mode = CHROME_NONE;
        g_chrome.window = 0;
        if (mode == CHROME_CLOSE && valid(id)) compose();
        return false;
    }
    if (g_chrome.mode == CHROME_DRAG) {
        if (valid(g_chrome.window)) {
            move(g_chrome.window, px - g_chrome.off_x, py - g_chrome.off_y);
        }
        return true;
    }
    // Close button armed: swallow motion until release.
    return true;
}

bool chrome_up(int32_t px, int32_t py) {
    if (g_chrome.mode == CHROME_NONE) return false;
    const uint32_t mode = g_chrome.mode;
    const int32_t id = g_chrome.window;
    g_chrome.mode = CHROME_NONE;
    g_chrome.window = 0;
    if (mode == CHROME_CLOSE) {
        int32_t bx = 0, by = 0;
        const bool over_close =
            valid(id) && close_rect(slots[id - 1], bx, by) &&
            px >= bx && py >= by &&
            px < bx + CLOSE_SIZE && py < by + CLOSE_SIZE;
        if (over_close) close(id);
        else compose();
    }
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
