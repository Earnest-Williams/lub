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

struct Mix { int32_t a; float b; };
struct Flat2 { float x, y; };
struct Trio { float x, y, z; };
struct DI { double d; int64_t n; };
struct ID { int64_t n; double d; };
struct DD { double a, b; };
struct FI { float f; int32_t i; double d; };
struct Big3 { double a, b, c; };
struct Lanes { double v[2]; };
struct Tagged { uint8_t tag; float v[3]; };

_Static_assert(sizeof(struct Mix) == 8 && sizeof(struct Trio) == 12 && sizeof(struct FI) == 16 &&
               sizeof(struct Tagged) == 16 && offsetof(struct Tagged, v) == 4, "independent layouts");

static const uint8_t *input_image;
static size_t input_size;

static void verify(bool okay, const char *description)
{
    if (!okay) {
        fprintf(stderr, "L9 ABI check failed: %s\n", description);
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

static double c_combine(double a, float b)
{
    return a * 10.0 + (double)b;
}

static struct DD c_dd(struct DD v, double k)
{
    return (struct DD){ v.b * k, v.a * k };
}

static struct Trio c_trio(struct Trio v)
{
    return (struct Trio){ v.z, v.x * 2.0f, v.y * 4.0f };
}

int main(int argc, char **argv)
{
    verify(argc == 2, "usage: l9-abi ELF");
    const Elf64_Ehdr *header = map_image(argv[1]);
    double (*add_mixed)(double, int32_t, float, int64_t, double) = (void *)lookup(header, "add_mixed");
    double (*many)(double, double, double, double, double, double, double, double, double, int64_t) =
        (void *)lookup(header, "many");
    float (*half)(float) = (void *)lookup(header, "half");
    struct Mix (*mix)(struct Mix) = (void *)lookup(header, "mix");
    struct Flat2 (*flat)(struct Flat2, float) = (void *)lookup(header, "flat");
    struct Trio (*scale_trio)(struct Trio, float) = (void *)lookup(header, "scale_trio");
    struct ID (*swap_di)(struct DI) = (void *)lookup(header, "swap_di");
    struct DI (*swap_id)(struct ID) = (void *)lookup(header, "swap_id");
    double (*sum_dd)(struct DD) = (void *)lookup(header, "sum_dd");
    struct DD (*make_dd)(double, double) = (void *)lookup(header, "make_dd");
    struct FI (*mix_fi)(struct FI) = (void *)lookup(header, "mix_fi");
    struct Big3 (*big3)(struct Big3, double) = (void *)lookup(header, "big3");
    struct Lanes (*lanes)(struct Lanes) = (void *)lookup(header, "lanes");
    struct Tagged (*tagged)(struct Tagged) = (void *)lookup(header, "tagged");
    double (*rollback)(double, double, double, double, double, double, double, struct DD, double) =
        (void *)lookup(header, "rollback");
    double (*apply_f)(double (*)(double, float), double, float) = (void *)lookup(header, "apply_f");
    struct DD (*apply_dd)(struct DD (*)(struct DD, double), struct DD) = (void *)lookup(header, "apply_dd");
    float (*apply_trio)(struct Trio (*)(struct Trio), struct Trio) = (void *)lookup(header, "apply_trio");

    verify(add_mixed(0.25, -3, 1.5f, INT64_C(1) << 40, -0.125) ==
           0.25 - 3.0 + 1.5 + 1099511627776.0 - 0.125, "scalar f64, i32, f32, i64, f64 arguments");
    verify(many(1, 1, 1, 1, 1, 1, 1, 1, 0.5, 7) == 36.0 + 4.5 + 7.0, "ninth f64 on the stack");
    verify(half(-3.0f) == -1.5f, "f32 argument and result");
    struct Mix m = mix((struct Mix){ 41, 1.25f });
    verify(m.a == 42 && m.b == 2.5f, "i32 and f32 share an INTEGER eightbyte");
    struct Flat2 fl = flat((struct Flat2){ 1.0f, 2.0f }, 3.0f);
    verify(fl.x == 6.0f && fl.y == 3.0f, "two f32 in one SSE register");
    struct Trio t = scale_trio((struct Trio){ 1.0f, -2.0f, 0.5f }, 4.0f);
    verify(t.x == 4.0f && t.y == -8.0f && t.z == 2.0f, "three f32 in two SSE registers");
    struct ID id = swap_di((struct DI){ 1.25, -9 });
    verify(id.n == -8 && id.d == 1.75, "SSE then INTEGER argument, INTEGER then SSE result");
    struct DI di = swap_id((struct ID){ 100, 0.5 });
    verify(di.d == 2.0 && di.n == 99, "INTEGER then SSE argument, SSE then INTEGER result");
    verify(sum_dd((struct DD){ 5.5, 0.25 }) == 5.25, "two f64 in two SSE registers");
    struct DD dd = make_dd(1.0, -2.0);
    verify(dd.a == -2.0 && dd.b == 1.0, "two-SSE result");
    struct FI fi = mix_fi((struct FI){ 0.5f, 7, 10.0 });
    verify(fi.f == 1.5f && fi.i == 21 && fi.d == 2.5, "mixed f32 and i32 eightbyte then f64");
    struct Big3 b3 = big3((struct Big3){ 1.0, 2.0, 3.0 }, -2.0);
    verify(b3.a == -6.0 && b3.b == -4.0 && b3.c == -2.0, "MEMORY argument and result of f64");
    struct Lanes ln = lanes((struct Lanes){ { 3.0, 9.0 } });
    verify(ln.v[0] == 9.0 && ln.v[1] == 4.0, "f64 array field in SSE registers");
    struct Tagged tg = tagged((struct Tagged){ 7, { 1.0f, 2.0f, 3.0f } });
    verify(tg.tag == 8 && tg.v[0] == 3.0f && tg.v[1] == 2.0f && tg.v[2] == 0.0f,
           "u8 and f32 share an INTEGER eightbyte, two f32 in SSE");
    verify(rollback(1, 2, 3, 4, 5, 6, 7, (struct DD){ 0.5, 0.25 }, 3.0) ==
           28.0 + 50.0 + 250.0 + 30000.0, "two-SSE aggregate rolls back to the stack, final f64 in XMM7");
    verify(apply_f(c_combine, 4.0, 0.5f) == 41.5, "Lub calls C with f64 and f32");
    struct DD back = apply_dd(c_dd, (struct DD){ 1.5, -3.0 });
    verify(back.a == -5.0 && back.b == 4.0, "Lub calls C with a two-SSE aggregate both ways");
    verify(apply_trio(c_trio, (struct Trio){ 1.0f, 2.0f, 3.0f }) == 13.0f, "Lub calls C with three f32");
    puts("L9 ABI: independent C caller passed");
    return 0;
}
