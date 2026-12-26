; Stage 2: VBE/VESA probe (16-bit real mode, flat DS=ES=0).
;
; Queries the VBE BIOS for the 1024x768x32 linear-framebuffer mode WITHOUT
; switching the display mode: the VGA text console at 0xB8000 must stay
; readable (the regression tests and the shell depend on it), and QEMU
; disables the legacy text aperture once a linear graphics mode is active.
; The kernel switches the display on later via the VBE DISPI ports.
;
; Writes an 18-byte record at BOOTFB_ADDR for the kernel:
;   +0  dword magic 'VFB1'
;   +4  dword linear framebuffer physical address
;   +8  word  width
;   +10 word  height
;   +12 word  pitch (bytes per scanline)
;   +14 byte  bits per pixel
;   +15 byte  ok flag (1 = suitable mode found)
;   +16 word  VBE mode number

BOOTFB_ADDR   equ 0x8F00
VBE_INFO_BUF  equ 0x5000
VBE_MODE_BUF  equ 0x5400

setup_vbe:
    pusha
    pushf
    push es
    push fs

    xor ax, ax
    mov es, ax
    mov byte [es:BOOTFB_ADDR + 15], al
    mov dword [es:BOOTFB_ADDR], 0

    mov di, VBE_INFO_BUF
    mov cx, 256
    rep stosb

    mov ax, 0x4F00
    mov di, VBE_INFO_BUF
    int 0x10
    cmp ax, 0x004F
    jne .done
    cmp dword [es:VBE_INFO_BUF], 0x41534556     ; "VESA"
    jne .done

    mov ax, [es:VBE_INFO_BUF + 0x10]           ; mode list segment
    mov [vbe_seg], ax
    mov ax, [es:VBE_INFO_BUF + 0x0E]           ; mode list offset
    mov [vbe_cursor], ax

.next_mode:
    xor ax, ax
    mov es, ax
    mov ax, [vbe_seg]
    mov fs, ax
    mov si, [vbe_cursor]
    mov cx, [fs:si]
    cmp cx, 0xFFFF
    je .done
    add si, 2
    mov [vbe_cursor], si

    mov ax, 0x4F01
    mov di, VBE_MODE_BUF
    int 0x10
    cmp ax, 0x004F
    jne .next_mode

    xor ax, ax
    mov es, ax
    mov ax, [es:VBE_MODE_BUF]                  ; mode attributes
    and ax, 0x0091                             ; supported | graphics | linear fb
    cmp ax, 0x0091
    jne .next_mode
    cmp word [es:VBE_MODE_BUF + 0x12], 1024
    jne .next_mode
    cmp word [es:VBE_MODE_BUF + 0x14], 768
    jne .next_mode
    cmp byte [es:VBE_MODE_BUF + 0x19], 32
    jne .next_mode

    mov eax, [es:VBE_MODE_BUF + 0x28]          ; linear fb physical address
    test eax, eax
    jz .next_mode
    mov [es:BOOTFB_ADDR + 4], eax
    mov ax, [es:VBE_MODE_BUF + 0x12]
    mov [es:BOOTFB_ADDR + 8], ax
    mov ax, [es:VBE_MODE_BUF + 0x14]
    mov [es:BOOTFB_ADDR + 10], ax
    mov ax, [es:VBE_MODE_BUF + 0x10]
    mov [es:BOOTFB_ADDR + 12], ax
    mov byte [es:BOOTFB_ADDR + 14], 32
    mov [es:BOOTFB_ADDR + 16], cx              ; VBE mode number
    mov dword [es:BOOTFB_ADDR], 0x31424656     ; 'VFB1'
    mov byte [es:BOOTFB_ADDR + 15], 1

.done:
    pop fs
    pop es
    popf
    popa
    ret

vbe_seg    dw 0
vbe_cursor dw 0
