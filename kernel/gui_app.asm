; Stage 16 - first GUI app: a genuine static PIE ELF staged in VenomFS.
; Creates a window with two labels and two buttons, then runs an event loop
; driven by SYS_GUI_POLL (44). Clicking "Click me" increments the counter and
; updates the label live; clicking "Quit" closes the window and exits.
BITS 64

global _start

; Frame layout relative to rbp (128 bytes reserved):
;   [rbp-128] 24-byte counter label text buffer ("Clicks: N")
;   [rbp-96]  20-byte widget::Event output
;   [rbp-64]  48-byte widget::Spec scratch
;   [rbp-16]  click counter (dword)
;   [rbp-12]  quit button widget id
;   [rbp-8]   increment button widget id
;   [rbp-4]   counter label widget id

section .text

_start:
    cld
    push rbp
    mov rbp, rsp
    sub rsp, 128
    xor r15d, r15d

    ; Window at (100,100) 400x220; the increment button lands under the
    ; default pointer position (160,200).
    mov edi, 100
    mov esi, 100
    mov edx, 400
    mov r10d, 220
    mov eax, 35
    int 0x80
    test rax, rax
    jle .fail
    mov r15d, eax
    mov dword [rbp - 16], 0

    lea rsi, [rel str_clicks_pad]
    lea rdi, [rbp - 128]
    mov ecx, 16
    rep movsb

    lea r12, [rel spec_title]
    call make_widget
    test rax, rax
    jle .fail

    lea r12, [rel spec_count]
    call make_widget
    test rax, rax
    jle .fail
    mov [rbp - 4], eax

    lea r12, [rel spec_inc]
    call make_widget
    test rax, rax
    jle .fail
    mov [rbp - 8], eax

    lea r12, [rel spec_quit]
    call make_widget
    test rax, rax
    jle .fail
    mov [rbp - 12], eax

.loop:
    lea rdi, [rbp - 96]
    mov eax, 44
    int 0x80
    test rax, rax
    jz .idle
    js .fail

    cmp dword [rbp - 96], 1
    jne .loop
    mov eax, [rbp - 92]
    cmp eax, [rbp - 8]
    je .increment
    cmp eax, [rbp - 12]
    je .quit
    jmp .loop

.increment:
    inc dword [rbp - 16]
    mov eax, [rbp - 16]
    cmp eax, 100
    jb .format
    mov eax, 99
    mov [rbp - 16], eax
.format:
    lea rdi, [rbp - 120]
    cmp eax, 10
    jae .two_digits
    add al, '0'
    mov [rdi], al
    mov byte [rdi + 1], 0
    jmp .update
.two_digits:
    xor edx, edx
    mov ecx, 10
    div ecx
    add al, '0'
    add dl, '0'
    mov [rdi], al
    mov [rdi + 1], dl
    mov byte [rdi + 2], 0
.update:
    mov edi, [rbp - 4]
    lea rsi, [rbp - 128]
    mov eax, 42
    int 0x80
    test rax, rax
    jnz .fail
    jmp .loop

.idle:
    mov edi, 1
    mov eax, 2
    int 0x80
    jmp .loop

.quit:
    mov edi, r15d
    mov eax, 37
    int 0x80
    xor edi, edi
    xor eax, eax
    int 0x80

.fail:
    test r15d, r15d
    jz .fail_exit
    mov edi, r15d
    mov eax, 37
    int 0x80
.fail_exit:
    mov edi, 1
    xor eax, eax
    int 0x80

; Build a 48-byte Spec on the stack from the template in r12, patch its
; window_id from r15d, and return the created widget id in rax.
make_widget:
    lea rdi, [rbp - 64]
    mov rsi, r12
    mov ecx, 48
    rep movsb
    mov [rbp - 64], r15d
    lea rdi, [rbp - 64]
    mov eax, 41
    int 0x80
    ret

section .rodata

str_clicks_pad:
    db "Clicks: 0", 0
    times 6 db 0

spec_title:
    dd 0, 20, 10, 1, 300, 16
    db "Stage 16 GUI", 0
    times 11 db 0
spec_count:
    dd 0, 20, 40, 1, 200, 16
    db "Clicks: 0", 0
    times 14 db 0
spec_inc:
    dd 0, 10, 70, 2, 160, 40
    db "Click me", 0
    times 15 db 0
spec_quit:
    dd 0, 190, 70, 2, 120, 40
    db "Quit", 0
    times 19 db 0

section .note.GNU-stack noalloc noexec nowrite progbits
