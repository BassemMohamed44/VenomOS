#pragma once

#include "../include/stdint.hpp"

// Stage 12.1: linear framebuffer (VBE 1024x768x32, selected by stage 2).
// The frame is mapped into a kernel-only virtual window; user programs
// never get a pointer into it. Colors are 0x00RRGGBB (XRGB8888).
namespace fb {

// While the VGA text console is active, legacy VGA uses the first 256 KiB of
// VRAM: the 80x25 text buffer at the start and the eight 32 KiB font-bank
// slots (VGA planar plane 2) that QEMU/Bios use to render glyphs. That is the
// first 64 rows of the 4096-byte-pitch framebuffer; rows from SAFE_FIRST_ROW
// onward stay drawable until the GUI stages switch the display to VBE
// graphics mode, at which point the whole frame becomes usable.
constexpr uint32_t SAFE_FIRST_ROW = 64;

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
