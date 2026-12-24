#pragma once

#include "../include/stddef.hpp"

namespace keyboard
{
    constexpr char KeyUp = 0x11;
    constexpr char KeyDown = 0x12;
    constexpr char KeyLeft = 0x13;
    constexpr char KeyRight = 0x14;

    void init();
    bool available();
    char read_char();
    void poll();
    void handle_irq();

    // Blocks the calling task until keyboard input is available, then
    // consumes up to `max` buffered characters into `out` and returns how
    // many were read. While blocked, shell input consumption is suspended
    // so keystrokes are not stolen from the reader.
    size_t read_blocking(char* out, size_t max);

    // Non-blocking read for the kernel shell: returns false (and consumes
    // nothing) while any task is reading blocked input.
    bool read_for_shell(char* out);
}
