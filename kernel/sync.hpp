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

// Kernel read/write lock: concurrent readers or one recursive writer.
// Writer-preference: while a writer is active or queued, new readers wait;
// a task that already holds a read lock may take it recursively. Callers
// must not upgrade a read hold to a write lock (read_lock on the writer is
// a no-op); read_unlock/write_unlock return false if the caller does not
// hold the matching role.
struct RwLock {
    task::Pid writer;     // writer task (task::NO_PID when none)
    int   write_depth;    // recursive writer lock count
    int   readers;        // total active read holds
    void* reader_nodes;   // active per-task reader entries (pid + count)
    void* read_waiters;   // FIFO queued readers
    int   waiting_readers;
    void* write_waiters;  // FIFO queued writers
    int   waiting_writers;

    RwLock();
    ~RwLock();
    void read_lock();
    bool read_lock_timeout(uint64_t timeout_ticks);
    bool read_try_lock();
    bool read_unlock();
    bool holds_read(task::Pid pid) const;
    void write_lock();
    bool write_lock_timeout(uint64_t timeout_ticks);
    bool write_try_lock();
    bool write_unlock();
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
