#include <stdint.h>
#include <stdio.h>

typedef struct {
    uint64_t tag;
    union { int64_t integer; double number; } payload;
} Value;

typedef struct {
    uint64_t first, second, third;
} Triple;

_Static_assert(sizeof(Triple) == 24, "Triple must occupy three eightbytes");

/* Defined in another translation unit so the C ABI is exercised. */
extern Value asm_echo(Value value);
extern int asm_check_c(void);
extern unsigned int asm_entry_alignment(void);
extern uint64_t asm_take_triple(Triple value, uint64_t marker);
extern int asm_check_c_memory(void);

Value c_echo(Value value)
{
    return value;
}

Triple c_shift_triple(Triple value, uint64_t marker)
{
    return (Triple){value.second + marker, value.third + marker, value.first + marker};
}

int main(void)
{
    Value integer = asm_echo((Value){ .tag = 1, .payload.integer = INT64_MIN + 17 });
    Value number = asm_echo((Value){ .tag = 2, .payload.number = -1.25 });
    if (integer.tag != 1 || integer.payload.integer != INT64_MIN + 17 ||
        number.tag != 2 || number.payload.number != -1.25 || !asm_check_c())
        return 1;
    puts("value calls passed");
    if (asm_entry_alignment() != 8) {
        fputs("wrong SysV stack alignment at function entry\n", stderr);
        return 1;
    }
    puts("function entry stack alignment passed");
    if (asm_take_triple((Triple){2, 3, 5}, 7) != 84) {
        fputs("wrong SysV by-value stack argument or marker register\n", stderr);
        return 1;
    }
    puts("by-value MEMORY argument passed");
    if (!asm_check_c_memory()) {
        fputs("wrong SysV stack argument or hidden result pointer\n", stderr);
        return 1;
    }
    puts("MEMORY argument and result passed");
    return 0;
}
