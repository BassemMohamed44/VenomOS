#include "scheduler.hpp"
#include "interrupts.hpp"
#include "task.hpp"

namespace scheduler {

namespace {

constexpr int TICKS_PER_SWITCH = 5;
int tick_counter = 0;

// Interrupts stay off while a task is chosen and switched to. task::switch_to()
// updates current() before switch_context() swaps stacks; a timer tick in that
// gap would run a second switch whose "previous task" is the one that has not
// started yet, overwriting the stack pointer saved for it. The previous
// interrupt state is restored from this task's own stack when it is resumed.
struct IrqGuard {
    uint64_t flags;
    IrqGuard() : flags(task::irq_save()) {}
    ~IrqGuard() { task::irq_restore(flags); }
    IrqGuard(const IrqGuard&) = delete;
    IrqGuard& operator=(const IrqGuard&) = delete;
};

int index_of(task::Task* candidate) {
    for (int i = 0; i < task::capacity(); ++i) {
        if (task::at(i) == candidate) return i;
    }
    return -1;
}

void wake_timed_tasks() {
    uint64_t now = interrupts::ticks();
    for (int i = 0; i < task::capacity(); ++i) {
        task::Task* t = task::at(i);
        if (t == nullptr) continue;
        if (t->state == task::State::Sleeping && now >= t->wake_tick) {
            t->state = task::State::Ready;
        } else if (t->state == task::State::Blocked &&
                   t->wait_deadline != 0 && now >= t->wait_deadline) {
            t->wait_deadline = 0;
            t->state = task::State::Ready;
        }
    }
}

}

void tick() {
    wake_timed_tasks();

    if (++tick_counter < TICKS_PER_SWITCH) return;
    tick_counter = 0;
    reschedule();
}

// Priority-band round robin. Tasks share the CPU by priority bands: a Ready
// task always runs before a Ready task of lower priority, and a running task
// is never preempted by tasks below its own priority. The band considered is
// max(running task's priority, highest Ready priority), and within it the
// classic round-robin scan applies - the first Ready task after the running
// task's slot, so no task in the band is starved. Returns nullptr when the
// running task should keep the CPU.
// floor is the running task, or nullptr when the caller has just handed the
// CPU away (block / sleep / exit): in that case no lower-priority Ready task
// may hold the CPU while a higher-priority one is waiting, so the band is
// simply the highest Ready priority.
task::Task* best_ready(task::Task* floor, int start) {
    uint8_t band = (floor != nullptr) ? floor->priority : 0;
    for (int i = 0; i < task::capacity(); ++i) {
        task::Task* t = task::at(i);
        if (t != nullptr && t->state == task::State::Ready && t->priority > band) {
            band = t->priority;
        }
    }

    for (int offset = 1; offset <= task::capacity(); ++offset) {
        int i = (start + offset) % task::capacity();
        task::Task* candidate = task::at(i);
        if (candidate == nullptr) continue;
        if (candidate->state == task::State::Ready && candidate->priority == band) {
            return candidate;
        }
    }
    return nullptr;
}

void reschedule() {
    IrqGuard guard;
    task::Task* current = task::current();
    int start = index_of(current);
    if (start < 0) start = 0;

    // A task that just blocked, slept or exited must not keep the CPU via
    // its priority: with the current task out of the running picture, the
    // band is the highest Ready priority, so no low-priority task can sit
    // on the CPU while a higher-priority Ready task waits.
    task::Task* floor = (current != nullptr &&
                         current->state == task::State::Running)
                            ? current
                            : nullptr;
    task::Task* next = best_ready(floor, start);
    if (next != nullptr) {
        task::switch_to(next);
        return;
    }

}

void yield() {
    reschedule();
}

}
