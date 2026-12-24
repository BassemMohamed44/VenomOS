#include "fd.hpp"

#include "keyboard.hpp"
#include "task.hpp"

namespace fd {

namespace {

Entry* entry_for(task::Task* owner, uint64_t descriptor) {
    if (owner == nullptr || descriptor >= static_cast<uint64_t>(COUNT)) return nullptr;
    return &owner->fds[descriptor];
}

}

void init(task::Task* owner) {
    if (owner == nullptr) return;
    for (int i = 0; i < COUNT; ++i) {
        owner->fds[i].path[0] = '\0';
        owner->fds[i].offset = 0;
        owner->fds[i].type = TYPE_NONE;
    }
    owner->fds[0].type = TYPE_CONSOLE_IN;
    owner->fds[1].type = TYPE_CONSOLE_OUT;
    owner->fds[2].type = TYPE_CONSOLE_OUT;
}

int64_t open(task::Task* owner, const char* path) {
    if (owner == nullptr || path == nullptr) return -1;
    size_t length = 0;
    while (path[length] != '\0') {
        if (length + 1 >= fs::MAX_FILENAME) return -1;
        ++length;
    }
    if (length == 0 || !fs::exists(path)) return -1;

    for (int i = 3; i < COUNT; ++i) {
        Entry& entry = owner->fds[i];
        if (entry.type == TYPE_NONE) {
            for (size_t c = 0; c <= length; ++c) entry.path[c] = path[c];
            entry.offset = 0;
            entry.type = TYPE_FILE;
            return i;
        }
    }
    return -1;
}

int64_t close(task::Task* owner, uint64_t descriptor) {
    Entry* entry = entry_for(owner, descriptor);
    if (entry == nullptr || descriptor < 3 || entry->type == TYPE_NONE) return -1;
    entry->path[0] = '\0';
    entry->offset = 0;
    entry->type = TYPE_NONE;
    return 0;
}

int64_t read(task::Task* owner, uint64_t descriptor, void* out, size_t max) {
    Entry* entry = entry_for(owner, descriptor);
    if (entry == nullptr || entry->type == TYPE_NONE || entry->type == TYPE_CONSOLE_OUT) return -1;
    if (entry->type == TYPE_CONSOLE_IN) {
        return static_cast<int64_t>(keyboard::read_blocking(reinterpret_cast<char*>(out), max));
    }

    size_t got = 0;
    if (!fs::read_at(entry->path, entry->offset, out, max, &got)) return -1;
    entry->offset += static_cast<uint32_t>(got);
    return static_cast<int64_t>(got);
}

}
