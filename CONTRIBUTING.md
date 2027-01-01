# Contributing to VenomOS

Thank you for your interest in contributing!

## Getting Started

Clone the repository

```bash
git clone https://github.com/BassemMohamed44/VenomOS.git
```

Build

```bash
make
```

Clean rebuild, and a check before every commit that no generated file is tracked (`build/` is git-ignored and must never be committed):

```bash
make clean && make
make check-clean
```

Run

```bash
make run
```

---

## Coding Style

- Use meaningful names.
- Keep functions small.
- Comment low-level Assembly.
- Follow existing project structure.
- Use LF line endings.

---

## Pull Requests

Before opening a PR:

- Project builds successfully.
- No compiler warnings.
- Code is documented.
- README updated if necessary.

---

## Bug Reports

Please include:

- OS version
- QEMU version
- Steps to reproduce
- Expected behavior
- Actual behavior

---

## Issue Management

Open a GitHub Issue only when a problem is significant enough to track
independently: major bugs affecting core functionality, reproducible crashes or
system instability, security or memory-safety problems, important missing
functionality or architectural problems, and bugs that cannot reasonably be
fixed as part of the current small task. Do not open Issues for minor cosmetic
problems, typos, small code improvements, routine refactoring, or anything that
can be fixed immediately.

Before opening an Issue, search both open and closed Issues to avoid duplicates;
update or reference an existing Issue if it already describes the problem.
Significant Issues should contain a descriptive title, problem description,
reproduction steps, expected behavior, actual behavior, relevant technical
details and affected components, and a proposed investigation or solution when
known. Reference the Issue in the relevant development notes or commit/PR.

An Issue must not be closed merely because code changed. Close it only after
the root cause is fixed, relevant automated tests and regression tests pass,
`make check-clean` passes when applicable, the fix has been verified against
the original reproduction steps as far as the environment allows, and the
Issue has been updated with a summary of the fix and verification results. If
physical hardware or manual testing is still required, keep the Issue open and
state what verification remains.

Never create duplicate Issues, close unrelated Issues, close an Issue without
verifying its fix, or change repository settings or permissions.
