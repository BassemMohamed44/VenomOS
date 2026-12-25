#include "scheduler.hpp"
#include "interrupts.hpp"
#include "task.hpp"

namespace scheduler {

namespace {

constexpr int TICKS_PER_SWITCH = 5;
int tick_counter = 0;

// Aging constants: one aging step per AGING_TICKS ticks spent Ready, at most
// AGING_MAX_STEPS extra effective priority levels (capped at 15).
constexpr int AGING_TICKS = 10;
constexpr uint8_t AGING_MAX_STEPS = 8;

// A task's effective priority: the user-chosen base plus the aging bonus for
// the ticks it has been Ready and unrun. This is scheduling-only; syscalls
// still read and write the base, and a task that leaves Ready drops to its
// base again.
// The idle task is Ready at all times as a last resort; if it were allowed
// to age it would sit in the top band forever and starve every real task.
bool is_idle(const task::Task* t) {
    return t->name[0] == 'i' && t->name[1] == 'd' && t->name[2] == 'l' &&
           t->name[3] == 'e' && t->name[4] == '\0';
}

uint8_t effective_priority(const task::Task* t) {
    if (t->wait_ticks == 0) return t->priority;
    uint8_t steps = (uint8_t)(t->wait_ticks / AGING_TICKS);
    if (steps > AGING_MAX_STEPS) steps = AGING_MAX_STEPS;
    uint8_t eff = (uint8_t)(t->priority + steps);
    return (eff > 15) ? 15 : eff;
}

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
        } else if (t->state == task::State::Ready && !is_idle(t)) {
            // Aging: every tick a Ready task goes unrun, its effective
            // priority rises by one step (AGING_TICKS apart), up to
            // AGING_MAX_STEPS. All-Ready workload ages identically, so a
            // same-priority workload is scheduled exactly as before.
            if (t->wait_ticks < 0xFFFF) ++t->wait_ticks;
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
    // The floor is the running task's base priority: it has just been
    // rescheduled to 0, so its effective priority is exactly the base.
    uint8_t band = (floor != nullptr) ? floor->priority : 0;
    for (int i = 0; i < task::capacity(); ++i) {
        task::Task* t = task::at(i);
        if (t != nullptr && t->state == task::State::Ready) {
            uint8_t eff = effective_priority(t);
            if (eff > band) band = eff;
        }
    }

    for (int offset = 1; offset <= task::capacity(); ++offset) {
        int i = (start + offset) % task::capacity();
        task::Task* candidate = task::at(i);
        if (candidate == nullptr) continue;
        if (candidate->state == task::State::Ready &&
            effective_priority(candidate) == band) {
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
