#include "window.hpp"

#include "fb.hpp"

namespace window {

namespace {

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
    return true;
}

bool close(int32_t id) {
    if (!valid(id)) return false;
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
    return true;
}

bool set_active(int32_t id) {
    if (!valid(id)) return false;
    g_active = id;
    return true;
}

int32_t active() { return g_active; }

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

}  // namespace window
