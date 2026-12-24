#include "syncobj.hpp"

#include "sync.hpp"
#include "task.hpp"

inline void* operator new(decltype(sizeof(0)), void* where) noexcept {
    return where;
}

namespace syncobj {

namespace {

constexpr int MAX_OBJECTS = 16;

struct Slot {
    alignas(8) uint8_t storage[64];
    uint16_t refs;
    uint8_t used;
    uint8_t kind;
};

static_assert(sizeof(sync::Mutex) <= sizeof(Slot::storage), "Mutex no longer fits in sync slot storage");
static_assert(sizeof(sync::Semaphore) <= sizeof(Slot::storage), "Semaphore no longer fits in sync slot storage");
static_assert(sizeof(sync::Condvar) <= sizeof(Slot::storage), "Condvar no longer fits in sync slot storage");
static_assert(sizeof(sync::RwLock) <= sizeof(Slot::storage), "RwLock no longer fits in sync slot storage");

Slot slots[MAX_OBJECTS] = {};

void destroy_slot(Slot& slot) {
    if (slot.kind == TYPE_MUTEX) {
        reinterpret_cast<sync::Mutex*>(slot.storage)->~Mutex();
    } else if (slot.kind == TYPE_SEMAPHORE) {
        reinterpret_cast<sync::Semaphore*>(slot.storage)->~Semaphore();
    } else if (slot.kind == TYPE_CONDVAR) {
        reinterpret_cast<sync::Condvar*>(slot.storage)->~Condvar();
    } else if (slot.kind == TYPE_RWLOCK) {
        reinterpret_cast<sync::RwLock*>(slot.storage)->~RwLock();
    }
    slot.used = 0;
    slot.refs = 0;
    slot.kind = 0;
}

bool resolve(task::Task* owner, uint64_t handle, uint8_t want_kind, Slot** out_slot) {
    if (owner == nullptr || handle >= static_cast<uint64_t>(HANDLE_COUNT)) return false;
    const uint32_t index = owner->sync_handles[handle];
    if (index == EMPTY_REF || index >= static_cast<uint32_t>(MAX_OBJECTS)) return false;
    Slot& slot = slots[index];
    if (!slot.used) return false;
    if (want_kind != 0 && slot.kind != want_kind) return false;
    *out_slot = &slot;
    return true;
}

}  // namespace

void init_handles(task::Task* owner) {
    if (owner == nullptr) return;
    for (int i = 0; i < HANDLE_COUNT; ++i) owner->sync_handles[i] = EMPTY_REF;
}

void inherit(task::Task* parent, task::Task* child) {
    if (child == nullptr) return;
    const uint64_t flags = task::irq_save();
    for (int i = 0; i < HANDLE_COUNT; ++i) child->sync_handles[i] = EMPTY_REF;
    if (parent != nullptr) {
        for (int i = 0; i < HANDLE_COUNT; ++i) {
            const uint32_t index = parent->sync_handles[i];
            if (index == EMPTY_REF || index >= static_cast<uint32_t>(MAX_OBJECTS)) continue;
            if (!slots[index].used) continue;
            child->sync_handles[i] = index;
            ++slots[index].refs;
        }
    }
    task::irq_restore(flags);
}

int64_t create(task::Task* owner, uint64_t type, uint64_t initial) {
    if (owner == nullptr) return -1;
    if (type != TYPE_MUTEX && type != TYPE_SEMAPHORE &&
        type != TYPE_CONDVAR && type != TYPE_RWLOCK) return -1;
    if (type == TYPE_SEMAPHORE && initial > 1000000ull) return -1;

    const uint64_t flags = task::irq_save();
    int object_index = -1;
    for (int i = 0; i < MAX_OBJECTS; ++i) {
        if (!slots[i].used) {
            object_index = i;
            break;
        }
    }
    int handle_index = -1;
    for (int i = 0; i < HANDLE_COUNT; ++i) {
        if (owner->sync_handles[i] == EMPTY_REF) {
            handle_index = i;
            break;
        }
    }
    if (object_index < 0 || handle_index < 0) {
        task::irq_restore(flags);
        return -1;
    }

    Slot& slot = slots[object_index];
    slot.used = 1;
    slot.kind = static_cast<uint8_t>(type);
    slot.refs = 1;
    if (type == TYPE_MUTEX) {
        new (slot.storage) sync::Mutex();
    } else if (type == TYPE_SEMAPHORE) {
        new (slot.storage) sync::Semaphore(static_cast<int>(initial));
    } else if (type == TYPE_CONDVAR) {
        new (slot.storage) sync::Condvar();
    } else {
        new (slot.storage) sync::RwLock();
    }
    owner->sync_handles[handle_index] = static_cast<uint32_t>(object_index);
    task::irq_restore(flags);
    return handle_index;
}

int64_t lock(task::Task* owner, uint64_t handle, uint64_t timeout_ticks) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_MUTEX, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    sync::Mutex* mutex = reinterpret_cast<sync::Mutex*>(slot->storage);
    bool acquired = false;
    if (timeout_ticks == NO_WAIT) {
        acquired = mutex->try_lock();
    } else if (timeout_ticks == WAIT_FOREVER) {
        mutex->lock();
        acquired = true;
    } else {
        acquired = mutex->lock_timeout(timeout_ticks);
    }
    return acquired ? 1 : 0;
}

