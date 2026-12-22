BITS 64

global _start
extern kernel_main
extern kernel_bss_start
extern kernel_bss_end

section .text.entry

_start:

    ; Zero the .bss region (kernel stack and any future BSS objects)
    ; BEFORE setting rsp: the kernel stack itself lives in .bss, so
    ; wiping it after switching to it would destroy the return address
    ; for `call kernel_main` below. The zeroing loops never touch the
    ; stack, so they are safe to run on Stage 2's stack.
    mov rdi, kernel_bss_start
    mov rsi, kernel_bss_end
    sub rsi, rdi
    xor eax, eax
    mov rcx, rsi
    shr rcx, 3
    rep stosq               ; zero whole qwords
    mov rcx, rsi
    and rcx, 7
    test rcx, rcx
    jz .bss_done            ; jnz below is a *post*-test: without the
.bss_tail:                  ; guard, a zero tail counter wraps to 2^64-1
    ; zero the remaining bytes after the first pass through
        mov [rdi], al
        inc rdi
        dec rcx
        jnz .bss_tail
.bss_done:

    mov rsp, kernel_stack_top

    call kernel_main

.hang:
    cli
    hlt
    jmp .hang

section .bss
align 16
kernel_stack_bottom:
    resb 16384
kernel_stack_top:

section .note.GNU-stack noalloc noexec nowrite progbits
