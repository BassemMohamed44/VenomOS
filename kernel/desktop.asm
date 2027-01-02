; Stage 17.2 - Desktop Shell: a standalone ring 3 user-mode application.
; Assumes graphics mode is already active (entered by the kernel for the
; `desktop` boot.cfg token, or available after `gfx`).
;
; Everything is done with the existing GUI toolkit syscalls (Stage 14/15):
;   - the desktop background is the compositor's fill; the shell adds a thin
;     bottom taskbar window carrying the "VenomOS" identity label and a
;     "Launcher" button,
;   - clicking "Launcher" opens a launcher window with buttons for the apps
;     the shell knows about ("gui.elf" and "hello.elf"),
;   - clicking an app button spawns it via SYS_SPAWN (9); if the spawn fails
;     the clicked button's text becomes "Failed" and the shell keeps running.
;
; Stage 17.3 window management: the kernel gives every window a close button
; and title-bar dragging (handled in the shared GUI event pump), so the shell
; marks its taskbar fixed via SYS_WIN_SET_FLAGS (45) to keep it docked and
; without a close button, and while idle it checks whether the launcher
; window still exists (SYS_WIN_INFO, 40) so a user-closed launcher can be
; reopened with "Launcher".
;
; The shell stays alive the whole time (it is its own task); other apps run
; as separate ring 3 tasks under the same scheduler.
;
; Event loop: SYS_GUI_POLL (44), sleeping 1 tick when idle.
BITS 64

global _start

; Callee-saved registers used as live state (all preserved across int 0x80):
;   r11d  taskbar "Launcher" button widget id
;   r9d   launcher "gui.elf"    button widget id
;   r8d   launcher "hello.elf"  button widget id
;   r14d  launcher "missing.elf" button widget id (demonstrates spawn failure)
;   r10d  launcher window id (0 = not open; prevents a second open)
;   r12   spec template pointer (make_widget argument)
;   r13d  widget id of the button that just failed to spawn (spawn_fail)
;   r15d  current window id (made into widgets by make_widget)

section .text

_start:
    cld
    push rbp
    mov rbp, rsp
    sub rsp, 128          ; [rbp-80] 48-byte widget::Spec scratch
                          ; [rbp-24] 20-byte widget::Event output
    xor r10d, r10d        ; no launcher window yet

    ; Taskbar window at the bottom: (0,712) size 1024x56. The rest of the
    ; screen shows the compositor desktop background.
    mov edi, 0
    mov esi, 712
    mov edx, 1024
    mov r10d, 56
    mov eax, 35
    int 0x80
    test rax, rax
    jle .fail
    mov r15d, eax
    xor r10d, r10d        ; r10d was just the height arg; reset to "no launcher"

    ; Dock the taskbar: fixed = no title-bar dragging and no close button.
    mov edi, r15d
    mov esi, 1
    mov eax, 45
    int 0x80
    test rax, rax
    jnz .fail

    ; Taskbar identity label "VenomOS" (client 8,10; 100x16).
    lea r12, [rel spec_venom]
    call make_widget
    test rax, rax
    jle .fail

    ; Taskbar "Launcher" button (client 120,8; 100x24).
    lea r12, [rel spec_launcher]
    call make_widget
    test rax, rax
    jle .fail
    mov r11d, eax

.loop:
    lea rdi, [rbp-24]
    mov eax, 44
    int 0x80
    test rax, rax
    js .fail
    jz .idle
    cmp dword [rbp-24], 1        ; only widget click events are used here
    jne .loop
    mov eax, [rbp-20]            ; event.widget_id
    cmp eax, r11d
    je .on_launcher
    cmp eax, r9d
    je .on_gui
    cmp eax, r8d
    je .on_hello
    cmp eax, r14d
    je .on_missing
    jmp .loop

.on_launcher:
    test r10d, r10d
    jnz .loop                     ; launcher window already open
    ; Launcher window at (200,200) size 624x300.
    mov edi, 200
    mov esi, 200
    mov edx, 624
    mov r10d, 300
    mov eax, 35
    int 0x80
    test rax, rax
    jle .fail
    mov r15d, eax
    mov r10d, eax                 ; remember it so we don't open it twice
    ; "gui.elf" button (client 10,10; 200x40).
    lea r12, [rel spec_gui]
    call make_widget
    test rax, rax
    jle .fail
    mov r9d, eax
    ; "hello.elf" button (client 10,60; 200x40).
    lea r12, [rel spec_hello]
    call make_widget
    test rax, rax
    jle .fail
    mov r8d, eax
    ; "missing.elf" button (client 10,110; 200x40) points at a file that does
    ; not exist, so the launcher can demonstrate a handled spawn failure.
    lea r12, [rel spec_missing]
    call make_widget
    test rax, rax
    jle .fail
    mov r14d, eax
    jmp .loop

.on_gui:
    mov r13d, r9d                ; record the button to blame on failure
    lea rdi, [rel path_gui]
    xor esi, esi
    xor edx, edx
    mov eax, 9
    int 0x80
    test rax, rax
    js .spawn_fail
    jmp .loop

.on_hello:
    mov r13d, r8d
    lea rdi, [rel path_hello]
    xor esi, esi
    xor edx, edx
    mov eax, 9
    int 0x80
    test rax, rax
    js .spawn_fail
    jmp .loop

.on_missing:
    mov r13d, r14d
    lea rdi, [rel path_missing]
    xor esi, esi
    xor edx, edx
    mov eax, 9
    int 0x80
    test rax, rax
    js .spawn_fail
    jmp .loop

.spawn_fail:
    ; Report the failure on the clicked app button, then keep the loop going.
    mov edi, r13d
    lea rsi, [rel failed]
    mov eax, 42
    int 0x80
    jmp .loop

.idle:
    ; If the launcher window was closed by the user (title-bar close button),
    ; forget it so "Launcher" can open a fresh one.
    test r10d, r10d
    jz .idle_sleep
    mov edi, r10d
    lea rsi, [rbp-128]           ; 24-byte window::Info scratch
    mov eax, 40
    int 0x80
    test rax, rax
    jz .idle_sleep
    xor r10d, r10d
.idle_sleep:
    mov edi, 1
    mov eax, 2
    int 0x80
    jmp .loop

.fail:
    mov edi, 1
    xor eax, eax
    int 0x80

; Build a 48-byte widget::Spec on the scratch area from the template in r12,
; patch its window_id from r15d, create it, and return the id in rax.
make_widget:
    lea rdi, [rbp-80]
    mov rsi, r12
    mov ecx, 48
    rep movsb
    mov [rbp-80], r15d
    lea rdi, [rbp-80]
    mov eax, 41
    int 0x80
    ret

section .rodata

spec_venom:
    dd 0, 8, 10, 1, 100, 16
    db "VenomOS", 0
    times 16 db 0

spec_launcher:
    dd 0, 120, 8, 2, 100, 24
    db "Launcher", 0
    times 15 db 0

spec_gui:
    dd 0, 10, 10, 2, 200, 40
    db "gui.elf", 0
    times 16 db 0

spec_hello:
    dd 0, 10, 60, 2, 200, 40
    db "hello.elf", 0
    times 14 db 0

spec_missing:
    dd 0, 10, 110, 2, 200, 40
    db "missing.elf", 0
    times 12 db 0

path_gui:
    db "gui.elf", 0

path_hello:
    db "hello.elf", 0

path_missing:
    db "missing.elf", 0

failed:
    db "Failed", 0

section .note.GNU-stack noalloc noexec nowrite progbits
