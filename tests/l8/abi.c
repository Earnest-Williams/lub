#define _GNU_SOURCE
#include <elf.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

struct Cell {
    uint64_t key;
    int16_t tag;
    uint32_t wide;
    const struct Cell *next;
};

struct Small {
    uint16_t lanes[3];
    bool flag;
};

typedef int64_t (*combine_fn)(int64_t, int64_t);

struct Hold {
    int64_t *slot;
    combine_fn combine;
};

_Static_assert(sizeof(struct Cell) == 24 && offsetof(struct Cell, wide) == 12 &&
               offsetof(struct Cell, next) == 16, "independent Cell layout");
_Static_assert(sizeof(struct Small) == 8 && _Alignof(struct Small) == 2 &&
               offsetof(struct Small, flag) == 6, "independent Small layout");
_Static_assert(sizeof(struct Hold) == 16, "independent Hold layout");

static const uint8_t *input_image;
static size_t input_size;

static void verify(bool okay, const char *description)
{
    if (!okay) {
        fprintf(stderr, "L8 ABI check failed: %s\n", description);
        exit(1);
    }
}

static const void *span(size_t start, size_t count)
{
    verify(start <= input_size && count <= input_size - start, "ELF table/file bounds");
    return input_image + start;
}

static const Elf64_Ehdr *map_image(const char *path)
{
    int fd = open(path, O_RDONLY);
    struct stat status;
    verify(fd >= 0 && fstat(fd, &status) == 0 &&
           status.st_size >= (off_t)sizeof(Elf64_Ehdr) &&
           status.st_size <= 4 * 1024 * 1024, "open admitted ELF");
    input_size = (size_t)status.st_size;
    input_image = mmap(NULL, input_size, PROT_READ, MAP_PRIVATE, fd, 0);
    verify(input_image != MAP_FAILED && close(fd) == 0, "read-only ELF mapping");
    const Elf64_Ehdr *header = span(0, sizeof(*header));
    verify(memcmp(header->e_ident, ELFMAG, SELFMAG) == 0 &&
           header->e_machine == EM_X86_64 && header->e_type == ET_EXEC &&
           header->e_phentsize == sizeof(Elf64_Phdr), "x86-64 ELF");
    const Elf64_Phdr *programs = span(header->e_phoff, header->e_phnum * sizeof(*programs));
    for (size_t i = 0; i < header->e_phnum; ++i) {
        const Elf64_Phdr *p = &programs[i];
        if (p->p_type != PT_LOAD)
            continue;
        verify(p->p_vaddr >= 0x60000000 && p->p_vaddr < 0x60400000 &&
               p->p_memsz && p->p_memsz <= 0x60400000 - p->p_vaddr &&
               !(p->p_vaddr & 4095) && p->p_filesz <= p->p_memsz &&
               (p->p_flags & (PF_X | PF_W)) != (PF_X | PF_W), "fixed admitted load mapping");
        void *address = (void *)(uintptr_t)p->p_vaddr;
        size_t bytes = (p->p_memsz + 4095) & ~(size_t)4095;
        void *mapped = mmap(address, bytes, PROT_READ | PROT_WRITE,
                            MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
        verify(mapped == address, "non-replacing test load");
        memcpy(mapped, span(p->p_offset, p->p_filesz), p->p_filesz);
        int permissions = PROT_READ;
        if (p->p_flags & PF_W) permissions |= PROT_WRITE;
        if (p->p_flags & PF_X) permissions |= PROT_EXEC;
        verify(mprotect(mapped, bytes, permissions) == 0, "final ELF permissions");
    }
    return header;
}

static uintptr_t lookup(const Elf64_Ehdr *header, const char *name)
{
    verify(header->e_shentsize == sizeof(Elf64_Shdr), "ELF section entries");
    const Elf64_Shdr *sections = span(header->e_shoff, header->e_shnum * sizeof(*sections));
    for (size_t i = 0; i < header->e_shnum; ++i) {
        const Elf64_Shdr *section = &sections[i];
        if (section->sh_type != SHT_SYMTAB)
            continue;
        verify(section->sh_link < header->e_shnum &&
               section->sh_entsize == sizeof(Elf64_Sym) &&
               section->sh_size % sizeof(Elf64_Sym) == 0, "ELF symbol table");
        const Elf64_Sym *symbols = span(section->sh_offset, section->sh_size);
        const Elf64_Shdr *names = &sections[section->sh_link];
        const char *labels = span(names->sh_offset, names->sh_size);
        for (size_t j = 0; j < section->sh_size / sizeof(*symbols); ++j) {
            const Elf64_Sym *entry = &symbols[j];
            if (ELF64_ST_TYPE(entry->st_info) != STT_FUNC ||
                entry->st_name >= names->sh_size ||
                !memchr(labels + entry->st_name, 0, names->sh_size - entry->st_name))
                continue;
            if (strcmp(labels + entry->st_name, name) == 0) {
                verify(entry->st_shndx < header->e_shnum, "defined function section");
                const Elf64_Shdr *text = &sections[entry->st_shndx];
                verify((text->sh_flags & (SHF_ALLOC | SHF_EXECINSTR)) ==
                       (SHF_ALLOC | SHF_EXECINSTR) &&
                       entry->st_value >= text->sh_addr &&
                       entry->st_value - text->sh_addr < text->sh_size, "function address");
                return (uintptr_t)entry->st_value;
            }
        }
    }
    verify(false, name);
    return 0;
}

static int64_t c_sub(int64_t a, int64_t b)
{
    return a - b;
}

/* Returns a u16 with garbage above it, as a caller may see from C. */
static uint64_t c_dirty16(uint64_t x)
{
    return UINT64_C(0xdeadbeefcafe0000) | (uint16_t)(x * 3);
}

int main(int argc, char **argv)
{
    verify(argc == 2, "usage: l8-abi ELF");
    const Elf64_Ehdr *header = map_image(argv[1]);
    int64_t (*narrow)(int8_t, int16_t, uint16_t, uint32_t, uint8_t) = (void *)lookup(header, "narrow");
    uint64_t (*narrow_raw)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t) = (void *)lookup(header, "narrow");
    uint16_t (*widen16)(int16_t) = (void *)lookup(header, "widen16");
    uint64_t (*widen16_raw)(uint64_t) = (void *)lookup(header, "widen16");
    uint64_t (*neg16_raw)(uint64_t) = (void *)lookup(header, "neg16");
    uint64_t (*big)(uint64_t, uint64_t) = (void *)lookup(header, "big");
    uint32_t (*upper)(uint32_t) = (void *)lookup(header, "upper");
    int64_t (*swap_in)(int64_t *, int64_t) = (void *)lookup(header, "swap_in");
    uint64_t (*walk)(const struct Cell *) = (void *)lookup(header, "walk");
    int64_t (*tags)(const struct Cell *, size_t) = (void *)lookup(header, "tags");
    void (*fill)(uint32_t *, size_t, uint32_t) = (void *)lookup(header, "fill");
    struct Small (*make_small)(uint16_t) = (void *)lookup(header, "make_small");
    uint32_t (*sum_small)(struct Small) = (void *)lookup(header, "sum_small");
    int64_t (*apply)(combine_fn, int64_t, int64_t) = (void *)lookup(header, "apply");
    uint32_t (*apply16)(uint16_t (*)(uint16_t), uint16_t) = (void *)lookup(header, "apply16");
    int64_t (*maybe)(combine_fn, int64_t) = (void *)lookup(header, "maybe");
    combine_fn (*choose)(int32_t) = (void *)lookup(header, "choose");
    struct Hold (*make_hold)(int64_t *) = (void *)lookup(header, "make_hold");
    int64_t (*use_hold)(struct Hold, int64_t) = (void *)lookup(header, "use_hold");
    int16_t (*retag)(struct Cell *, int16_t) = (void *)lookup(header, "retag");

    verify(narrow(-128, -32768, 65535, UINT32_C(4294967295), 255) ==
           INT64_C(-128) - 32768 + 65535 + INT64_C(4294967295) + 255,
           "five narrow integer arguments");
    verify(narrow_raw(UINT64_C(0x12345678ffffff80), UINT64_C(0xffffffff00018000),
                      UINT64_C(0xfedcba980000ffff), UINT64_C(0x00000001ffffffff),
                      UINT64_C(0xaaaaaaaaaaaaa1ff)) ==
           (uint64_t)(INT64_C(-128) - 32768 + 65535 + INT64_C(4294967295) + 255),
           "callee ignores the bits above narrow arguments");
    verify(widen16(-1) == 65535 && (widen16_raw(UINT64_C(0xffffffffffffffff)) & 0xffffffff) == 0xffff,
           "u16 result zero-extended to 32 bits");
    verify((neg16_raw(UINT64_C(0x123400000000ffff)) & 0xffffffff) == 0xffffffff,
           "i16 result sign-extended to 32 bits");
    verify(big(UINT64_C(0x100000001), UINT64_C(0xffffffff)) == 0 &&
           big(UINT64_C(4294967296), UINT64_C(4294967297)) == UINT64_C(4294967297),
           "wrapping u64 arithmetic");
    verify(upper(1) == UINT32_C(0x80000001), "u32 bitwise result");

    int64_t cell_value = 40;
    verify(swap_in(&cell_value, -7) == 40 && cell_value == -7, "read and write through a pointer");

    struct Cell chain[3] = {
        { .key = 10, .tag = -1, .wide = 100, .next = &chain[1] },
        { .key = UINT64_C(0xffffffffffffff00), .tag = 2, .wide = 200, .next = &chain[2] },
        { .key = 5, .tag = -300, .wide = UINT32_C(4000000000), .next = NULL },
    };
    uint64_t expected = 0;
    for (int i = 0; i < 3; ++i)
        expected += chain[i].key + chain[i].wide + (uint64_t)(int64_t)chain[i].tag;
    verify(walk(chain) == expected && walk(NULL) == 0, "nullable pointer chain");
    verify(tags(chain, 3) == -299 && tags(chain + 1, 0) == 0, "view of records");

    uint32_t lanes[5] = {0};
    fill(lanes + 1, 3, UINT32_C(4294967290));
    verify(lanes[0] == 0 && lanes[1] == UINT32_C(4294967290) && lanes[3] == UINT32_C(4294967292) &&
           lanes[4] == 0, "mutable view of u32 stays within bounds");

    struct Small small = make_small(65000);
    verify(small.lanes[0] == 65000 && small.lanes[1] == 65001 && small.lanes[2] == 65002 &&
           small.flag, "array field in a register-class record result");
    verify(sum_small(small) == 195003, "array field in a register-class record argument");

    verify(apply(c_sub, 50, 8) == 42, "Lub calls a C function value");
    verify(apply16((uint16_t (*)(uint16_t))(void *)c_dirty16, 1000) == 3001,
           "Lub ignores the bits above a narrow result from an indirect call");
    verify(maybe(NULL, 9) == -1 && maybe(c_sub, 9) == 0, "nullable function value");
    combine_fn add = choose(0), mul = choose(1);
    verify(add(20, 22) == 42 && mul(6, 7) == 42 && add != mul, "C calls Lub function values");
    int64_t held = 6;
    struct Hold hold = make_hold(&held);
    verify(hold.slot == &held && hold.combine == mul, "pointer and function value record result");
    verify(use_hold(hold, 7) == 42, "pointer and function value record argument");
    hold.combine = c_sub;
    verify(use_hold(hold, 7) == -1, "function value from C inside a record");

    struct Cell lone = { .key = 1, .tag = 30000, .wide = UINT32_C(3000000000), .next = NULL };
    verify(retag(&lone, -30001) == -1 && lone.tag == -1 && lone.wide == UINT32_C(1705032704),
           "write narrow fields through a pointer");
    puts("L8 ABI: independent C caller passed");
    return 0;
}
