#pragma once

#include "../include/stdint.hpp"
#include "../include/stddef.hpp"
#include "task.hpp"

namespace sync {

// Kernel mutex: FIFO waiters, recursive ownership (depth counter).
// lock() blocks the caller while the mutex is held by another task.
// unlock() lowers the depth; at zero it hands the mutex to the oldest
// waiter and wakes it, or marks it free when nobody waits.
// If the owner dies while holding it, task_exited() hands the mutex to
// the oldest waiter (no wedge). Both calls preserve the caller's
// interrupt flag state. Kernel code and the ring 3 sync handle layer
// (kernel/syncobj.*) both use these primitives.
struct Mutex {
    task::Pid owner;      // owning task (task::NO_PID when free)
    int   depth;          // recursive lock() depth while owned
    void* waiters;        // FIFO head (WaitNode*, nullptr when empty)
    int   waiting;        // queued nodes

    Mutex();
    ~Mutex();
    void lock();
    void unlock();
    bool try_lock();
    bool lock_timeout(uint64_t timeout_ticks);
};

// Kernel counting semaphore: banked permits plus a FIFO waiter queue.
// take() consumes a banked permit or blocks until release() hands one
// over; release() grants directly to the oldest waiter (not banked) or,
// with no waiters, increments count.
struct Semaphore {
    int   count;          // banked permits
    void* waiting;        // FIFO head (WaitNode*, nullptr when empty)
    int   waiters;        // queued nodes

    explicit Semaphore(int initial);
    ~Semaphore();
    void take();
    void release();
    bool try_take();
    bool take_timeout(uint64_t timeout_ticks);
};

// Kernel condition variable: FIFO waiter queue. wait() requires the caller
// to own `mutex`, releases every recursion level, blocks until signalled or
// timed out, then reacquires the same recursion depth before returning.
// timeout_ticks: ~0ull waits forever, 0 times out immediately, otherwise
// waits that many timer ticks. Returns true if signalled, false on timeout.
struct Condvar {
    void* waiters;        // FIFO head (WaitNode*, nullptr when empty)
    int   waiting;        // queued nodes

    Condvar();
    ~Condvar();
    bool wait(Mutex& mutex, uint64_t timeout_ticks);
    void signal();
    void broadcast();
};

// Hook called from task::exit_current() with interrupts disabled, after
// the dying task became Zombie/Dead and before the final reschedule:
// hands over mutexes owned by `dead` and drops its stale waiter nodes.
void task_exited(task::Task* dead);

// Boot / shell self-test: contended mutex counter, FIFO hand-off order,
// recursive depth, zero-count semaphore hand-off, dead-owner hand-off,
// try/timed waits, condition variable wait/signal/broadcast, and a
// heap-leak check. Returns true on PASS.
bool self_test();

}
