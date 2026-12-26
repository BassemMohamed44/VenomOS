#pragma once

#include "../include/stdint.hpp"

namespace fb {

// 8x8 monochrome bitmap font for printable ASCII 0x20..0x7E.
// FONT8X8[ch - 0x20][row], bit 7 = leftmost pixel.
extern const uint8_t FONT8X8[95][8];

}
