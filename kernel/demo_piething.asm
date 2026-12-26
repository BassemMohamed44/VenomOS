BITS 64

global _start

section .text

_start:
    ; A second position-independent demo, used only by the host-side
    ; tooling tests: it is linked as a static PIE and placed on the disk
    ; image with tools/mkvenomfs.py - never embedded in the kernel.
    lea rdi, [rel piething_msg]
    mov rsi, piething_msg_len
    mov rax, 1
    int 0x80

    mov rdi, 7
    mov rax, 0
    int 0x80

.unreachable:
    jmp .unreachable

section .rodata

piething_msg: db "piething: this program came from the host-side tool, not the kernel!", 10, 0
piething_msg_len equ $ - piething_msg - 1

section .note.GNU-stack noalloc noexec nowrite progbits
