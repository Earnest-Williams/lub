#include <float.h>
#include <inttypes.h>
#include <stddef.h>
#include <stdio.h>

typedef struct {
    uint64_t tag;
    union { int64_t integer; double number; } payload;
} Value;

_Static_assert(sizeof(Value) == 16 && _Alignof(Value) == 8, "value layout");
_Static_assert(offsetof(Value, payload) == 8, "payload offset");
_Static_assert(sizeof(double) == 8 && FLT_RADIX == 2 && DBL_MANT_DIG == 53
               && DBL_MAX_EXP == 1024, "binary64 required");

static Value observe(Value value)
{
    const int64_t limit = INT64_C(1) << 53;
    if (value.payload.integer < -limit || value.payload.integer > limit)
        return (Value){ .tag = 0 };
    return (Value){ .tag = 2, .payload.number = (double)value.payload.integer };
}

int main(void)
{
    const int64_t limit = INT64_C(1) << 53;
    const int64_t cases[] = {INT64_MIN, -limit-2, -limit-1, -limit, 0,
                             limit, limit+1, limit+2, INT64_MAX};
    for (size_t i = 0; i < sizeof(cases)/sizeof(cases[0]); ++i) {
        Value original = { .tag = 1, .payload.integer = cases[i] };
        Value result = observe(original);
        printf("%" PRId64 " ", original.payload.integer);
        if (result.tag == 0)
            puts("range-error");
        else
            printf("%.0f\n", result.payload.number);
    }
    return 0;
}
