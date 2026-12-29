#include "paging.hpp"
#include "pmm.hpp"

namespace paging {

namespace {

constexpr uint64_t PAGE_HUGE = 1ull << 7;
constexpr uint64_t ADDR_MASK = 0x000FFFFFFFFFF000ull;

inline uint64_t read_cr3() {
    uint64_t value;
    asm volatile("mov %%cr3, %0" : "=r"(value));
    return value;
}

inline void invalidate_page(uintptr_t virt_addr) {
    asm volatile("invlpg (%0)" : : "r"(virt_addr) : "memory");
}

inline uint64_t* table_ptr(uint64_t phys_addr) {

    return reinterpret_cast<uint64_t*>(phys_addr);
}

uint64_t get_or_create_table(uint64_t* table, uint64_t index, uint64_t flags) {
    const uint64_t extra_flags = flags & ~ADDR_MASK & ~PAGE_HUGE & ~PAGE_NX;

    if (table[index] & PAGE_PRESENT) {
        table[index] |= (PAGE_WRITABLE | extra_flags);
        return table[index] & ADDR_MASK;
    }

    uintptr_t new_frame = pmm::alloc_frame();
    if (new_frame == 0) return 0;

    uint64_t* new_table = table_ptr(new_frame);
    for (int i = 0; i < 512; ++i) new_table[i] = 0;

    table[index] = new_frame | PAGE_PRESENT | PAGE_WRITABLE | extra_flags;
    return new_frame;
}

inline bool is_huge(uint64_t entry) {
    return (entry & PAGE_PRESENT) && (entry & PAGE_HUGE);
}

bool is_table_empty(uint64_t* table) {
    for (int i = 0; i < 512; ++i) {
        if (table[i] & PAGE_PRESENT) return false;
    }
    return true;
}

}

bool map_page_in(uint64_t pml4_phys, uintptr_t virt_addr, uintptr_t phys_addr, uint64_t flags) {
    if (virt_addr % 4096 != 0 || phys_addr % 4096 != 0) return false;

    uint64_t pml4_index = (virt_addr >> 39) & 0x1FF;
    uint64_t pdpt_index = (virt_addr >> 30) & 0x1FF;
    uint64_t pd_index   = (virt_addr >> 21) & 0x1FF;
    uint64_t pt_index   = (virt_addr >> 12) & 0x1FF;

    uint64_t* pml4 = table_ptr(pml4_phys);

    uint64_t pdpt_phys = get_or_create_table(pml4, pml4_index, flags);
    if (pdpt_phys == 0) return false;
    uint64_t* pdpt = table_ptr(pdpt_phys);

    if (is_huge(pdpt[pdpt_index])) return false;

    uint64_t pd_phys = get_or_create_table(pdpt, pdpt_index, flags);
    if (pd_phys == 0) return false;
    uint64_t* pd = table_ptr(pd_phys);

    if (is_huge(pd[pd_index])) return false;

    uint64_t pt_phys = get_or_create_table(pd, pd_index, flags);
    if (pt_phys == 0) return false;
    uint64_t* pt = table_ptr(pt_phys);

    pt[pt_index] = (phys_addr & ADDR_MASK) | (flags | PAGE_PRESENT);

    if (pml4_phys == (read_cr3() & ADDR_MASK)) {
        invalidate_page(virt_addr);
    }
    return true;
}

bool map_page(uintptr_t virt_addr, uintptr_t phys_addr, uint64_t flags) {
    return map_page_in(read_cr3() & ADDR_MASK, virt_addr, phys_addr, flags);
}

bool unmap_page(uintptr_t virt_addr) {
    if (virt_addr % 4096 != 0) return false;

    uint64_t pml4_index = (virt_addr >> 39) & 0x1FF;
    uint64_t pdpt_index = (virt_addr >> 30) & 0x1FF;
    uint64_t pd_index   = (virt_addr >> 21) & 0x1FF;
    uint64_t pt_index   = (virt_addr >> 12) & 0x1FF;

    uint64_t* pml4 = table_ptr(read_cr3() & ADDR_MASK);
    if (!(pml4[pml4_index] & PAGE_PRESENT)) return false;

    uint64_t pdpt_phys = pml4[pml4_index] & ADDR_MASK;
    uint64_t* pdpt = table_ptr(pdpt_phys);
    if (!(pdpt[pdpt_index] & PAGE_PRESENT) || is_huge(pdpt[pdpt_index])) return false;

    uint64_t pd_phys = pdpt[pdpt_index] & ADDR_MASK;
    uint64_t* pd = table_ptr(pd_phys);
    if (!(pd[pd_index] & PAGE_PRESENT) || is_huge(pd[pd_index])) return false;

    uint64_t pt_phys = pd[pd_index] & ADDR_MASK;
    uint64_t* pt = table_ptr(pt_phys);
    if (!(pt[pt_index] & PAGE_PRESENT)) return false;

    pt[pt_index] = 0;
    invalidate_page(virt_addr);

    if (is_table_empty(pt)) {
        pd[pd_index] = 0;
        pmm::free_frame(pt_phys);

        if (is_table_empty(pd)) {
            pdpt[pdpt_index] = 0;
            pmm::free_frame(pd_phys);

            if (is_table_empty(pdpt)) {
                pml4[pml4_index] = 0;
                pmm::free_frame(pdpt_phys);
            }
        }
    }

    return true;
}

bool protect_page(uintptr_t virt_addr, uint64_t new_flags) {
    if (virt_addr % 4096 != 0) return false;

    uint64_t pml4_index = (virt_addr >> 39) & 0x1FF;
    uint64_t pdpt_index = (virt_addr >> 30) & 0x1FF;
    uint64_t pd_index   = (virt_addr >> 21) & 0x1FF;
    uint64_t pt_index   = (virt_addr >> 12) & 0x1FF;

    uint64_t* pml4 = table_ptr(read_cr3() & ADDR_MASK);
    if (!(pml4[pml4_index] & PAGE_PRESENT)) return false;

    uint64_t* pdpt = table_ptr(pml4[pml4_index] & ADDR_MASK);
    if (!(pdpt[pdpt_index] & PAGE_PRESENT) || is_huge(pdpt[pdpt_index])) return false;

    uint64_t* pd = table_ptr(pdpt[pdpt_index] & ADDR_MASK);
    if (!(pd[pd_index] & PAGE_PRESENT) || is_huge(pd[pd_index])) return false;

    uint64_t* pt = table_ptr(pd[pd_index] & ADDR_MASK);
    if (!(pt[pt_index] & PAGE_PRESENT)) return false;

    uint64_t phys = pt[pt_index] & ADDR_MASK;
    pt[pt_index] = phys | (new_flags & ~ADDR_MASK) | PAGE_PRESENT;
    invalidate_page(virt_addr);
    return true;
}

uint64_t create_address_space() {
    uint64_t kernel_pml4_phys = read_cr3() & ADDR_MASK;
    uint64_t* kernel_pml4 = table_ptr(kernel_pml4_phys);

    if (!(kernel_pml4[0] & PAGE_PRESENT)) return 0;
    uint64_t* kernel_pdpt = table_ptr(kernel_pml4[0] & ADDR_MASK);
    uint64_t kernel_space_pdpt_entry = kernel_pdpt[0];

    uintptr_t new_pml4_frame = pmm::alloc_frame();
    if (new_pml4_frame == 0) return 0;
    uintptr_t new_pdpt_frame = pmm::alloc_frame();
    if (new_pdpt_frame == 0) {
        pmm::free_frame(new_pml4_frame);
        return 0;
    }

    uint64_t* new_pml4 = table_ptr(new_pml4_frame);
    uint64_t* new_pdpt = table_ptr(new_pdpt_frame);
    for (int i = 0; i < 512; ++i) { new_pml4[i] = 0; new_pdpt[i] = 0; }

    new_pdpt[0] = kernel_space_pdpt_entry;
    new_pml4[0] = new_pdpt_frame | PAGE_PRESENT | PAGE_WRITABLE;

    // Kernel-only high-half mappings (index 256..511, e.g. the framebuffer
    // window) are shared with every address space, so kernel code executed
    // during a syscall (with the process CR3) can reach them.
    for (int i = 256; i < 512; ++i) new_pml4[i] = kernel_pml4[i];

    return new_pml4_frame;
}

void destroy_address_space(uint64_t pml4_phys) {
    uint64_t* pml4 = table_ptr(pml4_phys);
    if (!(pml4[0] & PAGE_PRESENT)) { pmm::free_frame(pml4_phys); return; }

    uint64_t* pdpt = table_ptr(pml4[0] & ADDR_MASK);

    for (int pdpt_i = 1; pdpt_i < 512; ++pdpt_i) {
        if (!(pdpt[pdpt_i] & PAGE_PRESENT) || is_huge(pdpt[pdpt_i])) continue;
        uint64_t* pd = table_ptr(pdpt[pdpt_i] & ADDR_MASK);

        for (int pd_i = 0; pd_i < 512; ++pd_i) {
            if (!(pd[pd_i] & PAGE_PRESENT) || is_huge(pd[pd_i])) continue;
            uint64_t* pt = table_ptr(pd[pd_i] & ADDR_MASK);

            for (int pt_i = 0; pt_i < 512; ++pt_i) {
                if ((pt[pt_i] & PAGE_PRESENT) && (pt[pt_i] & PAGE_OWNED)) {
                    pmm::free_frame(pt[pt_i] & ADDR_MASK);
                }
            }
            pmm::free_frame(pd[pd_i] & ADDR_MASK);
        }
        pmm::free_frame(pdpt[pdpt_i] & ADDR_MASK);
    }

    pmm::free_frame(pml4[0] & ADDR_MASK);
    pmm::free_frame(pml4_phys);
}

extern "C" uint8_t kernel_text_end;
extern "C" uint8_t kernel_rodata_end;
extern "C" uint8_t kernel_data_start;
extern "C" uint8_t kernel_bss_end;

bool protect_kernel_image() {
    uint64_t* pml4 = table_ptr(read_cr3() & ADDR_MASK);
    if (!(pml4[0] & PAGE_PRESENT)) return false;
    uint64_t* pdpt = table_ptr(pml4[0] & ADDR_MASK);
    if (!(pdpt[0] & PAGE_PRESENT) || is_huge(pdpt[0])) return false;
    uint64_t* pd = table_ptr(pdpt[0] & ADDR_MASK);
    if (!is_huge(pd[0])) return false;               // already split

    const uintptr_t text_start = 0x100000;
    const uintptr_t text_end = reinterpret_cast<uintptr_t>(&kernel_text_end);
    const uintptr_t rodata_end = reinterpret_cast<uintptr_t>(&kernel_rodata_end);
    const uintptr_t data_start = reinterpret_cast<uintptr_t>(&kernel_data_start);
    const uintptr_t bss_end = reinterpret_cast<uintptr_t>(&kernel_bss_end);
    // rodata must cross at least one page boundary so that the last code
    // page (which is R+X, hence read-only) cannot contain writable data.
    if (text_end <= text_start || rodata_end < text_end + 4096 || bss_end < rodata_end ||
        data_start < rodata_end || bss_end > 0x200000) return false;

    uintptr_t frame = pmm::alloc_frame();
    if (frame == 0) return false;
    uint64_t* pt = table_ptr(frame);

    // Sections are packed (no 4 KiB gaps): a page can straddle a section
    // boundary, so each page takes the permission of its most demanding
    // member. Code pages are R+X (never writable, W^X); the guard above
    // ensures a code page never co-maps data, so the remaining pages are
    // simply R+NX (rodata) or RW+NX (data/bss and empty tail).
    for (uint64_t i = 0; i < 512; ++i) {
        const uintptr_t a = static_cast<uintptr_t>(i) * 4096;
        const uintptr_t n = a + 4096;
        const bool has_code = a < text_end && n > text_start;
        const bool has_data = a < bss_end && n > data_start;
        const bool has_ro   = a < rodata_end && n > text_end;
        if (has_code)                 pt[i] = a | PAGE_PRESENT;
        else if (has_data)            pt[i] = a | PAGE_PRESENT | PAGE_WRITABLE | PAGE_NX;
        else if (has_ro)              pt[i] = a | PAGE_PRESENT | PAGE_NX;
        else                          pt[i] = a | PAGE_PRESENT | PAGE_WRITABLE | PAGE_NX;
    }

    asm volatile("" : : : "memory");
    pd[0] = frame | PAGE_PRESENT | PAGE_WRITABLE;
    asm volatile("mov %0, %%cr3" : : "r"(read_cr3()) : "memory");   // flush the old 2 MiB translation

    uint64_t cr0;
    asm volatile("mov %%cr0, %0" : "=r"(cr0));
    cr0 |= (1ull << 16);                                              // CR0.WP
    asm volatile("mov %0, %%cr0" : : "r"(cr0) : "memory");
    return true;
}

bool nx_enabled() {
    uint32_t lo, hi;
    asm volatile("rdmsr" : "=a"(lo), "=d"(hi) : "c"(0xC0000080u));
    return (lo & (1u << 11)) != 0;
}

uint64_t count_wx_pages(uint64_t pml4_phys) {
    uint64_t violations = 0;
    uint64_t* pml4 = table_ptr(pml4_phys);

    for (int a = 0; a < 512; ++a) {
        if (!(pml4[a] & PAGE_PRESENT)) continue;
        uint64_t* pdpt = table_ptr(pml4[a] & ADDR_MASK);
        for (int b = (a == 0 ? 1 : 0); b < 512; ++b) {   // slot 0/0 is the shared kernel map
            if (!(pdpt[b] & PAGE_PRESENT)) continue;
            if (is_huge(pdpt[b])) {
                if ((pdpt[b] & PAGE_WRITABLE) && !(pdpt[b] & PAGE_NX)) ++violations;
                continue;
            }
            uint64_t* pd = table_ptr(pdpt[b] & ADDR_MASK);
            for (int c = 0; c < 512; ++c) {
                if (!(pd[c] & PAGE_PRESENT)) continue;
                if (is_huge(pd[c])) {
                    if ((pd[c] & PAGE_WRITABLE) && !(pd[c] & PAGE_NX)) ++violations;
                    continue;
                }
                uint64_t* pt = table_ptr(pd[c] & ADDR_MASK);
                for (int d = 0; d < 512; ++d) {
                    if (!(pt[d] & PAGE_PRESENT)) continue;
                    if ((pt[d] & PAGE_WRITABLE) && !(pt[d] & PAGE_NX)) ++violations;
                }
            }
        }
    }
    return violations;
}

bool self_test() {
    if (!nx_enabled()) return false;

    // The kernel identity map: the first 2 MiB (kernel image) executable,
    // everything above (heap, stacks, frames) no-execute.
    {
        uint64_t* k_pml4 = table_ptr(read_cr3() & ADDR_MASK);
        uint64_t* k_pdpt = table_ptr(k_pml4[0] & ADDR_MASK);
        uint64_t* k_pd = table_ptr(k_pdpt[0] & ADDR_MASK);
        if (is_huge(k_pd[0])) {
            if (k_pd[0] & PAGE_NX) return false;      // not split: the 2 MiB page must at least be executable
        } else {
            uint64_t* kpt = table_ptr(k_pd[0] & ADDR_MASK);
            // .rodata is packed after .text, so the boundary pages are
            // mixed (and take code flags); sample a page fully inside each
            // section instead: the first code page, the page holding the
            // rodata tail (ends before the aligned .data), and .data.
            const uintptr_t text_page = 0x100000 / 4096;
            const uintptr_t ro_page = (reinterpret_cast<uintptr_t>(&kernel_rodata_end) & ~0xFFFULL) / 4096;
            const uintptr_t data_page = reinterpret_cast<uintptr_t>(&kernel_data_start) / 4096;
            if (ro_page * 4096 < 0x100000 || (ro_page + 1) * 4096 > reinterpret_cast<uintptr_t>(&kernel_data_start)) return false;  // sanity: ro_page must be a pure-rodata page
            if (!(kpt[text_page] & PAGE_PRESENT) || (kpt[text_page] & (PAGE_WRITABLE | PAGE_NX))) return false;  // code: R+X
            if ((kpt[ro_page] & (PAGE_WRITABLE)) || !(kpt[ro_page] & PAGE_NX)) return false;                      // rodata: R+NX
            if (!(kpt[data_page] & PAGE_WRITABLE) || !(kpt[data_page] & PAGE_NX)) return false;                   // data: RW+NX
            for (uint64_t i = 0; i < 512; ++i) {                                                                  // nothing is W+X
                if ((kpt[i] & PAGE_PRESENT) && (kpt[i] & PAGE_WRITABLE) && !(kpt[i] & PAGE_NX)) return false;
            }
            uint64_t cr0;
            asm volatile("mov %%cr0, %0" : "=r"(cr0));
            if (!(cr0 & (1ull << 16))) return false;                                                              // CR0.WP
        }
        for (int i = 1; i < 512; ++i) {
            if (!is_huge(k_pd[i]) || !(k_pd[i] & PAGE_NX)) return false;
        }
    }

    // count_wx_pages() must see a W+X mapping and clear it once fixed.
    {
        uint64_t space = create_address_space();
        if (space == 0) return false;
        uintptr_t f = pmm::alloc_frame();
        if (f == 0) { destroy_address_space(space); return false; }
        constexpr uintptr_t V = 0x50000000;
        bool ok = map_page_in(space, V, f, PAGE_PRESENT | PAGE_USER | PAGE_OWNED | PAGE_WRITABLE);
        ok = ok && count_wx_pages(space) == 1;
        ok = ok && map_page_in(space, V, f, PAGE_PRESENT | PAGE_USER | PAGE_OWNED | PAGE_WRITABLE | PAGE_NX);
        ok = ok && count_wx_pages(space) == 0;
        ok = ok && map_page_in(space, V, f, PAGE_PRESENT | PAGE_USER | PAGE_OWNED);
        ok = ok && count_wx_pages(space) == 0;
        destroy_address_space(space);
        if (!ok) return false;
    }


    constexpr uintptr_t TEST_VIRT = 0x40000000;
    constexpr uint32_t  TEST_PATTERN = 0xDEADC0DEu;

    uintptr_t frame = pmm::alloc_frame();
    if (frame == 0) return false;

    if (!map_page(TEST_VIRT, frame)) {
        pmm::free_frame(frame);
        return false;
    }

    volatile uint32_t* test_ptr = reinterpret_cast<volatile uint32_t*>(TEST_VIRT);
    *test_ptr = TEST_PATTERN;
    bool readback_ok = (*test_ptr == TEST_PATTERN);

    bool unmap_ok = unmap_page(TEST_VIRT);
    pmm::free_frame(frame);

    constexpr uintptr_t NX_TEST_VIRT = 0x40001000;
    uintptr_t nx_frame = pmm::alloc_frame();
    if (nx_frame == 0) return false;

    bool nx_ok = true;

    if (!map_page(NX_TEST_VIRT, nx_frame, PAGE_PRESENT | PAGE_WRITABLE | PAGE_NX)) {
        nx_ok = false;
    } else {
        uint64_t pml4_index = (NX_TEST_VIRT >> 39) & 0x1FF;
        uint64_t pdpt_index = (NX_TEST_VIRT >> 30) & 0x1FF;
        uint64_t pd_index   = (NX_TEST_VIRT >> 21) & 0x1FF;
        uint64_t pt_index   = (NX_TEST_VIRT >> 12) & 0x1FF;

        uint64_t* pml4 = table_ptr(read_cr3() & ADDR_MASK);
        uint64_t* pdpt = table_ptr(pml4[pml4_index] & ADDR_MASK);
        uint64_t* pd = table_ptr(pdpt[pdpt_index] & ADDR_MASK);
        uint64_t* pt = table_ptr(pd[pd_index] & ADDR_MASK);

        if (!(pt[pt_index] & PAGE_NX)) nx_ok = false;
        if (pml4[pml4_index] & PAGE_NX) nx_ok = false;
        if (pdpt[pdpt_index] & PAGE_NX) nx_ok = false;
        if (pd[pd_index] & PAGE_NX) nx_ok = false;

        if (!protect_page(NX_TEST_VIRT, PAGE_PRESENT)) {
            nx_ok = false;
        } else {
            if (pt[pt_index] & PAGE_NX) nx_ok = false;
            if (pt[pt_index] & PAGE_WRITABLE) nx_ok = false;
        }

        if (!unmap_page(NX_TEST_VIRT)) nx_ok = false;
    }
    pmm::free_frame(nx_frame);

    return readback_ok && unmap_ok && nx_ok;
}

}
