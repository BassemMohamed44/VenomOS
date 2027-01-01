section .rodata

global gui_app_start
global gui_app_end

gui_app_start:
    incbin "build/gui.elf"
gui_app_end:

section .note.GNU-stack noalloc noexec nowrite progbits
