#pragma once

#include "../include/stdint.hpp"
#include "../include/stddef.hpp"
#include "fs.hpp"

namespace task {
struct Task;
}

namespace fd {

constexpr int COUNT = 8;
constexpr uint8_t TYPE_NONE = 0;
constexpr uint8_t TYPE_CONSOLE_IN = 1;
constexpr uint8_t TYPE_CONSOLE_OUT = 2;
constexpr uint8_t TYPE_FILE = 3;

struct Entry {
    char path[fs::MAX_FILENAME];
    uint32_t offset;
    uint8_t type;
};

// Installs the standard descriptors: 0 = console input, 1/2 = console output.
// File descriptors are not inherited across SYS_SPAWN.
void init(task::Task* owner);

// Opens an existing file read-only in the lowest free descriptor >= 3, or -1.
int64_t open(task::Task* owner, const char* path);

// Closes a file descriptor opened by open(), or -1 (std descriptors stay open).
int64_t close(task::Task* owner, uint64_t descriptor);

// Reads from a descriptor: console input blocks for keyboard data, files read
// sequentially from the descriptor's offset. Returns bytes read or -1.
int64_t read(task::Task* owner, uint64_t descriptor, void* out, size_t max);

}
