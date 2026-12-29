#pragma once

#include "../include/stdint.hpp"

// Stage 12.1/14.1: linear framebuffer (VBE 1024x768x32, selected by stage 2).
// The frame is mapped into a kernel-only virtual window; user programs
// never get a pointer into it. Colors are 0x00RRGGBB (XRGB8888).
namespace fb {

// While the VGA text console is active, legacy VGA uses the first 256 KiB of
// VRAM: the 80x25 text buffer at the start and the eight 32 KiB font-bank
// slots (VGA planar plane 2) that QEMU/Bios use to render glyphs. That is the
// first 64 rows of the 4096-byte-pitch framebuffer; rows from SAFE_FIRST_ROW
// onward stay drawable until the GUI stages switch the display to VBE
// graphics mode (Stage 14.1, VBE DISPI ports 0x1CE/0x1CF), at which point
// the whole frame becomes usable.
constexpr uint32_t SAFE_FIRST_ROW = 64;

bool init();
bool ready();

// True when the full-frame back buffer is active; drawing then lands in the
// back buffer and only reaches the display through present()/present_rect().
// If its allocation failed, drawing falls back to direct hardware writes.
bool double_buffered();

// True while the display has been switched to VBE linear graphics mode.
bool graphics_mode();
// First row that may be drawn: 0 in graphics mode, SAFE_FIRST_ROW otherwise.
uint32_t safe_first_row();

// Switch the VGA text display to VBE 1024x768x32 graphics mode through the
// Bochs/QEMU VBE DISPI ports. On any failure the display stays in VGA text
// mode and the frame remains reserved above SAFE_FIRST_ROW.
bool enter_graphics_mode();

uint32_t width();
uint32_t height();
uintptr_t phys_addr();

void put_pixel(uint32_t x, uint32_t y, uint32_t color);
uint32_t read_pixel(uint32_t x, uint32_t y);
void fill_rect(uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint32_t color);
void draw_line(int32_t x0, int32_t y0, int32_t x1, int32_t y1, uint32_t color);
void draw_rect(uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint32_t color);
void draw_text(uint32_t x, uint32_t y, const char* text, uint32_t color);

// Copy the composited frame (or a clamped rectangle of it) to the display.
// Never touches rows below safe_first_row (legacy VGA text/font memory).
void present();
void present_rect(uint32_t x, uint32_t y, uint32_t w, uint32_t h);

bool self_test();
// Verifies that a drawing operation stays in the back buffer until present().
bool double_buffer_self_test();

}