int64_t unlock(task::Task* owner, uint64_t handle) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_MUTEX, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    sync::Mutex* mutex = reinterpret_cast<sync::Mutex*>(slot->storage);
    if (mutex->owner != owner->pid) return -1;
    mutex->unlock();
    return 0;
}

int64_t take(task::Task* owner, uint64_t handle, uint64_t timeout_ticks) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_SEMAPHORE, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    sync::Semaphore* semaphore = reinterpret_cast<sync::Semaphore*>(slot->storage);
    bool acquired = false;
    if (timeout_ticks == NO_WAIT) {
        acquired = semaphore->try_take();
    } else if (timeout_ticks == WAIT_FOREVER) {
        semaphore->take();
        acquired = true;
    } else {
        acquired = semaphore->take_timeout(timeout_ticks);
    }
    return acquired ? 1 : 0;
}

int64_t release(task::Task* owner, uint64_t handle) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_SEMAPHORE, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    reinterpret_cast<sync::Semaphore*>(slot->storage)->release();
    return 0;
}

int64_t wait(task::Task* owner, uint64_t cond_handle, uint64_t mutex_handle,
             uint64_t timeout_ticks) {
    if (owner == nullptr) return -1;
    Slot* cond_slot = nullptr;
    Slot* mutex_slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, cond_handle, TYPE_CONDVAR, &cond_slot) &&
                    resolve(owner, mutex_handle, TYPE_MUTEX, &mutex_slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    sync::Mutex* mutex = reinterpret_cast<sync::Mutex*>(mutex_slot->storage);
    if (mutex->owner != owner->pid) return -1;
    sync::Condvar* cond = reinterpret_cast<sync::Condvar*>(cond_slot->storage);
    return cond->wait(*mutex, timeout_ticks) ? 1 : 0;
}

int64_t signal(task::Task* owner, uint64_t handle) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_CONDVAR, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    reinterpret_cast<sync::Condvar*>(slot->storage)->signal();
    return 0;
}

int64_t broadcast(task::Task* owner, uint64_t handle) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_CONDVAR, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    reinterpret_cast<sync::Condvar*>(slot->storage)->broadcast();
    return 0;
}

int64_t read_lock(task::Task* owner, uint64_t handle, uint64_t timeout_ticks) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_RWLOCK, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    sync::RwLock* rw = reinterpret_cast<sync::RwLock*>(slot->storage);
    if (rw->writer == owner->pid) return -1;
    const bool acquired = (timeout_ticks == NO_WAIT)
            ? rw->read_try_lock()
            : rw->read_lock_timeout(timeout_ticks);
    return acquired ? 1 : 0;
}

int64_t write_lock(task::Task* owner, uint64_t handle, uint64_t timeout_ticks) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_RWLOCK, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    sync::RwLock* rw = reinterpret_cast<sync::RwLock*>(slot->storage);
    if (rw->holds_read(owner->pid)) return -1;
    const bool acquired = (timeout_ticks == NO_WAIT)
            ? rw->write_try_lock()
            : rw->write_lock_timeout(timeout_ticks);
    return acquired ? 1 : 0;
}

int64_t read_unlock(task::Task* owner, uint64_t handle) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_RWLOCK, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    return reinterpret_cast<sync::RwLock*>(slot->storage)->read_unlock() ? 0 : -1;
}

int64_t write_unlock(task::Task* owner, uint64_t handle) {
    Slot* slot = nullptr;
    const uint64_t flags = task::irq_save();
    const bool ok = resolve(owner, handle, TYPE_RWLOCK, &slot);
    task::irq_restore(flags);
    if (!ok) return -1;

    return reinterpret_cast<sync::RwLock*>(slot->storage)->write_unlock() ? 0 : -1;
}

int64_t close(task::Task* owner, uint64_t handle) {
    if (owner == nullptr || handle >= static_cast<uint64_t>(HANDLE_COUNT)) return -1;
    const uint64_t flags = task::irq_save();
    const uint32_t index = owner->sync_handles[handle];
    if (index == EMPTY_REF || index >= static_cast<uint32_t>(MAX_OBJECTS) || !slots[index].used) {
        task::irq_restore(flags);
        return -1;
    }
    owner->sync_handles[handle] = EMPTY_REF;
    Slot& slot = slots[index];
    --slot.refs;
    if (slot.refs == 0) destroy_slot(slot);
    task::irq_restore(flags);
    return 0;
}

void task_exited(task::Task* dead) {
    if (dead == nullptr) return;
    const uint64_t flags = task::irq_save();
    for (int i = 0; i < HANDLE_COUNT; ++i) {
        const uint32_t index = dead->sync_handles[i];
        dead->sync_handles[i] = EMPTY_REF;
        if (index == EMPTY_REF || index >= static_cast<uint32_t>(MAX_OBJECTS)) continue;
        if (!slots[index].used) continue;
        --slots[index].refs;
        if (slots[index].refs == 0) destroy_slot(slots[index]);
    }
    task::irq_restore(flags);
}

}
