#include <stdint.h>
#include <stdio.h>

typedef struct {
    uint64_t tag;
    union { int64_t integer; double number; } payload;
} Value;

/* Defined in another translation unit so the C ABI is exercised. */
extern Value asm_echo(Value value);
extern int asm_check_c(void);

Value c_echo(Value value)
{
    return value;
}

int main(void)
{
    Value integer = asm_echo((Value){ .tag = 1, .payload.integer = INT64_MIN + 17 });
    Value number = asm_echo((Value){ .tag = 2, .payload.number = -1.25 });
    if (integer.tag != 1 || integer.payload.integer != INT64_MIN + 17 ||
        number.tag != 2 || number.payload.number != -1.25 || !asm_check_c())
        return 1;
    puts("value calls passed");
    return 0;
}
