#pragma once

#include "../include/stdint.hpp"
#include "../include/stddef.hpp"
#include "fd.hpp"
#include "syncobj.hpp"

namespace task {

enum class State {
    Dead,
    New,
    Ready,
    Running,
    Blocked,
    Sleeping,
    Zombie,
};

using EntryFn = void (*)();
using Pid = uint64_t;

constexpr size_t TASK_STACK_SIZE = 16384;
constexpr size_t TASK_NAME_CAPACITY = 32;
constexpr Pid NO_PID = 0;

struct Task {
    uint64_t rsp;
    void* stack_base;
    EntryFn entry;
    State state;
    Pid pid;
    uint64_t generation;
    Pid parent_pid;
    Pid first_child;
    Pid next_sibling;
    int exit_code;
    uint8_t priority;   // 0 (normal) .. 15; higher runs before lower
    // Ticks spent waiting in Ready. The scheduler adds a bounded aging bonus
    // on top of `priority` so low-priority Ready tasks cannot starve. Zeroed
    // whenever the task leaves Ready (runs, blocks, sleeps) or is created.
    uint16_t wait_ticks;
    uint64_t wake_tick;
    uint64_t wait_deadline;
    char name[TASK_NAME_CAPACITY];
    uint64_t cr3;
    uint64_t user_entry;
    uint64_t user_stack_top;
    fd::Entry fds[fd::COUNT];
    uint32_t sync_handles[syncobj::HANDLE_COUNT];
};

void init();

Task* create(EntryFn entry, const char* name);

Task* create_process(EntryFn entry, const char* name, uint64_t cr3,
                      uint64_t user_entry, uint64_t user_stack_top);

Task* current();

int capacity();
Task* at(int index);

Task* find_by_pid(Pid pid);

void switch_to(Task* next);

void block_current();

void unblock(Pid pid);

void sleep_current(uint64_t ticks_to_sleep);

bool wait_for_child(Pid* out_pid, int* out_exit_code);

// Same as wait_for_child, but only collects the child with this exact PID
// (pid != NO_PID). A valid PID that is not a child of the current task fails
// immediately, and NO_PID fails the same way - they must not wait forever.
bool wait_for_child_pid(Pid pid, Pid* out_pid, int* out_exit_code);

[[noreturn]] void exit_current(int exit_code);

bool self_test();

// Scheduling priority, 0 (normal) .. 15; a Ready task with a higher priority
// always runs before a Ready one with a lower one. Returns false when the
// task does not exist (stale pid, zombie, ...).
bool set_priority(Pid pid, uint8_t priority);
bool get_priority(Pid pid, uint8_t* out_priority);

int pid_slot_of(Pid pid);
uint64_t pid_generation_of(Pid pid);

// Interrupt-flag critical section: irq_save() disables interrupts and returns
// the previous RFLAGS, irq_restore() re-enables them only if they were on.
uint64_t irq_save();
void irq_restore(uint64_t flags);

// Scheduler stress suite (kernel/task_stress.cpp): repeated create / sleep /
// wake / block / exit cycles, preemption fairness, slot reuse, table
// exhaustion and resource reclamation. `full` runs more rounds and prints one
// line per sub-test; otherwise only failures are printed. Returns true if
// every sub-test passed.
bool stress_test(bool full);

}
