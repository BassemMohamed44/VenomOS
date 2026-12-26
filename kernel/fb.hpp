#pragma once

#include "../include/stdint.hpp"

// Stage 12.1: linear framebuffer (VBE 1024x768x32, selected by stage 2).
// The frame is mapped into a kernel-only virtual window; user programs
// never get a pointer into it. Colors are 0x00RRGGBB (XRGB8888).
namespace fb {

// While the VGA text console is active, its 80x25 text cells occupy the first
// 8000 bytes of VRAM (QEMU stores each cell in a 32-bit word at 0xB8000), which
// spans the first two framebuffer rows. Rows below SAFE_FIRST_ROW stay reserved
// until the GUI stages switch the display to graphics mode.
constexpr uint32_t SAFE_FIRST_ROW = 2;

bool init();
bool ready();

uint32_t width();
uint32_t height();
uintptr_t phys_addr();

void put_pixel(uint32_t x, uint32_t y, uint32_t color);
uint32_t read_pixel(uint32_t x, uint32_t y);
void fill_rect(uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint32_t color);
void draw_text(uint32_t x, uint32_t y, const char* text, uint32_t color);

bool self_test();

}
