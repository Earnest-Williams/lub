#define main l9_abi_main
#include "abi.c"
#undef main
#include <xmmintrin.h>
#include <sys/wait.h>
#include <signal.h>
#include <inttypes.h>

static unsigned short getcw(void) {
    unsigned short cw;
    __asm__ volatile("fnstcw %0" : "=m"(cw));
    return cw;
}
static void setcw(unsigned short cw) {
    __asm__ volatile("fldcw %0" : : "m"(cw) : "memory");
}
static uint32_t callback(void) { return ((uint32_t)getcw()<<16) | (_mm_getcsr() & ~63u); }
enum signature { U64_U64, U32_U32, I64_U32, I64_U64, U64_U32, U32_U64, I64_RESULT, SSE64, CALLBACK };
struct probe {
    const char *name, *fn;
    enum signature sig;
    uint32_t mx;
    unsigned short cw;
    uint64_t a, b, expected;
    int nan;
    int trap;
};
#define RN 0x1f80u
#define DOWN (RN|0x2000u)
#define UP (RN|0x4000u)
#define ZERO (RN|0x6000u)
#define CW 0x037fu
#define ONE 0x3ff0000000000000ULL
#define TWO 0x4000000000000000ULL
#define HALF_ULP 0x3ca0000000000000ULL
#define ONE32 0x3f800000u
#define HALF_ULP32 0x33800000u
#define P(n,f,s,m,c,a,b,e) {n,f,s,m,c,a,b,e,0,0}
#define N(n,f,s,m,c,a,b) {n,f,s,m,c,a,b,0,1,0}
#define T(n,f,s,m,c,a,b) {n,f,s,m,c,a,b,0,0,1}
static const struct probe probes[] = {
    P("f64 tie RN","add64",U64_U64,RN,CW,ONE,HALF_ULP,ONE),
    P("f64 tie upward","add64",U64_U64,UP,CW,ONE,HALF_ULP,ONE),
    P("f64 tie downward","add64",U64_U64,DOWN,CW,ONE,HALF_ULP,ONE),
    P("f64 tie toward zero","add64",U64_U64,ZERO,CW,ONE,HALF_ULP,ONE),
    P("f64 negative tie downward","add64",U64_U64,DOWN,CW,ONE|1ULL<<63,HALF_ULP|1ULL<<63,ONE|1ULL<<63),
    P("f32 tie upward","add32",U32_U32,UP,CW,ONE32,HALF_ULP32,ONE32),
    P("SSE ABI tie upward","abi_add",SSE64,UP,CW,ONE,HALF_ULP,ONE),
    P("f64 subtract downward","sub64",U64_U64,DOWN,CW,ONE,HALF_ULP,ONE-1), /* exact */
    P("f64 cancellation sign","sub64",U64_U64,DOWN,CW,ONE,ONE,0),
    P("f64 mul inexact upward","mul64",U64_U64,UP,CW,ONE+1,ONE+1,ONE+2),
    P("f64 div upward","div64",U64_U64,UP,CW,ONE,0x4024000000000000ULL,0x3fb999999999999aULL), /* RN rounds up */
    P("f64 div downward","div64",U64_U64,DOWN,CW,ONE,0x4024000000000000ULL,0x3fb999999999999aULL),
    P("f64 floor quotient downward","floor64",U64_U64,DOWN,CW,0x8000000000000001ULL,TWO,0x8000000000000000ULL),
    P("integer to f32 upward","int32",I64_U32,UP,CW,16777217,0,0x4b800000),
    P("integer to f64 upward","int64",I64_U64,UP,CW,9007199254740993ULL,0,0x4340000000000000ULL),
    P("f64 to f32 upward","narrow",U64_U32,UP,CW,0x3ff0000010000000ULL,0,ONE32),
    N("unmasked signaling NaN SSE","add64",U64_U64,RN&~0x80,CW,0x7ff0000000000001ULL,ONE),
    P("truncation upward","trunc64",I64_RESULT,UP,CW,0x3ff8000000000000ULL,0,1),
    P("unmasked truncation inexact","trunc64",I64_RESULT,RN&~0x1000,CW,0x3ff8000000000000ULL,0,1),
    T("checked conversion signaling NaN","trunc64",I64_RESULT,RN&~0x80,CW,0x7ff0000000000001ULL,0),
    P("f64 FTZ exact subnormal","mul64",U64_U64,RN|0x8000,CW,0x0010000000000000ULL,0x3fe0000000000000ULL,0x0008000000000000ULL),
    P("f32 FTZ exact subnormal","mul32",U32_U32,RN|0x8000,CW,0x00800000,0x3f000000,0x00400000),
    P("f64 DAZ input","add64",U64_U64,RN|0x40,CW,1,0,1),
    P("f32 DAZ comparison","lt32",U32_U32,RN|0x40,CW,0,1,1),
    P("f32 DAZ widening","widen",U32_U64,RN|0x40,CW,1,0,0x36a0000000000000ULL),
    P("unmasked divide by zero","div64",U64_U64,RN&~0x200,CW,ONE,0,0x7ff0000000000000ULL),
    N("unmasked invalid SSE","div64",U64_U64,RN&~0x80,CW,0,0),
    P("unmasked inexact SSE","add64",U64_U64,RN&~0x1000,CW,ONE,HALF_ULP,ONE),
    P("unmasked overflow SSE","mul64",U64_U64,RN&~0x400,CW,0x7fefffffffffffffULL,TWO,0x7ff0000000000000ULL),
    P("unmasked underflow SSE","div64",U64_U64,RN&~0x800,CW,1,TWO,0),
    P("unmasked denormal SSE","add64",U64_U64,RN&~0x100,CW,1,0,1),
    N("unmasked invalid x87 modulo","mod64",U64_U64,RN,CW&~1u,ONE,0),
    P("unmasked denormal x87 modulo","mod64",U64_U64,RN,CW&~2u,1,TWO,1),
    P("modulo x87 precision 24","mod64",U64_U64,RN,CW&~0x300u,0x3ff0000000000001ULL,TWO,0x3ff0000000000001ULL),
    P("modulo x87 rounding down","mod64",U64_U64,RN,CW|0x400,0x3ff0000000000001ULL,TWO,0x3ff0000000000001ULL),
    P("modulo SSE sign adjust down","mod64",U64_U64,DOWN,CW,0xbc90000000000000ULL,ONE,ONE),
    P("callback sees caller controls","callback_probe",CALLBACK,UP,CW|0x400,0,0,((uint32_t)(CW|0x400)<<16)|UP),
};
static int run(const Elf64_Ehdr *h, const struct probe *p) {
    uintptr_t fn=lookup(h,p->fn);
    unsigned oldmx=_mm_getcsr();
    unsigned short oldcw=getcw();
    __asm__ volatile("fnclex");
    setcw(p->cw);
    _mm_setcsr(p->mx);
    uint64_t got=0;
    switch (p->sig) {
    case U64_U64: got=((uint64_t(*)(uint64_t,uint64_t))fn)(p->a,p->b); break;
    case U32_U32: got=((uint32_t(*)(uint32_t,uint32_t))fn)(p->a,p->b); break;
    case I64_U32: got=((uint32_t(*)(int64_t,uint64_t))fn)(p->a,p->b); break;
    case I64_U64: got=((uint64_t(*)(int64_t,uint64_t))fn)(p->a,p->b); break;
    case U64_U32: got=((uint32_t(*)(uint64_t,uint64_t))fn)(p->a,p->b); break;
    case U32_U64: got=((uint64_t(*)(uint32_t,uint32_t))fn)(p->a,p->b); break;
    case I64_RESULT: got=(uint64_t)((int64_t(*)(uint64_t,uint64_t))fn)(p->a,p->b); break;
    case SSE64: {
        double a,b,r;
        memcpy(&a,&p->a,8); memcpy(&b,&p->b,8);
        r=((double(*)(double,double))fn)(a,b);
        memcpy(&got,&r,8);
        break;
    }
    case CALLBACK: got=((uint32_t(*)(uint32_t(*)(void)))fn)(callback); break;
    }
    unsigned mx=_mm_getcsr();
    unsigned short cw=getcw();
    __asm__ volatile("fnclex");
    setcw(oldcw);
    _mm_setcsr(oldmx);
    int value_ok=!p->trap && (p->nan ? ((got&0x7ff0000000000000ULL)==0x7ff0000000000000ULL && (got&0xfffffffffffffULL)) : got==p->expected);
    int control_ok=(mx&~63u)==(p->mx&~63u) && cw==p->cw;
    printf("%s: value=%s control=%s got=%016" PRIx64 " expected=%016" PRIx64 " mx=%04x cw=%04x\n", p->name,value_ok?"PASS":"FAIL",control_ok?"PASS":"FAIL",got,p->expected,mx,cw);
    return !(value_ok && control_ok);
}
int main(int argc,char **argv) {
    verify(argc==2,"usage: fenv ELF");
    const Elf64_Ehdr *h=map_image(argv[1]);
    setvbuf(stdout,NULL,_IONBF,0);
    int failed=0;
    for(size_t i=0;i<sizeof(probes)/sizeof(probes[0]);i++) {
        int diagnostic[2] = {-1,-1};
        if (probes[i].trap) verify(pipe(diagnostic)==0,"trap pipe");
        pid_t pid=fork(); verify(pid>=0,"fork");
        if(!pid) {
            if (probes[i].trap) {
                close(diagnostic[0]);
                verify(dup2(diagnostic[1],STDERR_FILENO)>=0,"trap stderr");
                close(diagnostic[1]);
            }
            _exit(run(h,&probes[i]));
        }
        int status; verify(waitpid(pid,&status,0)==pid,"wait");
        int trap_ok=0;
        if (probes[i].trap) {
            close(diagnostic[1]);
            char msg[256]={0};
            size_t used=0;
            ssize_t n;
            while (used<sizeof(msg)-1 &&
                   (n=read(diagnostic[0],msg+used,sizeof(msg)-1-used))>0) used+=(size_t)n;
            close(diagnostic[0]);
            const char prefix[]="lub1: conversion range 'i64' at byte ";
            trap_ok=used>sizeof(prefix) && !strncmp(msg,prefix,sizeof(prefix)-1);
        }
        if(WIFSIGNALED(status)){printf("%s: SIGNAL %d\n",probes[i].name,WTERMSIG(status)); failed++;}
        else if (probes[i].trap && trap_ok && WIFEXITED(status) && WEXITSTATUS(status)==134) printf("%s: PASS (Lub trap 134)\n",probes[i].name);
        else if(!WIFEXITED(status)||WEXITSTATUS(status)||probes[i].trap) failed++;
    }
    printf("%zu probes, %d failures\n",sizeof(probes)/sizeof(probes[0]),failed);
    return !!failed;
}
