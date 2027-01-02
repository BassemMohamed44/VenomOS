section .rodata

global desktop_app_start
global desktop_app_end

desktop_app_start:
    incbin "build/desktop.elf"
desktop_app_end:

section .note.GNU-stack noalloc noexec nowrite progbits
