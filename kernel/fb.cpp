#include "fb.hpp"
#include "fb_font.hpp"
#include "paging.hpp"

namespace fb {

namespace {

struct [[gnu::packed]] BootFbInfo {
    uint32_t magic;
    uint32_t phys;
    uint16_t width;
    uint16_t height;
    uint16_t pitch;
    uint8_t bpp;
    uint8_t ok;
    uint16_t mode;
};

constexpr uintptr_t BOOTFB_ADDR  = 0x8F00;
constexpr uint32_t  BOOTFB_MAGIC = 0x31424656u;        // 'VFB1'
constexpr uintptr_t FB_VIRT      = 0xFFFF800000000000ull;
constexpr uint32_t  BG_COLOR     = 0x00102040u;
// Stage 2 probes VBE without switching the display, so the VGA text console
// stays active and legacy VGA owns the first 256 KiB of VRAM (text buffer and
// font banks), colliding with framebuffer rows 0..63 (see SAFE_FIRST_ROW in
// fb.hpp). Rows from SAFE_FIRST_ROW..height-1 are safe until the GUI stages
// switch modes via the VBE DISPI ports.

bool g_ready = false;
uint8_t* g_base = nullptr;
uint32_t g_width = 0;
uint32_t g_height = 0;
uint32_t g_pitch = 0;

}  // namespace

bool ready() { return g_ready; }
uint32_t width() { return g_width; }
uint32_t height() { return g_height; }
uintptr_t phys_addr() {
    if (g_ready) return reinterpret_cast<const BootFbInfo*>(BOOTFB_ADDR)->phys;
    return 0;
}

void put_pixel(uint32_t x, uint32_t y, uint32_t color) {
    if (!g_ready || x >= g_width || y >= g_height) return;
    if (y < SAFE_FIRST_ROW) return;   // legacy VGA text/font memory lives in rows 0..63
    *reinterpret_cast<uint32_t*>(g_base + static_cast<uintptr_t>(y) * g_pitch + x * 4) = color;
}

uint32_t read_pixel(uint32_t x, uint32_t y) {
    if (!g_ready || x >= g_width || y >= g_height) return 0;
    return *reinterpret_cast<uint32_t*>(g_base + static_cast<uintptr_t>(y) * g_pitch + x * 4);
}

void fill_rect(uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint32_t color) {
    if (!g_ready) return;
    if (x >= g_width || y >= g_height) return;
    if (w > g_width - x) w = g_width - x;
    if (h > g_height - y) h = g_height - y;
    for (uint32_t row = 0; row < h; ++row) {
        uint32_t* line = reinterpret_cast<uint32_t*>(
            g_base + static_cast<uintptr_t>(y + row) * g_pitch + x * 4);
        for (uint32_t col = 0; col < w; ++col) line[col] = color;
    }
}

void draw_text(uint32_t x, uint32_t y, const char* text, uint32_t color) {
    if (!g_ready || !text) return;
    uint32_t cx = x;
    uint32_t cy = y;
    for (const char* p = text; *p; ++p) {
        uint8_t c = static_cast<uint8_t>(*p);
        if (c == '\n') {
            cx = x;
            cy += 8;
            continue;
        }
        if (c < 0x20 || c > 0x7E) c = '?';
        const uint8_t* glyph = FONT8X8[c - 0x20];
        for (uint32_t row = 0; row < 8; ++row) {
            const uint8_t bits = glyph[row];
            for (uint32_t col = 0; col < 8; ++col) {
                if (bits & (0x80u >> col)) put_pixel(cx + col, cy + row, color);
            }
        }
        cx += 8;
    }
}

bool self_test() {
    if (!g_ready) return false;
    const uint32_t c1 = 0x00A1B2C3u;
    const uint32_t c2 = 0x00FF8040u;
    const uint32_t first_row = SAFE_FIRST_ROW;
    const uint32_t last_row = g_height - 1;
    if (last_row <= first_row) return false;
    put_pixel(10, first_row + 1, c1);
    put_pixel(g_width - 1, last_row, c2);
    bool ok = read_pixel(10, first_row + 1) == c1 &&
              read_pixel(g_width - 1, last_row) == c2 &&
              read_pixel(g_width, 0) == 0 &&
              read_pixel(0, g_height) == 0;
    put_pixel(10, first_row + 1, BG_COLOR);
    put_pixel(g_width - 1, last_row, BG_COLOR);
    return ok;
}

bool init() {
    const BootFbInfo* info = reinterpret_cast<const BootFbInfo*>(BOOTFB_ADDR);
    if (info->magic != BOOTFB_MAGIC || info->ok == 0 || info->phys == 0) return false;
    if (info->bpp != 32 || info->width == 0 || info->height == 0) return false;
    if (info->pitch < static_cast<uint32_t>(info->width) * 4) return false;

    const uint32_t size = static_cast<uint32_t>(info->pitch) * info->height;
    const uint32_t pages = (size + 4095) / 4096;
    const uint64_t flags = paging::PAGE_PRESENT | paging::PAGE_WRITABLE | paging::PAGE_NX;
    for (uint32_t i = 0; i < pages; ++i) {
        if (!paging::map_page(FB_VIRT + static_cast<uintptr_t>(i) * 4096,
                              info->phys + static_cast<uintptr_t>(i) * 4096, flags)) {
            return false;
        }
    }

    g_base = reinterpret_cast<uint8_t*>(FB_VIRT);
    g_width = info->width;
    g_height = info->height;
    g_pitch = info->pitch;
    g_ready = true;

    if (g_height > SAFE_FIRST_ROW) {
        fill_rect(0, SAFE_FIRST_ROW, g_width, g_height - SAFE_FIRST_ROW, BG_COLOR);
    }
    if (!self_test()) {
        g_ready = false;
        return false;
    }
    draw_text(8, SAFE_FIRST_ROW, "VenomOS framebuffer 1024x768x32", 0x00FFFFFFu);
    draw_text(8, SAFE_FIRST_ROW + 16, "8x8 bitmap font ready", 0x00FFFF00u);
    return true;
}

}
