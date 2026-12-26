section .rodata

global demo_pie_hello_start
global demo_pie_hello_end

demo_pie_hello_start:
    incbin "build/demo_hello_pie.elf"
demo_pie_hello_end:

section .note.GNU-stack noalloc noexec nowrite progbits
