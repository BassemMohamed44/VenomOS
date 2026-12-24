#pragma once

#include "../include/stdint.hpp"
#include "../include/stddef.hpp"

namespace task {
struct Task;
}

namespace syncobj {

constexpr int HANDLE_COUNT = 8;
constexpr uint32_t EMPTY_REF = 0xFFFFFFFFu;

constexpr uint64_t TYPE_MUTEX = 1;
constexpr uint64_t TYPE_SEMAPHORE = 2;
constexpr uint64_t TYPE_CONDVAR = 3;
constexpr uint64_t TYPE_RWLOCK = 4;

// Timeout values accepted by lock() and take(): 0 tries immediately,
// ~0ull blocks until acquired, anything else waits that many timer ticks.
constexpr uint64_t NO_WAIT = 0;
constexpr uint64_t WAIT_FOREVER = ~0ull;

// Per-process sync handle tables (8 slots). A handle is the slot index;
// children inherit the parent's slots through SYS_SPAWN, sharing the
// underlying kernel object through a reference count.
void init_handles(task::Task* owner);
void inherit(task::Task* parent, task::Task* child);
void task_exited(task::Task* dead);

// Returns a handle index 0..7, or -1 on error.
int64_t create(task::Task* owner, uint64_t type, uint64_t initial);

// Lock/unlock a mutex. lock() returns 1 acquired, 0 busy/timed out, -1 error.
// unlock() returns 0 or -1.
int64_t lock(task::Task* owner, uint64_t handle, uint64_t timeout_ticks);
int64_t unlock(task::Task* owner, uint64_t handle);

// Take/release a semaphore. take() returns 1 acquired, 0 timed out, -1 error.
// release() returns 0 or -1.
int64_t take(task::Task* owner, uint64_t handle, uint64_t timeout_ticks);
int64_t release(task::Task* owner, uint64_t handle);

// Wait on a condition variable while the caller owns the mutex: returns 1
// signalled, 0 timed out, -1 error (bad handles or caller does not own it).
// signal()/broadcast() return 0 or -1.
int64_t wait(task::Task* owner, uint64_t cond_handle, uint64_t mutex_handle,
             uint64_t timeout_ticks);
int64_t signal(task::Task* owner, uint64_t handle);
int64_t broadcast(task::Task* owner, uint64_t handle);

// Read/write lock operations. read_lock/write_lock return 1 acquired
// (including recursive writer/reader acquisition), 0 timed out, -1 error.
// A writer cannot take a read lock and a reader cannot upgrade to writer
// (both return -1). read_unlock/write_unlock return 0 or -1.
int64_t read_lock(task::Task* owner, uint64_t handle, uint64_t timeout_ticks);
int64_t write_lock(task::Task* owner, uint64_t handle, uint64_t timeout_ticks);
int64_t read_unlock(task::Task* owner, uint64_t handle);
int64_t write_unlock(task::Task* owner, uint64_t handle);

// Closes the caller's handle slot; destroys the object when the last
// reference is gone. Returns 0 or -1.
int64_t close(task::Task* owner, uint64_t handle);

}
