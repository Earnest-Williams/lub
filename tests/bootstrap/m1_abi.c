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

struct Reading {
    uint8_t tag;
    int32_t count;
    int64_t total;
};

struct __attribute__((packed)) Compact {
    uint8_t tag;
    int32_t count;
};

struct __attribute__((aligned(16))) AlignedReading {
    int64_t total;
};

struct MaybeReading {
    uint32_t tag;
    struct Reading value;
};

struct MaybeScore {
    uint32_t tag;
    int64_t value;
};

_Static_assert(sizeof(struct Reading) == 16 && _Alignof(struct Reading) == 8,
               "independent Reading layout");
_Static_assert(offsetof(struct Reading, count) == 4 &&
               offsetof(struct Reading, total) == 8, "field offsets");
_Static_assert(sizeof(struct Compact) == 5 && _Alignof(struct Compact) == 1 &&
               offsetof(struct Compact, count) == 1, "independent packed layout");
_Static_assert(sizeof(struct AlignedReading) == 16 &&
               _Alignof(struct AlignedReading) == 16, "aligned padding-only second eightbyte");
_Static_assert(sizeof(struct MaybeReading) == 24 &&
               offsetof(struct MaybeReading, value) == 8, "MEMORY error result");
_Static_assert(sizeof(struct MaybeScore) == 16 &&
               offsetof(struct MaybeScore, value) == 8, "register error result");

static const uint8_t *input_image;
static size_t input_size;

static void verify(bool okay, const char *description)
{
    if (!okay) {
        fprintf(stderr, "M1 ABI check failed: %s\n", description);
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

int main(int argc, char **argv)
{
    verify(argc == 2, "usage: m1-abi ELF");
    const Elf64_Ehdr *header = map_image(argv[1]);
    struct Reading (*make)(int32_t, int64_t) = (void *)lookup(header, "make_reading");
    struct MaybeReading (*check)(bool, struct Reading) = (void *)lookup(header, "check_reading");
    struct MaybeScore (*score)(bool, struct Reading) = (void *)lookup(header, "score_reading");
    struct Compact (*pack)(int32_t) = (void *)lookup(header, "pack_reading");
    int64_t (*compact)(struct Compact, int64_t) = (void *)lookup(header, "take_compact");
    int64_t (*aligned)(struct AlignedReading, int64_t) = (void *)lookup(header, "take_aligned");
    int64_t (*rollback)(int64_t, int64_t, int64_t, int64_t, int64_t, struct Reading, int64_t) =
        (void *)lookup(header, "rollback_reading");

    struct Reading value = make(-23, INT64_C(0x100000002));
    verify(value.tag == 6 && value.count == -23 && value.total == INT64_C(0x100000002),
           "two-register aggregate return and mixed scalar argument widths");
    uint8_t raw[sizeof(value)];
    memcpy(raw, &value, sizeof(raw));
    verify(raw[1] == 0 && raw[2] == 0 && raw[3] == 0, "zero-filled struct padding");
    struct MaybeReading checked = check(true, value);
    verify(checked.tag == 0 && checked.value.tag == 6 && checked.value.count == -23 &&
           checked.value.total == INT64_C(0x100000002), "hidden pointer return shifts both arguments");
    checked = check(false, value);
    verify(checked.tag == 1, "MEMORY error result has ordinary tag");
    struct MaybeScore scored = score(true, value);
    verify(scored.tag == 0 && scored.value == INT64_C(0xffffffeb), "register checked success");
    scored = score(false, value);
    verify(scored.tag == 1, "ordinary error propagation through try");
    struct Compact shortened = pack(-16);
    verify(shortened.tag == 3 && shortened.count == -16, "unaligned aggregate uses hidden result");
    verify(compact(shortened, 20) == 7, "MEMORY argument stays on stack and leaves RDI for the scalar");
    verify(aligned((struct AlignedReading){ .total = 17 }, 30) == 47,
           "padding-only eightbyte does not consume a register");
    verify(rollback(1, 2, 3, 4, 5, value, 7) == INT64_C(0x100000040),
           "register rollback puts whole aggregate on stack and leaves R9 for the final argument");
    puts("M1 ABI: independent C caller passed");
    return 0;
}
