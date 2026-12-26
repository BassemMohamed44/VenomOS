#pragma once

#include "../include/stdint.hpp"
#include "../include/stddef.hpp"

namespace elf {

constexpr uint8_t ELFMAG0 = 0x7F;
constexpr uint8_t ELFMAG1 = 'E';
constexpr uint8_t ELFMAG2 = 'L';
constexpr uint8_t ELFMAG3 = 'F';

constexpr uint8_t ELFCLASS64 = 2;
constexpr uint8_t ELFDATA2LSB = 1;

constexpr uint16_t ET_EXEC = 2;
constexpr uint16_t ET_DYN  = 3;   // PIE executable (only the relocatable kind is accepted)
constexpr uint16_t EM_X86_64 = 62;

constexpr uint32_t PT_NULL = 0;
constexpr uint32_t PT_LOAD = 1;
constexpr uint32_t PT_INTERP = 3;     // dynamic-linker path - never accepted (no dynamic linker)
constexpr uint32_t PT_PHDR = 6;       // metadata: location of the program-header table itself
constexpr uint32_t PT_DYNAMIC = 2;    // metadata: dynamic-section table
constexpr uint32_t PT_GNU_STACK = 0x6474e551;

constexpr uint32_t PF_EXEC  = 1 << 0;
constexpr uint32_t PF_WRITE = 1 << 1;
constexpr uint32_t PF_READ  = 1 << 2;
constexpr uint32_t PF_KNOWN_MASK = PF_EXEC | PF_WRITE | PF_READ;

constexpr uint64_t USER_SPACE_MIN = 0x40000000ull;
constexpr uint64_t USER_SPACE_MAX = 0x0000800000000000ull;

// Fixed load base for position-independent (ET_DYN) executables: their
// segments are linked near address 0 and the loader adds
// PIE_BASE - USER_SPACE_MIN to every segment and to the entry point. The
// base is page-aligned and far from the fixed 16MB process stack, so no
// PIE image can collide with it (USER_SPACE_MAX gives huge slack for the
// largest images).
constexpr uint64_t PIE_BASE = 0x800000000ull;   // 32 GiB

constexpr uint16_t MAX_LOAD_SEGMENTS = 16;

struct [[gnu::packed]] Elf64_Ehdr {
    uint8_t  e_ident[16];
    uint16_t e_type;
    uint16_t e_machine;
    uint32_t e_version;
    uint64_t e_entry;
    uint64_t e_phoff;
    uint64_t e_shoff;
    uint32_t e_flags;
    uint16_t e_ehsize;
    uint16_t e_phentsize;
    uint16_t e_phnum;
    uint16_t e_shentsize;
    uint16_t e_shnum;
    uint16_t e_shstrndx;
};

struct [[gnu::packed]] Elf64_Phdr {
    uint32_t p_type;
    uint32_t p_flags;
    uint64_t p_offset;
    uint64_t p_vaddr;
    uint64_t p_paddr;
    uint64_t p_filesz;
    uint64_t p_memsz;

    uint64_t p_align;
};

bool validate(const uint8_t* file, size_t file_size,
              const Elf64_Ehdr** out_header, const Elf64_Phdr** out_phdrs,
              uint16_t* out_phnum, const char** out_error);

// Addresses the loader must use after a successful validate(). ET_EXEC files
// load at their raw addresses. ET_DYN (PIE) files are linked near 0 and are
// re-placed at the fixed base PIE_BASE, which is the same delta added to
// every PT_LOAD segment and to the entry point. This is the single source of
// truth for that delta so the loader cannot drift from what validate()
// checked; callers must only run it on files validate() already accepted.
inline uint64_t relocation_delta(const Elf64_Ehdr* header) {
    return header->e_type == ET_DYN ? (PIE_BASE - USER_SPACE_MIN) : 0;
}

}
