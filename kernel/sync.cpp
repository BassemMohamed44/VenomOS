#include "sync.hpp"

#include "heap.hpp"
#include "interrupts.hpp"
#include "scheduler.hpp"

namespace sync {

namespace {

struct WaitNode {
    WaitNode* next;
    task::Pid pid;
    int count;            // active reader holds (reader entries only)
    bool granted;
};

constexpr int MAX_TRACKED = 32;
enum TrackedKind : uint8_t {
    TRACKED_MUTEX = 1,
    TRACKED_SEMAPHORE = 2,
    TRACKED_CONDVAR = 3,
    TRACKED_RWLOCK = 4,
};
struct Tracked {
    void* obj;
    uint8_t kind;
};
Tracked tracked[MAX_TRACKED] = {};
int tracked_count = 0;

void track(void* obj, uint8_t kind) {
    uint64_t f = task::irq_save();
    if (tracked_count < MAX_TRACKED) {
        tracked[tracked_count].obj = obj;
        tracked[tracked_count].kind = kind;
        ++tracked_count;
    }
    task::irq_restore(f);
}

void untrack(void* obj) {
    uint64_t f = task::irq_save();
    for (int i = 0; i < tracked_count; ++i) {
        if (tracked[i].obj == obj) {
            tracked[i] = tracked[tracked_count - 1];
            --tracked_count;
            break;
        }
    }
    task::irq_restore(f);
}

bool pid_alive(task::Pid pid) {
    task::Task* t = task::find_by_pid(pid);
    return t != nullptr && t->state != task::State::Dead && t->state != task::State::Zombie;
}

WaitNode* alloc_node(task::Pid pid) {
    WaitNode* n = static_cast<WaitNode*>(heap::kmalloc(sizeof(WaitNode)));
    if (n == nullptr) return nullptr;
    n->next = nullptr;
    n->pid = pid;
    n->count = 0;
    n->granted = false;
    return n;
}

void append_node(void** head, int* count, WaitNode* node) {
    node->next = nullptr;
    WaitNode* tail = static_cast<WaitNode*>(*head);
    if (tail == nullptr) {
        *head = node;
    } else {
        while (tail->next != nullptr) tail = tail->next;
        tail->next = node;
    }
    ++*count;
}

// Removes the oldest live waiter from the queue and returns its node
// (caller keeps it until the waiter consumes it); stale nodes of dead
// tasks are freed on the way.
WaitNode* pop_oldest(void** head, int* count) {
    while (*head != nullptr) {
        WaitNode* n = static_cast<WaitNode*>(*head);
        *head = n->next;
        --*count;
        if (pid_alive(n->pid)) return n;
        heap::kfree(n);
    }
    return nullptr;
}

void remove_node(void** head, int* count, WaitNode* node) {
    WaitNode** pp = reinterpret_cast<WaitNode**>(head);
    while (*pp != nullptr) {
        if (*pp == node) {
            *pp = node->next;
            --*count;
            return;
        }
        pp = &(*pp)->next;
    }
}

void drop_pid(void** head, int* count, task::Pid pid) {
    WaitNode** pp = reinterpret_cast<WaitNode**>(head);
    while (*pp != nullptr) {
        WaitNode* n = *pp;
        if (n->pid == pid) {
            *pp = n->next;
            --*count;
            heap::kfree(n);
        } else {
            pp = &n->next;
        }
    }
}

WaitNode* find_reader(void* head, task::Pid pid) {
    WaitNode* n = static_cast<WaitNode*>(head);
    while (n != nullptr) {
        if (n->pid == pid) return n;
        n = n->next;
    }
    return nullptr;
}

// Drops an active reader entry for `pid`, subtracting its recursion count.
bool drop_active_reader(RwLock& rw, task::Pid pid) {
    WaitNode** pp = reinterpret_cast<WaitNode**>(&rw.reader_nodes);
    while (*pp != nullptr) {
        WaitNode* n = *pp;
        if (n->pid == pid) {
            *pp = n->next;
            rw.readers -= n->count;
            heap::kfree(n);
            return true;
        }
        pp = &n->next;
    }
    return false;
}

// Grants eligible waiters (interrupts must be disabled). Writer-preference:
// a waiting writer gets the lock once readers drain before any new reader;
// otherwise all queued readers are admitted together.
void grant_rw_waiters(RwLock& rw) {
    if (rw.writer != task::NO_PID) return;
    if (rw.waiting_writers > 0) {
        if (rw.readers != 0) return;
        WaitNode* n = pop_oldest(&rw.write_waiters, &rw.waiting_writers);
        if (n != nullptr) {
            rw.writer = n->pid;
            rw.write_depth = 1;
            n->granted = true;
            task::unblock(n->pid);
        }
        return;
    }
    for (;;) {
        WaitNode* n = pop_oldest(&rw.read_waiters, &rw.waiting_readers);
        if (n == nullptr) return;
        n->next = static_cast<WaitNode*>(rw.reader_nodes);
        rw.reader_nodes = n;
        n->count = 1;
        ++rw.readers;
        n->granted = true;
        task::unblock(n->pid);
    }
}

}  // namespace

Mutex::Mutex() : owner(task::NO_PID), depth(0), waiters(nullptr), waiting(0) {
    track(this, TRACKED_MUTEX);
}

Mutex::~Mutex() {
    untrack(this);
}

void Mutex::lock() {
    task::Task* self = task::current();
    if (self == nullptr) return;

    uint64_t flags = task::irq_save();
    if (owner == self->pid) {
        ++depth;
        task::irq_restore(flags);
        return;
    }

    WaitNode* node = nullptr;
    for (;;) {
        if (node != nullptr && node->granted) {
            heap::kfree(node);
            task::irq_restore(flags);
            return;
        }

        task::Task* holder = task::find_by_pid(owner);
        bool free_now = (owner == task::NO_PID) || (holder == nullptr) ||
                        (holder->state == task::State::Dead) ||
                        (holder->state == task::State::Zombie);
        if (free_now) {
            if (node != nullptr) {
                remove_node(&waiters, &waiting, node);
                heap::kfree(node);
                node = nullptr;
            }
            owner = self->pid;
            depth = 1;
            task::irq_restore(flags);
            return;
        }

        if (node == nullptr) {
            node = alloc_node(self->pid);
            if (node == nullptr) {
                task::irq_restore(flags);
                scheduler::yield();
                flags = task::irq_save();
                continue;
            }
            append_node(&waiters, &waiting, node);
        }

        self->state = task::State::Blocked;
        task::irq_restore(flags);
        scheduler::reschedule();
        flags = task::irq_save();
    }
}

void Mutex::unlock() {
    task::Task* self = task::current();
    if (self == nullptr) return;

    uint64_t flags = task::irq_save();
    if (owner != self->pid) {
        task::irq_restore(flags);
        return;
    }
    if (depth > 1) {
        --depth;
        task::irq_restore(flags);
        return;
    }
    depth = 0;
    owner = task::NO_PID;

    WaitNode* node = pop_oldest(&waiters, &waiting);
    if (node != nullptr) {
        node->granted = true;
        owner = node->pid;
        depth = 1;
        task::irq_restore(flags);
        task::unblock(node->pid);
        return;
    }
    task::irq_restore(flags);
}

bool Mutex::try_lock() {
    task::Task* self = task::current();
    if (self == nullptr) return false;

    uint64_t flags = task::irq_save();
    if (owner == self->pid) {
        ++depth;
        task::irq_restore(flags);
        return true;
    }
    task::Task* holder = task::find_by_pid(owner);
    bool free_now = (owner == task::NO_PID) || (holder == nullptr) ||
                    (holder->state == task::State::Dead) ||
                    (holder->state == task::State::Zombie);
    if (free_now) {
        owner = self->pid;
        depth = 1;
        task::irq_restore(flags);
        return true;
    }
    task::irq_restore(flags);
    return false;
}

bool Mutex::lock_timeout(uint64_t timeout_ticks) {
    task::Task* self = task::current();
    if (self == nullptr) return false;
    if (timeout_ticks == 0) return try_lock();

    uint64_t flags = task::irq_save();
    if (owner == self->pid) {
        ++depth;
        task::irq_restore(flags);
        return true;
    }

    const uint64_t deadline = interrupts::ticks() + timeout_ticks;
    WaitNode* node = nullptr;
    for (;;) {
        if (node != nullptr && node->granted) {
            self->wait_deadline = 0;
            heap::kfree(node);
            task::irq_restore(flags);
            return true;
        }

        task::Task* holder = task::find_by_pid(owner);
        bool free_now = (owner == task::NO_PID) || (holder == nullptr) ||
                        (holder->state == task::State::Dead) ||
                        (holder->state == task::State::Zombie);
        if (free_now) {
            if (node != nullptr) {
                remove_node(&waiters, &waiting, node);
                heap::kfree(node);
            }
            owner = self->pid;
            depth = 1;
            self->wait_deadline = 0;
            task::irq_restore(flags);
            return true;
        }

        if (node == nullptr) {
            node = alloc_node(self->pid);
            if (node == nullptr) {
                task::irq_restore(flags);
                scheduler::yield();
                flags = task::irq_save();
                continue;
            }
            append_node(&waiters, &waiting, node);
        }

        if (interrupts::ticks() >= deadline) {
            remove_node(&waiters, &waiting, node);
            heap::kfree(node);
            self->wait_deadline = 0;
            task::irq_restore(flags);
            return false;
        }

        self->wait_deadline = deadline;
        self->state = task::State::Blocked;
        task::irq_restore(flags);
        scheduler::reschedule();
        flags = task::irq_save();
    }
}

Semaphore::Semaphore(int initial) : count(initial), waiting(nullptr), waiters(0) {
    track(this, TRACKED_SEMAPHORE);
}

Semaphore::~Semaphore() {
    untrack(this);
}

void Semaphore::take() {
    task::Task* self = task::current();
    if (self == nullptr) return;

    uint64_t flags = task::irq_save();
    WaitNode* node = nullptr;
    for (;;) {
        if (node != nullptr && node->granted) {
            heap::kfree(node);
            task::irq_restore(flags);
            return;
        }
        if (count > 0) {
            if (node != nullptr) {
                remove_node(&waiting, &waiters, node);
                heap::kfree(node);
                node = nullptr;
            }
            --count;
            task::irq_restore(flags);
            return;
        }
        if (node == nullptr) {
            node = alloc_node(self->pid);
            if (node == nullptr) {
                task::irq_restore(flags);
                scheduler::yield();
                flags = task::irq_save();
                continue;
            }
            append_node(&waiting, &waiters, node);
        }
        self->state = task::State::Blocked;
        task::irq_restore(flags);
        scheduler::reschedule();
        flags = task::irq_save();
    }
}

void Semaphore::release() {
    uint64_t flags = task::irq_save();
    WaitNode* node = pop_oldest(&waiting, &waiters);
    if (node != nullptr) {
        node->granted = true;
        task::irq_restore(flags);
        task::unblock(node->pid);
        return;
    }
    ++count;
    task::irq_restore(flags);
}

bool Semaphore::try_take() {
    uint64_t flags = task::irq_save();
    if (count > 0 && waiters == 0) {
        --count;
        task::irq_restore(flags);
        return true;
    }
    task::irq_restore(flags);
    return false;
}

bool Semaphore::take_timeout(uint64_t timeout_ticks) {
    task::Task* self = task::current();
    if (self == nullptr) return false;
    if (timeout_ticks == 0) return try_take();

    uint64_t flags = task::irq_save();
    const uint64_t deadline = interrupts::ticks() + timeout_ticks;
    WaitNode* node = nullptr;
    for (;;) {
        if (node != nullptr && node->granted) {
            self->wait_deadline = 0;
            heap::kfree(node);
            task::irq_restore(flags);
            return true;
        }
        if (count > 0) {
            if (node != nullptr) {
                remove_node(&waiting, &waiters, node);
                heap::kfree(node);
            }
            --count;
            self->wait_deadline = 0;
            task::irq_restore(flags);
            return true;
        }
        if (node == nullptr) {
            node = alloc_node(self->pid);
            if (node == nullptr) {
                task::irq_restore(flags);
                scheduler::yield();
                flags = task::irq_save();
                continue;
            }
            append_node(&waiting, &waiters, node);
        }
        if (interrupts::ticks() >= deadline) {
            remove_node(&waiting, &waiters, node);
            heap::kfree(node);
            self->wait_deadline = 0;
            task::irq_restore(flags);
            return false;
        }
        self->wait_deadline = deadline;
        self->state = task::State::Blocked;
        task::irq_restore(flags);
        scheduler::reschedule();
        flags = task::irq_save();
    }
}

Condvar::Condvar() : waiters(nullptr), waiting(0) {
    track(this, TRACKED_CONDVAR);
}

Condvar::~Condvar() {
    untrack(this);
}

bool Condvar::wait(Mutex& mutex, uint64_t timeout_ticks) {
    task::Task* self = task::current();
    if (self == nullptr) return false;

    uint64_t flags = task::irq_save();
    if (mutex.owner != self->pid || mutex.depth <= 0) {
        task::irq_restore(flags);
        return false;
    }

    WaitNode* node = alloc_node(self->pid);
    if (node == nullptr) {
        task::irq_restore(flags);
        return false;
    }
    append_node(&waiters, &waiting, node);

    const bool infinite = (timeout_ticks == ~0ull);
    const uint64_t deadline = infinite ? 0 : interrupts::ticks() + timeout_ticks;
    const int saved_depth = mutex.depth;
    for (int i = 0; i < saved_depth; ++i) mutex.unlock();

    bool woken = false;
    for (;;) {
        if (node->granted) {
            woken = true;
            break;
        }
        if (!infinite && interrupts::ticks() >= deadline) {
            remove_node(&waiters, &waiting, node);
            break;
        }
        if (!infinite) self->wait_deadline = deadline;
        self->state = task::State::Blocked;
        task::irq_restore(flags);
        scheduler::reschedule();
        flags = task::irq_save();
    }

    self->wait_deadline = 0;
    heap::kfree(node);
    task::irq_restore(flags);

    for (int i = 0; i < saved_depth; ++i) mutex.lock();
    return woken;
}

void Condvar::signal() {
    uint64_t flags = task::irq_save();
    WaitNode* node = pop_oldest(&waiters, &waiting);
    if (node != nullptr) {
        node->granted = true;
        task::irq_restore(flags);
        task::unblock(node->pid);
        return;
    }
    task::irq_restore(flags);
}

void Condvar::broadcast() {
    for (;;) {
        uint64_t flags = task::irq_save();
        WaitNode* node = pop_oldest(&waiters, &waiting);
        if (node == nullptr) {
            task::irq_restore(flags);
            return;
        }
        node->granted = true;
        task::irq_restore(flags);
        task::unblock(node->pid);
    }
}

RwLock::RwLock()
    : writer(task::NO_PID), write_depth(0), readers(0), reader_nodes(nullptr),
      read_waiters(nullptr), waiting_readers(0), write_waiters(nullptr), waiting_writers(0) {
    track(this, TRACKED_RWLOCK);
}

RwLock::~RwLock() {
    untrack(this);
}

bool RwLock::holds_read(task::Pid pid) const {
    uint64_t flags = task::irq_save();
    const bool found = find_reader(reader_nodes, pid) != nullptr;
    task::irq_restore(flags);
    return found;
}

bool RwLock::read_try_lock() {
    task::Task* self = task::current();
    if (self == nullptr) return false;
    uint64_t flags = task::irq_save();
    WaitNode* existing = find_reader(reader_nodes, self->pid);
    if (existing != nullptr) {
        ++existing->count;
        ++readers;
        task::irq_restore(flags);
        return true;
    }
    if (writer != task::NO_PID || waiting_writers > 0) {
        task::irq_restore(flags);
        return false;
    }
    WaitNode* node = alloc_node(self->pid);
    if (node == nullptr) {
        task::irq_restore(flags);
        return false;
    }
    node->count = 1;
    node->next = static_cast<WaitNode*>(reader_nodes);
    reader_nodes = node;
    ++readers;
    task::irq_restore(flags);
    return true;
}

bool RwLock::read_lock_timeout(uint64_t timeout_ticks) {
    if (timeout_ticks == 0) return read_try_lock();
    task::Task* self = task::current();
    if (self == nullptr) return false;
    const bool infinite = (timeout_ticks == ~0ull);
    const uint64_t deadline = infinite ? 0 : interrupts::ticks() + timeout_ticks;
    uint64_t flags = task::irq_save();
    WaitNode* existing = find_reader(reader_nodes, self->pid);
    if (existing != nullptr) {
        ++existing->count;
        ++readers;
        task::irq_restore(flags);
        return true;
    }
    if (writer == self->pid) {
        task::irq_restore(flags);
        return false;
    }
    if (writer == task::NO_PID && waiting_writers == 0) {
        WaitNode* node = alloc_node(self->pid);
        if (node == nullptr) {
            task::irq_restore(flags);
            return false;
        }
        node->count = 1;
        node->next = static_cast<WaitNode*>(reader_nodes);
        reader_nodes = node;
        ++readers;
        task::irq_restore(flags);
        return true;
    }
    WaitNode* node = alloc_node(self->pid);
    if (node == nullptr) {
        task::irq_restore(flags);
        return false;
    }
    append_node(&read_waiters, &waiting_readers, node);
    for (;;) {
        if (node->granted) {
            self->wait_deadline = 0;
            task::irq_restore(flags);
            return true;
        }
        if (!infinite && interrupts::ticks() >= deadline) {
            remove_node(&read_waiters, &waiting_readers, node);
            heap::kfree(node);
            self->wait_deadline = 0;
            task::irq_restore(flags);
            return false;
        }
        self->wait_deadline = infinite ? 0 : deadline;
        self->state = task::State::Blocked;
        task::irq_restore(flags);
        scheduler::reschedule();
        flags = task::irq_save();
    }
}

void RwLock::read_lock() {
    read_lock_timeout(~0ull);
}

bool RwLock::read_unlock() {
    task::Task* self = task::current();
    if (self == nullptr) return false;
    uint64_t flags = task::irq_save();
    WaitNode** pp = reinterpret_cast<WaitNode**>(&reader_nodes);
    while (*pp != nullptr) {
        WaitNode* node = *pp;
        if (node->pid == self->pid) {
            --node->count;
            --readers;
            if (node->count == 0) {
                *pp = node->next;
                heap::kfree(node);
            }
            if (readers == 0 && writer == task::NO_PID) grant_rw_waiters(*this);
            task::irq_restore(flags);
            return true;
        }
        pp = &node->next;
    }
    task::irq_restore(flags);
    return false;
}

bool RwLock::write_try_lock() {
    task::Task* self = task::current();
    if (self == nullptr) return false;
    uint64_t flags = task::irq_save();
    if (writer == self->pid) {
        ++write_depth;
        task::irq_restore(flags);
        return true;
    }
    if (writer == task::NO_PID && readers == 0 && waiting_writers == 0) {
        writer = self->pid;
        write_depth = 1;
        task::irq_restore(flags);
        return true;
    }
    task::irq_restore(flags);
    return false;
}

bool RwLock::write_lock_timeout(uint64_t timeout_ticks) {
    if (timeout_ticks == 0) return write_try_lock();
    task::Task* self = task::current();
    if (self == nullptr) return false;
    const bool infinite = (timeout_ticks == ~0ull);
    const uint64_t deadline = infinite ? 0 : interrupts::ticks() + timeout_ticks;
    WaitNode* node = nullptr;
    uint64_t flags = task::irq_save();
    for (;;) {
        if (node != nullptr && node->granted) {
            self->wait_deadline = 0;
            heap::kfree(node);
            task::irq_restore(flags);
            return true;
        }
        if (writer == self->pid) {
            ++write_depth;
            task::irq_restore(flags);
            return true;
        }
        if (node == nullptr && writer == task::NO_PID && readers == 0 && waiting_writers == 0) {
            writer = self->pid;
            write_depth = 1;
            task::irq_restore(flags);
            return true;
        }
        if (node == nullptr) {
            node = alloc_node(self->pid);
            if (node == nullptr) {
                task::irq_restore(flags);
                scheduler::yield();
                flags = task::irq_save();
                continue;
            }
            append_node(&write_waiters, &waiting_writers, node);
        }
        if (!infinite && interrupts::ticks() >= deadline) {
            remove_node(&write_waiters, &waiting_writers, node);
            heap::kfree(node);
            self->wait_deadline = 0;
            if (writer == task::NO_PID) grant_rw_waiters(*this);
            task::irq_restore(flags);
            return false;
        }
        self->wait_deadline = infinite ? 0 : deadline;
        self->state = task::State::Blocked;
        task::irq_restore(flags);
        scheduler::reschedule();
        flags = task::irq_save();
    }
}

void RwLock::write_lock() {
    write_lock_timeout(~0ull);
}

bool RwLock::write_unlock() {
    task::Task* self = task::current();
    if (self == nullptr) return false;
    uint64_t flags = task::irq_save();
    if (writer != self->pid) {
        task::irq_restore(flags);
        return false;
    }
    if (write_depth > 1) {
        --write_depth;
        task::irq_restore(flags);
        return true;
    }
    writer = task::NO_PID;
    write_depth = 0;
    grant_rw_waiters(*this);
    task::irq_restore(flags);
    return true;
}

void task_exited(task::Task* dead) {
    if (dead == nullptr) return;
    const task::Pid pid = dead->pid;

    for (int i = 0; i < tracked_count; ++i) {
        if (tracked[i].kind == TRACKED_MUTEX) {
            Mutex* m = static_cast<Mutex*>(tracked[i].obj);
            drop_pid(&m->waiters, &m->waiting, pid);
            if (m->owner == pid) {
                WaitNode* node = pop_oldest(&m->waiters, &m->waiting);
                if (node != nullptr) {
                    node->granted = true;
                    m->owner = node->pid;
                    m->depth = 1;
                    task::unblock(node->pid);
                } else {
                    m->owner = task::NO_PID;
                    m->depth = 0;
                }
            }
        } else if (tracked[i].kind == TRACKED_SEMAPHORE) {
            Semaphore* s = static_cast<Semaphore*>(tracked[i].obj);
            drop_pid(&s->waiting, &s->waiters, pid);
        } else if (tracked[i].kind == TRACKED_CONDVAR) {
            Condvar* c = static_cast<Condvar*>(tracked[i].obj);
            drop_pid(&c->waiters, &c->waiting, pid);
        } else if (tracked[i].kind == TRACKED_RWLOCK) {
            RwLock* rw = static_cast<RwLock*>(tracked[i].obj);
            drop_pid(&rw->write_waiters, &rw->waiting_writers, pid);
            drop_pid(&rw->read_waiters, &rw->waiting_readers, pid);
            drop_active_reader(*rw, pid);
            if (rw->writer == pid) {
                rw->writer = task::NO_PID;
                rw->write_depth = 0;
            }
            if (rw->writer == task::NO_PID) grant_rw_waiters(*rw);
        }
    }
}

namespace {

Mutex* g_race_mutex = nullptr;
volatile int g_race_counter = 0;

void race_worker() {
    for (int i = 0; i < 4; ++i) {
        g_race_mutex->lock();
        int v = g_race_counter;
        scheduler::yield();
        g_race_counter = v + 1;
        g_race_mutex->unlock();
    }
    task::exit_current(0);
}

Mutex* g_fifo_mutex = nullptr;
volatile int g_fifo_order[3] = {-1, -1, -1};
volatile int g_fifo_seq = 0;

void fifo_worker(int index) {
    g_fifo_mutex->lock();
    g_fifo_order[g_fifo_seq++] = index;
    g_fifo_mutex->unlock();
    task::exit_current(0);
}
void fifo_w0() { fifo_worker(0); }
void fifo_w1() { fifo_worker(1); }
void fifo_w2() { fifo_worker(2); }

Semaphore* g_sem = nullptr;
volatile int g_sem_taken = 0;

void sem_worker() {
    g_sem->take();
    ++g_sem_taken;
    task::exit_current(0);
}

Mutex* g_dead_mutex = nullptr;
volatile int g_dead_locked = 0;
volatile int g_dead_die = 0;

Mutex* g_timeout_mutex = nullptr;
Semaphore* g_timeout_sem = nullptr;
volatile uint64_t g_timeout_ticks = 0;
volatile int g_timeout_result = 0;

void timed_lock_worker() {
    g_timeout_result = g_timeout_mutex->lock_timeout(g_timeout_ticks) ? 1 : 2;
    if (g_timeout_result == 1) g_timeout_mutex->unlock();
    task::exit_current(0);
}

void try_lock_worker() {
    g_timeout_result = g_timeout_mutex->try_lock() ? 1 : 2;
    if (g_timeout_result == 1) g_timeout_mutex->unlock();
    task::exit_current(0);
}

void timed_sem_worker() {
    g_timeout_result = g_timeout_sem->take_timeout(g_timeout_ticks) ? 1 : 2;
    task::exit_current(0);
}

void try_sem_worker() {
    g_timeout_result = g_timeout_sem->try_take() ? 1 : 2;
    task::exit_current(0);
}

Condvar* g_cv_cond = nullptr;
Mutex* g_cv_mutex = nullptr;
volatile uint64_t g_cv_timeout = ~0ull;
volatile int g_cv_result = 0;
volatile int g_cv_depth_ok = 0;
volatile int g_cv_woken = 0;

void condvar_worker() {
    g_cv_mutex->lock();
    g_cv_mutex->lock();
    const bool woken = g_cv_cond->wait(*g_cv_mutex, g_cv_timeout);
    const task::Task* self = task::current();
    if (!(self != nullptr && g_cv_mutex->owner == self->pid &&
          g_cv_mutex->depth == 2)) {
        g_cv_depth_ok = 0;
    }
    g_cv_result = woken ? 1 : 2;
    if (woken) ++g_cv_woken;
    g_cv_mutex->unlock();
    g_cv_mutex->unlock();
    task::exit_current(0);
}

RwLock* g_rw = nullptr;
volatile uint64_t g_rw_timeout = 0;
volatile int g_rw_result = 0;
volatile int g_rw_entered = 0;
volatile int g_rw_release = 0;

void rw_reader_worker() {
    if (!g_rw->read_lock_timeout(200)) {
        g_rw_result = 2;
        task::exit_current(0);
    }
    ++g_rw_entered;
    while (!g_rw_release) scheduler::yield();
    if (!g_rw->read_unlock()) g_rw_result = 3;
    task::exit_current(0);
}

void rw_writer_worker() {
    if (g_rw->write_lock_timeout(g_rw_timeout)) {
        g_rw_result = 1;
        if (!g_rw->write_unlock()) g_rw_result = 3;
    } else {
        g_rw_result = 2;
    }
    task::exit_current(0);
}

void rw_dead_writer_worker() {
    g_rw->write_lock();
    g_rw_entered = 1;
    while (!g_rw_release) scheduler::yield();
    task::exit_current(0);
}

void dead_owner_worker() {
    g_dead_mutex->lock();
    g_dead_locked = 1;
    while (!g_dead_die) scheduler::yield();
    // Exits while still owning the mutex; task_exited() must hand it over.
    task::exit_current(0);
}

bool spawn(task::EntryFn fn, const char* name, task::Pid* out_pid) {
    const uint64_t flags = task::irq_save();
    task::Task* t = task::create(fn, name);
    task::irq_restore(flags);
    if (t == nullptr) return false;
    *out_pid = t->pid;
    return true;
}

bool await_state(task::Pid pid, task::State want, uint64_t timeout_ticks) {
    const uint64_t deadline = interrupts::ticks() + timeout_ticks;
    for (;;) {
        task::Task* t = task::find_by_pid(pid);
        if (t == nullptr) return false;
        if (t->state == want) return true;
        if (interrupts::ticks() >= deadline) return false;
        scheduler::yield();
    }
}

bool await_int(volatile int* value, int want, uint64_t timeout_ticks) {
    const uint64_t deadline = interrupts::ticks() + timeout_ticks;
    while (*value != want) {
        if (interrupts::ticks() >= deadline) return false;
        scheduler::yield();
    }
    return true;
}

bool reap(task::Pid pid) {
    if (!await_state(pid, task::State::Zombie, 100)) return false;
    task::Pid got = task::NO_PID;
    int code = 0;
    if (!task::wait_for_child_pid(pid, &got, &code)) return false;
    return got == pid;
}

bool settle_heap(size_t expected) {
    for (int i = 0; i < 8; ++i) {
        if (heap::bytes_in_use() == expected) return true;
        scheduler::yield();
    }
    return heap::bytes_in_use() == expected;
}

}  // namespace

bool self_test() {
    task::Task* self = task::current();
    if (self == nullptr) return false;

    // Let cleanup left over from earlier boot self-tests settle first.
    scheduler::yield();
    scheduler::yield();
    const size_t heap_before = heap::bytes_in_use();

    // (a) recursive lock/unlock depth.
    {
        Mutex m;
        m.lock();
        m.lock();
        m.lock();
        if (m.owner != self->pid || m.depth != 3) return false;
        m.unlock();
        m.unlock();
        m.unlock();
        if (m.owner != task::NO_PID || m.depth != 0) return false;
    }

    // (b) contended counter: 2 workers + self, 4 increments each => 12.
    {
        Mutex m;
        g_race_mutex = &m;
        g_race_counter = 0;
        task::Pid pids[2] = {task::NO_PID, task::NO_PID};
        if (!spawn(&race_worker, "sync-race", &pids[0])) return false;
        if (!spawn(&race_worker, "sync-race", &pids[1])) return false;
        for (int i = 0; i < 4; ++i) {
            m.lock();
            int v = g_race_counter;
            scheduler::yield();
            g_race_counter = v + 1;
            m.unlock();
        }
        if (!reap(pids[0]) || !reap(pids[1])) return false;
        if (g_race_counter != 12) return false;
    }

    // (c) FIFO wait order: 3 blocked waiters are handed the mutex in order.
    {
        Mutex m;
        m.lock();
        g_fifo_mutex = &m;
        g_fifo_seq = 0;
        g_fifo_order[0] = g_fifo_order[1] = g_fifo_order[2] = -1;
        task::Pid pids[3] = {task::NO_PID, task::NO_PID, task::NO_PID};
        task::EntryFn fns[3] = {&fifo_w0, &fifo_w1, &fifo_w2};
        for (int i = 0; i < 3; ++i) {
            if (!spawn(fns[i], "sync-fifo", &pids[i])) return false;
            if (!await_state(pids[i], task::State::Blocked, 100)) return false;
        }
        if (m.waiting != 3) return false;
        m.unlock();
        if (!await_int(&g_fifo_seq, 3, 150)) return false;
        if (g_fifo_order[0] != 0 || g_fifo_order[1] != 1 || g_fifo_order[2] != 2) return false;
        for (int i = 0; i < 3; ++i) {
            if (!reap(pids[i])) return false;
        }
    }

    // (d) zero-count semaphore: a taker blocks until release hands a permit over.
    {
        Semaphore s(0);
        g_sem = &s;
        g_sem_taken = 0;
        task::Pid pid = task::NO_PID;
        if (!spawn(&sem_worker, "sync-sem", &pid)) return false;
        if (!await_state(pid, task::State::Blocked, 100)) return false;
        if (s.waiters != 1 || s.count != 0) return false;
        s.release();
        if (!await_int(&g_sem_taken, 1, 100)) return false;
        if (s.waiters != 0 || s.count != 0) return false;
        if (!reap(pid)) return false;
    }

    // (e) owner exits while holding the mutex: handed to the blocked self.
    {
        Mutex m;
        g_dead_mutex = &m;
        g_dead_locked = 0;
        g_dead_die = 0;
        task::Pid pid = task::NO_PID;
        if (!spawn(&dead_owner_worker, "sync-dead", &pid)) return false;
        if (!await_int(&g_dead_locked, 1, 100)) return false;

        // Disable interrupts so the owner cannot exit before we are queued.
        const uint64_t flags = task::irq_save();
        g_dead_die = 1;
        m.lock();
        task::irq_restore(flags);

        if (m.owner != self->pid || m.depth != 1) return false;
        m.unlock();
        if (m.owner != task::NO_PID || m.depth != 0) return false;
        if (!reap(pid)) return false;
        if (m.waiting != 0) return false;
    }

    // (f) try-lock / try-take and contended try failures.
    {
        Mutex m;
        if (!m.try_lock()) return false;
        if (!m.try_lock()) return false;
        if (m.depth != 2) return false;
        m.unlock();
        m.unlock();
        if (m.owner != task::NO_PID || m.depth != 0) return false;

        if (!m.try_lock()) return false;
        g_timeout_mutex = &m;
        g_timeout_result = 0;
        task::Pid pid = task::NO_PID;
        if (!spawn(&try_lock_worker, "sync-trylk", &pid)) return false;
        if (!await_int(&g_timeout_result, 2, 100)) return false;
        if (!reap(pid)) return false;
        if (m.owner != self->pid || m.depth != 1) return false;
        m.unlock();
        if (m.owner != task::NO_PID) return false;

        Semaphore s(1);
        if (!s.try_take()) return false;
        if (s.try_take()) return false;
        if (s.count != 0) return false;
        s.release();
        if (s.count != 1) return false;
        if (!s.try_take()) return false;
        if (s.count != 0) return false;

        g_timeout_sem = &s;
        g_timeout_result = 0;
        pid = task::NO_PID;
        if (!spawn(&try_sem_worker, "sync-trysem", &pid)) return false;
        if (!await_int(&g_timeout_result, 2, 100)) return false;
        if (!reap(pid)) return false;
    }

    // (g) timed mutex lock: timeout while held, and success when unlocked in time.
    {
        Mutex m;
        m.lock();
        if (!m.lock_timeout(0)) return false;
        if (m.depth != 2) return false;
        m.unlock();
        g_timeout_mutex = &m;
        g_timeout_ticks = 8;
        g_timeout_result = 0;
        task::Pid pid = task::NO_PID;
        if (!spawn(&timed_lock_worker, "sync-tmlk", &pid)) return false;
        if (!await_state(pid, task::State::Blocked, 100)) return false;
        if (!await_int(&g_timeout_result, 2, 100)) return false;
        if (!reap(pid)) return false;
        if (m.owner != self->pid || m.depth != 1 || m.waiting != 0) return false;
        m.unlock();

        m.lock();
        g_timeout_ticks = 200;
        g_timeout_result = 0;
        pid = task::NO_PID;
        if (!spawn(&timed_lock_worker, "sync-tmlk", &pid)) return false;
        if (!await_state(pid, task::State::Blocked, 100)) return false;
        m.unlock();
        if (!await_int(&g_timeout_result, 1, 100)) return false;
        if (!reap(pid)) return false;
        if (m.owner != task::NO_PID || m.depth != 0 || m.waiting != 0) return false;
    }

    // (h) timed semaphore take: timeout while empty, and success when released in time.
    {
        Semaphore s(0);
        g_timeout_sem = &s;
        g_timeout_ticks = 8;
        g_timeout_result = 0;
        task::Pid pid = task::NO_PID;
        if (!spawn(&timed_sem_worker, "sync-tmsem", &pid)) return false;
        if (!await_state(pid, task::State::Blocked, 100)) return false;
        if (!await_int(&g_timeout_result, 2, 100)) return false;
        if (!reap(pid)) return false;
        if (s.count != 0 || s.waiters != 0) return false;

        g_timeout_ticks = 200;
        g_timeout_result = 0;
        pid = task::NO_PID;
        if (!spawn(&timed_sem_worker, "sync-tmsem", &pid)) return false;
        if (!await_state(pid, task::State::Blocked, 100)) return false;
        s.release();
        if (!await_int(&g_timeout_result, 1, 100)) return false;
        if (!reap(pid)) return false;
        if (s.count != 0 || s.waiters != 0) return false;
    }

    // (i) condition variable: timed wait, signal, broadcast, recursive depth.
    {
        Mutex m;
        Condvar cv;
        g_cv_mutex = &m;
        g_cv_cond = &cv;

        g_cv_timeout = 8;
        g_cv_result = 0;
        g_cv_depth_ok = 1;
        g_cv_woken = 0;
        task::Pid pid = task::NO_PID;
        if (!spawn(&condvar_worker, "sync-cv", &pid)) return false;
        if (!await_state(pid, task::State::Blocked, 100)) return false;
        if (cv.waiting != 1 || m.owner != task::NO_PID || m.depth != 0) return false;
        if (!await_int(&g_cv_result, 2, 200)) return false;
        if (!reap(pid)) return false;
        if (!g_cv_depth_ok || g_cv_woken != 0 || m.owner != task::NO_PID || cv.waiting != 0) return false;

        g_cv_timeout = ~0ull;
        g_cv_result = 0;
        g_cv_depth_ok = 1;
        g_cv_woken = 0;
        pid = task::NO_PID;
        if (!spawn(&condvar_worker, "sync-cv", &pid)) return false;
        if (!await_state(pid, task::State::Blocked, 100)) return false;
        if (cv.waiting != 1 || m.owner != task::NO_PID) return false;
        cv.signal();
        if (!await_int(&g_cv_result, 1, 100)) return false;
        if (!reap(pid)) return false;
        if (!g_cv_depth_ok || g_cv_woken != 1 || m.owner != task::NO_PID || cv.waiting != 0) return false;

        g_cv_result = 0;
        g_cv_depth_ok = 1;
        g_cv_woken = 0;
        task::Pid p1 = task::NO_PID, p2 = task::NO_PID;
        if (!spawn(&condvar_worker, "sync-cv", &p1)) return false;
        if (!spawn(&condvar_worker, "sync-cv", &p2)) return false;
        if (!await_state(p1, task::State::Blocked, 100)) return false;
        if (!await_state(p2, task::State::Blocked, 100)) return false;
        if (cv.waiting != 2 || m.owner != task::NO_PID) return false;
        cv.broadcast();
        if (!reap(p1) || !reap(p2)) return false;
        if (!g_cv_depth_ok || g_cv_woken != 2 || g_cv_result != 1 ||
            m.owner != task::NO_PID || cv.waiting != 0) return false;
    }

    // (k) read/write lock: recursive read/write, timeout, concurrent readers,
    // writer preference and dead-writer hand-off.
    {
        RwLock rw;
        if (!rw.read_try_lock() || !rw.read_lock_timeout(0)) return false;
        if (rw.readers != 2 || rw.write_try_lock()) return false;
        if (!rw.read_unlock() || !rw.read_unlock() || rw.read_unlock()) return false;
        if (!rw.write_try_lock() || !rw.write_try_lock() || rw.write_depth != 2) return false;
        if (rw.read_try_lock()) return false;
        if (!rw.write_unlock() || rw.writer != self->pid || rw.write_depth != 1) return false;
        if (!rw.write_unlock() || rw.writer != task::NO_PID || rw.write_depth != 0) return false;
        if (rw.write_unlock()) return false;

        g_rw = &rw;
        g_rw_release = 0;
        g_rw_entered = 0;
        g_rw_result = 0;
        rw.write_lock();
        task::Pid p1 = task::NO_PID, p2 = task::NO_PID;
        if (!spawn(&rw_reader_worker, "sync-rw", &p1)) return false;
        if (!spawn(&rw_reader_worker, "sync-rw", &p2)) return false;
        if (!await_state(p1, task::State::Blocked, 100)) return false;
        if (!await_state(p2, task::State::Blocked, 100)) return false;
        if (rw.waiting_readers != 2 || rw.readers != 0) return false;
        rw.write_unlock();
        if (!await_int(&g_rw_entered, 2, 150)) return false;
        if (rw.readers != 2 || rw.writer != task::NO_PID || rw.write_try_lock()) return false;
        g_rw_release = 1;
        if (!reap(p1) || !reap(p2)) return false;
        if (rw.readers != 0 || rw.reader_nodes != nullptr || g_rw_result != 0) return false;

        rw.read_lock();
        g_rw_timeout = 8;
        g_rw_result = 0;
        task::Pid pw = task::NO_PID;
        if (!spawn(&rw_writer_worker, "sync-rw", &pw)) return false;
        if (!await_int(&g_rw_result, 2, 100)) return false;
        if (!reap(pw)) return false;
        if (rw.writer != task::NO_PID || rw.waiting_writers != 0 || rw.readers != 1) return false;
        rw.read_unlock();

        rw.read_lock();
        g_rw_timeout = 200;
        g_rw_result = 0;
        pw = task::NO_PID;
        if (!spawn(&rw_writer_worker, "sync-rw", &pw)) return false;
        if (!await_state(pw, task::State::Blocked, 100)) return false;
        if (rw.waiting_writers != 1) return false;
        rw.read_unlock();
        if (!await_int(&g_rw_result, 1, 100)) return false;
        if (!reap(pw)) return false;
        if (rw.writer != task::NO_PID || rw.write_depth != 0 || rw.readers != 0) return false;

        g_rw_release = 0;
        g_rw_entered = 0;
        task::Pid pd = task::NO_PID;
        if (!spawn(&rw_dead_writer_worker, "sync-rw", &pd)) return false;
        if (!await_int(&g_rw_entered, 1, 100)) return false;
        g_rw_release = 1;
        rw.write_lock();
        if (rw.writer != self->pid || rw.write_depth != 1) return false;
        if (!rw.write_unlock()) return false;
        if (!reap(pd)) return false;
        if (rw.writer != task::NO_PID || rw.readers != 0) return false;
        g_rw = nullptr;
    }

    // (l) waiter/free nodes and child stacks all returned to the heap.
    if (!settle_heap(heap_before)) return false;

    return true;
}

}
