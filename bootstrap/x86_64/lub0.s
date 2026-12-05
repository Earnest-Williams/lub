# lub0: the Linux x86-64 bootstrap compiler for the S2 subset of Lub
# (docs/spec/bootstrap-subset.md). Reads one chunk on stdin and writes a
# static ELF executable on stdout.
#
# Registers held across the compiler: r12 = source cursor, r13 = source
# end, r14 = next output byte, r15d = pushes outstanding in the generated
# code (so calls can keep %rsp 16-byte aligned).
#
# Generated code is a stack machine: a value lives in rax (eax for i32 and
# bool), a pending left operand is pushed, locals live in 8-byte slots
# below rbp. Traps call a reporter in a fixed runtime prelude.
.intel_syntax noprefix
.global _start

.equ SOURCE_MAX, 1048575
.equ FUNCTIONS_MAX, 4096
.equ SLOTS_MAX, 128
.equ BLOCKS_MAX, 64
.equ DEPTH_MAX, 128
.equ T_I32, 1
.equ T_I64, 2
.equ T_BOOL, 3
.equ BASE, 0x400000
.equ CODE, 0x78                 # image offset of the runtime prelude
.equ K_CHECK, 1                 # operator kinds in the tables below
.equ K_PLAIN, 2
.equ K_HELPER, 3
.equ K_SHIFT, 4
.equ NOT_BEFORE_EQ, 0x80        # flag: '~' must not be followed by '='
# A function entry: name pointer, result type, parameter count and types,
# image offset of its code, and the chain of unresolved calls to it.
.equ F_NAME, 0
.equ F_RESULT, 8
.equ F_COUNT, 9
.equ F_PARAMS, 10
.equ F_ADDR, 16
.equ F_CHAIN, 20
.equ F_SIZE, 24

.section .text
_start:
    mov eax, 13                 # rt_sigaction(SIGPIPE, SIG_IGN, NULL, 8)
    mov edi, 13
    lea rsi, [rip + ignore_pipe]
    xor edx, edx
    mov r10d, 8
    syscall
    test rax, rax
    js io_error
    lea r12, [rip + source]
    mov r13, r12
read_input:
    xor eax, eax
    xor edi, edi
    mov rsi, r13
    lea rdx, [rip + source + SOURCE_MAX + 1]
    sub rdx, r13
    jz limit
    syscall
    cmp rax, -4
    je read_input
    test rax, rax
    js io_error
    jz compile
    add r13, rax
    jmp read_input
compile:
    lea rsi, [rip + elf_header]
    lea rdi, [rip + image]
    mov ecx, prelude_end - elf_header
    rep movsb
    mov r14, rdi
    call prepass
    # main must exist with the signature main(): i32.
    lea rdi, [rip + kw_main]
    lea r8, [rdi + 4]
    call find_function
    jz syntax
    cmp word ptr [rbx + F_RESULT], T_I32     # result i32, no parameters
    jne syntax
    mov byte ptr [rip + main_pass], 1
    lea r12, [rip + source]
    xor r15d, r15d
items:
    call skip
    cmp r12, r13
    jae link
    call function
    jmp items
link:
    lea rbx, [rip + functions]
    mov r10d, [rip + function_count]
1:  test r10d, r10d
    jz 2f
    mov eax, [rbx + F_CHAIN]
    mov edx, [rbx + F_ADDR]
    call patch_chain
    add rbx, F_SIZE
    dec r10d
    jmp 1b
2:  lea rdi, [rip + kw_main]
    lea r8, [rdi + 4]
    call find_function
    mov eax, [rbx + F_ADDR]
    sub eax, CODE + (call_main - prelude) + 5
    mov [rip + image + CODE + (call_main - prelude) + 1], eax
    lea rsi, [rip + image]
    mov rdx, r14
    sub rdx, rsi
    mov [rsi + 96], rdx        # PT_LOAD file and memory sizes
    mov [rsi + 104], rdx
write_output:
    mov eax, 1
    mov edi, 1
    syscall
    cmp rax, -4
    je write_output
    test rax, rax
    jle io_error
    add rsi, rax
    sub rdx, rax
    jne write_output
    xor edi, edi
    jmp exit

# Skim the whole chunk for "systems" and record each function signature
# before any body is compiled, so calls may refer forward.
prepass:
    lea r12, [rip + source]
1:  call skip
    cmp r12, r13
    jae 4f
    mov al, [r12]
    call idchar
    jnc 3f
    mov rdi, r12
2:  inc r12
    mov al, [r12]
    call idchar
    jc 2b
    lea rsi, [rip + kw_systems]
    call equal_word
    jne 1b
    lea rsi, [rip + kw_function]
    call expect
    call name
    mov r8, r12
    call find_function
    jnz syntax                   # duplicate
    mov eax, [rip + function_count]
    cmp eax, FUNCTIONS_MAX
    jae limit
    inc dword ptr [rip + function_count]
    imul eax, eax, F_SIZE
    lea rbx, [rip + functions]
    add rbx, rax
    mov [rbx + F_NAME], rdi
    call signature
    jmp 1b
3:  inc r12
    jmp 1b
4:  ret

# One function definition, starting at "systems".
function:
    mov [rip + function_start], r12
    lea rsi, [rip + kw_systems]
    call expect
    lea rsi, [rip + kw_function]
    call expect
    call name
    mov r8, r12
    call find_function
    mov [rip + current], rbx
    mov rax, r14
    lea rcx, [rip + image]
    sub rax, rcx
    mov [rbx + F_ADDR], eax
    xor eax, eax
    mov [rip + local_count], eax
    mov [rip + max_slots], eax
    mov [rip + block_depth], eax
    mov [rip + loop_depth], eax
    mov [rip + break_chain], eax
    mov [rip + last_return], eax
    lea rsi, [rip + prologue]   # push rbp; mov rbp, rsp; sub rsp, imm32
    mov ecx, 7
    call emit
    mov [rip + frame_site], r14
    xor eax, eax
    call emit4
    mov eax, 0xfc394c            # cmp rsp, r15; jae over a trap
    call emit3
    mov rbx, [rip + function_start]
    mov ecx, 6                   # stack exhausted
    mov eax, 0x0f73
    call trap_stub
    call signature
    call statements
    mov rbx, [rip + current]
    cmp byte ptr [rbx + F_RESULT], 0
    je 1f
    cmp dword ptr [rip + last_return], 0
    je syntax
1:  test eax, eax                # the body must end with "end"
    jnz syntax
    cmp byte ptr [rbx + F_RESULT], 0
    jne 2f
    mov eax, 0xc3c9             # leave; ret
    call emit2
2:  mov eax, [rip + max_slots]
    shl eax, 3
    add eax, 15
    and eax, -16
    mov rcx, [rip + frame_site]
    mov [rcx], eax
    ret

# "(" params ")" [":" type] for the function entry in rbx. The prepass
# records the types; the main pass binds parameters and spills them.
signature:
    push rbx
    lea rsi, [rip + tok_lparen]
    call expect
    mov dword ptr [rip + sig_count], 0
    lea rsi, [rip + tok_rparen]
    call accept
    je 5f
1:  cmp dword ptr [rip + sig_count], 6
    jae syntax
    call name
    push rdi
    push r12
    lea rsi, [rip + tok_colon]
    call expect
    call type_name
    pop r8
    pop rdi
    mov rbx, [rsp]
    mov ecx, [rip + sig_count]
    cmp byte ptr [rip + main_pass], 0
    jne 2f
    mov [rbx + rcx + F_PARAMS], al
    inc byte ptr [rbx + F_COUNT]
    jmp 3f
2:  call bind_param
3:  inc dword ptr [rip + sig_count]
    lea rsi, [rip + tok_rparen]
    call accept
    je 5f
    lea rsi, [rip + tok_comma]
    call expect
    jmp 1b
5:  lea rsi, [rip + tok_colon]
    call accept
    jne 6f
    call type_name
    mov rbx, [rsp]
    cmp byte ptr [rip + main_pass], 0
    jne 6f
    mov [rbx + F_RESULT], al
6:  pop rbx
    ret

# Bind parameter ecx (name rdi..r8, type eax) and spill its register.
bind_param:
    push rax
    push rcx
    call find_function
    jnz syntax
    call find_local
    jnz syntax
    pop rcx
    pop rax
    push rcx
    call new_local               # edx = slot index
    pop rcx
    lea rsi, [rip + spills]
    lea rsi, [rsi + rcx*4]
    mov ecx, 3
    call emit
    jmp emit_disp

# Add local rdi (type and flags in al); return its index in edx.
new_local:
    mov edx, [rip + local_count]
    cmp edx, SLOTS_MAX
    jae limit
    lea rcx, [rip + local_names]
    mov [rcx + rdx*8], rdi
    lea rcx, [rip + local_info]
    mov [rcx + rdx], al
    inc dword ptr [rip + local_count]
    mov ecx, [rip + local_count]
    cmp ecx, [rip + max_slots]
    jbe 1f
    mov [rip + max_slots], ecx
1:  ret

# Emit the rbp displacement of slot edx: -8 * (edx + 1).
emit_disp:
    lea eax, [rdx + 1]
    shl eax, 3
    neg eax
    jmp emit4

# Statements until a block terminator. Returns eax = 0 for "end", 1 for
# "else", 2 for "elseif" (consumed), or 3 when none follows.
statements:
    call terminator
    cmp eax, 3
    jne 9f
    call skip
    mov al, [r12]
    call name_start
    jnc 8f
    mov rdi, r12
    call identifier
    lea rsi, [rip + kw_return]
    call equal_word
    je st_return
    lea rsi, [rip + kw_break]
    call equal_word
    je st_break
    lea rsi, [rip + kw_local]
    call equal_word
    je st_local
    lea rsi, [rip + kw_if]
    call equal_word
    je st_if
    lea rsi, [rip + kw_while]
    call equal_word
    je st_while
    call reserved
    je syntax
    mov r8, r12
    push rdi
    push r8
    lea rsi, [rip + tok_lparen]
    call accept
    pop r8
    pop rdi
    jne st_assign
    call find_function           # call statement; any result is dropped
    jz syntax
    call compile_call
    jmp statements
8:  mov eax, 3
9:  ret

st_assign:
    call find_local
    jz syntax
    lea rcx, [rip + local_info]
    movzx eax, byte ptr [rcx + rdx]
    test al, 0x10                # parameters are immutable
    jz syntax
    and eax, 15
    push rdx
    push rax
    lea rsi, [rip + tok_equals]
    call expect
    pop rax
    call expr_check
    pop rdx
    call store_local
    jmp statements

st_local:
    call name
    mov r8, r12
    call find_function
    jnz syntax
    call find_local
    jnz syntax
    cmp dword ptr [rip + local_count], SLOTS_MAX
    jae limit
    push rdi
    xor eax, eax
    push rax
    lea rsi, [rip + tok_colon]
    call accept
    jne 1f
    call type_name
    mov [rsp], rax
1:  lea rsi, [rip + tok_equals]
    call expect
    pop rax
    call expr_check
    pop rdi
    push rax
    or al, 0x10
    call new_local
    pop rax
    call store_local
    jmp statements

st_return:
    call terminator
    mov rbx, [rip + current]
    cmp eax, 3
    je 1f
    cmp byte ptr [rbx + F_RESULT], 0
    jne syntax
    push rax
    jmp 2f
1:  movzx eax, byte ptr [rbx + F_RESULT]
    test eax, eax
    jz syntax
    call expr_check
    call terminator
    cmp eax, 3
    je syntax
    push rax
2:  mov eax, 0xc3c9             # leave; ret
    call emit2
    cmp dword ptr [rip + block_depth], 0
    jne 3f
    mov dword ptr [rip + last_return], 1
3:  pop rax
    ret

st_break:
    cmp dword ptr [rip + loop_depth], 0
    je syntax
    mov al, 0xe9
    call emit1
    lea rdx, [rip + break_chain]
    call emit_link
    call terminator
    cmp eax, 3
    je syntax
    ret

st_if:
    push 0                       # chain of jumps to the end
1:  mov eax, T_BOOL
    call expr_check
    call branch_if_false
    push rax
    lea rsi, [rip + kw_then]
    call expect
    call block
    cmp eax, 1
    je 2f
    cmp eax, 2
    je 2f
    test eax, eax
    jnz syntax
    pop rax
    call patch_here
    jmp 4f
2:  push rax
    mov al, 0xe9
    call emit1
    lea rdx, [rsp + 16]
    call emit_link
    pop rcx
    pop rax
    push rcx
    call patch_here
    pop rax
    cmp eax, 2
    je 1b
    call block
    test eax, eax
    jnz syntax
4:  pop rax
    mov rdx, r14
    lea rcx, [rip + image]
    sub rdx, rcx
    call patch_chain
    jmp statements

st_while:
    push qword ptr [rip + break_chain]
    mov dword ptr [rip + break_chain], 0
    push r14
    mov eax, T_BOOL
    call expr_check
    call branch_if_false
    push rax
    lea rsi, [rip + kw_do]
    call expect
    inc dword ptr [rip + loop_depth]
    call block
    dec dword ptr [rip + loop_depth]
    test eax, eax
    jnz syntax
    mov al, 0xe9
    call emit1
    mov rax, [rsp + 8]
    sub rax, r14
    sub eax, 4
    call emit4
    pop rax
    call patch_here
    mov eax, [rip + break_chain]
    mov rdx, r14
    lea rcx, [rip + image]
    sub rdx, rcx
    call patch_chain
    add rsp, 8
    pop rax
    mov [rip + break_chain], eax
    jmp statements

# test eax, eax; jz rel32. Returns the address of the rel32 field in rax.
branch_if_false:
    mov eax, 0x840fc085
    call emit4
    mov rax, r14
    add r14, 4
    ret

block:
    inc dword ptr [rip + block_depth]
    cmp dword ptr [rip + block_depth], BLOCKS_MAX
    ja limit
    push qword ptr [rip + local_count]
    call statements
    pop rdx
    mov [rip + local_count], edx
    dec dword ptr [rip + block_depth]
    ret

# If the next word is "end", "else" or "elseif", consume it and return 0, 1
# or 2 in eax. Otherwise consume nothing and return 3.
terminator:
    call skip
    mov al, [r12]
    call name_start
    jnc 9f
    push r12
    mov rdi, r12
    call identifier
    lea rsi, [rip + kw_end]
    call equal_word
    je 0f
    lea rsi, [rip + kw_else]
    call equal_word
    je 1f
    lea rsi, [rip + kw_elseif]
    call equal_word
    je 2f
    pop r12
9:  mov eax, 3
    ret
0:  pop rax
    xor eax, eax
    ret
1:  pop rax
    mov eax, 1
    ret
2:  pop rax
    mov eax, 2
    ret

# Arguments and call for the function entry in rbx, after its "(".
# Returns its result type in eax.
compile_call:
    push rbx
    push 0
    lea rsi, [rip + tok_rparen]
    call accept
    je 2f
1:  mov rbx, [rsp + 8]
    mov ecx, [rsp]
    movzx edx, byte ptr [rbx + F_COUNT]
    cmp ecx, edx
    jae syntax
    movzx eax, byte ptr [rbx + rcx + F_PARAMS]
    call expr_check
    call emit_push
    inc qword ptr [rsp]
    lea rsi, [rip + tok_rparen]
    call accept
    je 2f
    lea rsi, [rip + tok_comma]
    call expect
    jmp 1b
2:  pop rcx
    pop rbx
    movzx edx, byte ptr [rbx + F_COUNT]
    cmp ecx, edx
    jne syntax
    sub r15d, ecx
3:  test ecx, ecx                # pop arguments into rdi, rsi, ... in reverse
    jz 4f
    dec ecx
    push rcx
    lea rsi, [rip + arg_pops]
    lea rcx, [rcx + rcx*2]
    add rsi, rcx
    movzx ecx, byte ptr [rsi]
    inc rsi
    call emit
    pop rcx
    jmp 3b
4:  test r15d, 1
    jz 5f
    mov eax, 0x08ec8348          # sub rsp, 8
    call emit4
5:  mov al, 0xe8
    call emit1
    lea rdx, [rbx + F_CHAIN]
    call emit_link
    test r15d, 1
    jz 6f
    mov eax, 0x08c48348          # add rsp, 8
    call emit4
6:  movzx eax, byte ptr [rbx + F_RESULT]
    ret

# Expressions. Each routine takes the expected type in eax (0 for none)
# and returns the type of what it compiled in eax.
expr_check:
    push rax
    call or_level
    pop rcx
    test ecx, ecx
    jz 1f
    cmp eax, ecx
    jne syntax
1:  ret

or_level:
    call and_level
1:  push rax
    lea rsi, [rip + kw_or]
    call accept
    pop rax
    jne 2f
    cmp eax, T_BOOL
    jne syntax
    mov eax, 0x850fc085          # test eax, eax; jnz rel32
    call emit4
    push r14
    add r14, 4
    mov eax, T_BOOL
    call and_level
    cmp eax, T_BOOL
    jne syntax
    pop rax
    call patch_here
    mov eax, T_BOOL
    jmp 1b
2:  ret

and_level:
    call cmp_level
1:  push rax
    lea rsi, [rip + kw_and]
    call accept
    pop rax
    jne 2f
    cmp eax, T_BOOL
    jne syntax
    call branch_if_false
    push rax
    mov eax, T_BOOL
    call cmp_level
    cmp eax, T_BOOL
    jne syntax
    pop rax
    call patch_here
    mov eax, T_BOOL
    jmp 1b
2:  ret

cmp_level:
    cmp eax, T_BOOL
    jne 1f
    xor eax, eax
1:  call bor_level
2:  push rax
    call skip
    lea rsi, [rip + cmp_ops]
    call match_op
    pop rdx
    jz 9f
    cmp edx, T_BOOL              # ordering needs integers, equality any type
    jne 3f
    cmp eax, 1
    jne syntax
3:  push rcx
    push rdx
    call emit_push
    mov eax, [rsp]
    call bor_level
    pop rdx
    cmp eax, edx
    jne syntax
    call pop_left
    cmp edx, T_I64
    jne 4f
    mov al, 0x48
    call emit1
4:  mov eax, 0xc839             # cmp eax, ecx
    call emit2
    mov al, 0x0f
    call emit1
    pop rax
    call emit1                   # setcc al
    mov eax, 0xb60fc0
    call emit3
    mov al, 0xc0                 # movzx eax, al
    call emit1
    mov eax, T_BOOL
    jmp 2b
9:  mov eax, edx
    ret

bor_level:
    lea rsi, [rip + bor_ops]
    lea rdx, [rip + bxor_level]
    jmp arith
bxor_level:
    lea rsi, [rip + bxor_ops]
    lea rdx, [rip + band_level]
    jmp arith
band_level:
    lea rsi, [rip + band_ops]
    lea rdx, [rip + shift_level]
    jmp arith
shift_level:
    lea rsi, [rip + shift_ops]
    lea rdx, [rip + add_level]
    jmp arith
add_level:
    lea rsi, [rip + add_ops]
    lea rdx, [rip + mul_level]
    jmp arith
mul_level:
    lea rsi, [rip + mul_ops]
    lea rdx, [rip + unary]
    jmp arith

# One left-associative level of integer operators: rsi = operator table,
# rdx = the next tighter level.
arith:
    push rsi
    push rdx
    call rdx
1:  push rax                     # stack: type, next, table
    call skip
    mov rbx, r12
    mov rsi, [rsp + 16]
    call match_op
    jz 9f
    cmp dword ptr [rsp], T_BOOL
    je syntax
    push rbx                     # stack: offset, type, next, table
    push rax                     # kind
    push rcx                     # code
    call emit_push
    mov eax, [rsp + 24]
    cmp dword ptr [rsp + 8], K_SHIFT
    jne 2f
    xor eax, eax
2:  call qword ptr [rsp + 32]
    mov edx, [rsp + 24]
    cmp dword ptr [rsp + 8], K_SHIFT
    je 3f
    cmp eax, edx
    jne syntax
    jmp 4f
3:  cmp eax, T_BOOL
    je syntax
4:  push rax                     # right operand's type
    call pop_left
    pop rax
    mov ecx, [rsp + 8]
    mov edx, [rsp + 24]
    mov rbx, [rsp + 16]
    cmp ecx, K_HELPER
    je 6f
    cmp ecx, K_SHIFT
    je 7f
    mov ecx, [rsp]
    call emit_op                 # checked or plain
    cmp dword ptr [rsp + 8], K_CHECK
    jne 8f
    lea ecx, [rdx + rdx*2 - 3]
    add ecx, [rsp]
    call overflow_stub
    jmp 8f
6:  mov eax, [rsp]               # // and %
    lea eax, [rdx + rax*2 - 1]
    call helper_call
    jmp 8f
7:  cmp eax, T_I32               # shifts: widen an i32 count
    jne 5f
    mov eax, 0xc96348
    call emit3
5:  mov eax, [rsp]
    lea eax, [rdx + rax*2 + 7]
    mov edx, [rsp + 24]
    call helper_call
8:  add rsp, 24
    pop rax
    jmp 1b
9:  pop rax
    add rsp, 16
    ret

# Emit operation ecx of the table op_codes for type edx.
emit_op:
    cmp edx, T_I64
    jne 1f
    mov al, 0x48
    call emit1
1:  lea rsi, [rip + op_codes]
    lea rsi, [rsi + rcx*4]
    movzx ecx, byte ptr [rsi]
    inc rsi
    jmp emit

# jno over a trap: mov edi, offset; mov esi, message ecx; jmp report.
# trap_stub takes the two-byte short jump over the trap in eax.
overflow_stub:
    mov eax, 0x0f71
trap_stub:
    call emit2
    mov al, 0xbf
    call emit1
    call source_offset
    call emit4
    mov al, 0xbe
    call emit1
    lea rsi, [rip + overflow_messages]
    mov eax, [rsi + rcx*4]
    call emit4
    mov al, 0xe9
    call emit1
    mov eax, CODE + (report - prelude)
    jmp emit_rel

# mov edi, offset of rbx; call runtime helper eax.
helper_call:
    push rax
    mov al, 0xbf
    call emit1
    call source_offset
    call emit4
    mov al, 0xe8
    call emit1
    pop rax
    lea rsi, [rip + helpers]
    mov eax, [rsi + rax*4]
    jmp emit_rel

# eax = rbx - start of source.
source_offset:
    lea rax, [rip + source]
    neg rax
    add rax, rbx
    ret

unary:
    inc dword ptr [rip + depth]
    cmp dword ptr [rip + depth], DEPTH_MAX
    ja limit
    push rax
    call skip
    pop rax
    mov cl, [r12]
    cmp cl, '-'
    je 3f
    cmp cl, '~'
    jne 1f
    cmp byte ptr [r12 + 1], '='
    je 2f
    inc r12
    call unary
    cmp eax, T_BOOL
    je syntax
    push rax
    mov edx, eax
    mov ecx, 9                   # not
    call emit_op
    pop rax
    jmp 9f
1:  push rax
    lea rsi, [rip + kw_not]
    call accept
    pop rax
    jne 2f
    mov eax, T_BOOL
    call unary
    cmp eax, T_BOOL
    jne syntax
    mov eax, 0x01f083            # xor eax, 1
    call emit3
    mov eax, T_BOOL
    jmp 9f
2:  call primary
    jmp 9f
3:  push r12
    inc r12
    push rax
    call skip
    pop rax
    mov cl, [r12]
    sub cl, '0'
    cmp cl, 9
    jbe 4f
    call unary
    cmp eax, T_BOOL
    je syntax
    pop rbx
    push rax
    mov edx, eax
    mov ecx, 10                  # neg
    call emit_op
    pop rdx
    push rdx
    lea ecx, [rdx + rdx*2 - 2]   # the '-' message for this type
    call overflow_stub
    pop rax
    jmp 9f
4:  pop rcx
    mov ecx, 1
    call literal
9:  dec dword ptr [rip + depth]
    ret

primary:
    mov cl, [r12]
    cmp cl, '('
    jne 1f
    inc r12
    call or_level
    push rax
    lea rsi, [rip + tok_rparen]
    call expect
    pop rax
    ret
1:  sub cl, '0'
    cmp cl, 9
    ja 2f
    xor ecx, ecx
    jmp literal
2:  push rax
    mov rdi, r12
    call identifier
    lea rsi, [rip + kw_true]
    call equal_word
    je p_true
    lea rsi, [rip + kw_false]
    call equal_word
    je p_false
    lea rsi, [rip + kw_i32]
    call equal_word
    je p_conv
    lea rsi, [rip + kw_i64]
    call equal_word
    je p_conv
    lea rsi, [rip + kw_quot]
    call equal_word
    je p_division
    lea rsi, [rip + kw_rem]
    call equal_word
    je p_division
    call reserved
    je syntax
    mov r8, r12
    push rdi
    push r8
    lea rsi, [rip + tok_lparen]
    call accept
    pop r8
    pop rdi
    jne 3f
    pop rax
    call find_function
    jz syntax
    cmp byte ptr [rbx + F_RESULT], 0
    je syntax
    jmp compile_call
3:  pop rax
    call find_local
    jz syntax
    lea rcx, [rip + local_info]
    movzx eax, byte ptr [rcx + rdx]
    and eax, 15
    jmp load_local

p_true:
    pop rax
    mov eax, 1
    jmp 1f
p_false:
    pop rax
    xor eax, eax
1:  push rax
    mov al, 0xb8
    call emit1
    pop rax
    call emit4
    mov eax, T_BOOL
    ret

# i32(x) and i64(x): rdi is the name; its second byte tells them apart.
p_conv:
    pop rax
    push rdi
    lea rsi, [rip + tok_lparen]
    call expect
    xor eax, eax
    call or_level
    cmp eax, T_BOOL
    je syntax
    push rax
    lea rsi, [rip + tok_rparen]
    call expect
    pop rax
    pop rbx
    cmp byte ptr [rbx + 1], '6'
    je 1f
    cmp eax, T_I64               # to i32
    jne 2f
    mov eax, 12
    call helper_call
2:  mov eax, T_I32
    ret
1:  cmp eax, T_I32               # to i64
    jne 3f
    mov eax, 0xc06348            # movsxd rax, eax
    call emit3
3:  mov eax, T_I64
    ret

# quot(a, b) and rem(a, b): rdi is the name.
p_division:
    pop rax
    push rdi
    push rax
    lea rsi, [rip + tok_lparen]
    call expect
    pop rax
    call or_level
    cmp eax, T_BOOL
    je syntax
    push rax
    call emit_push
    lea rsi, [rip + tok_comma]
    call expect
    mov eax, [rsp]
    call or_level
    cmp eax, [rsp]
    jne syntax
    lea rsi, [rip + tok_rparen]
    call expect
    call pop_left
    pop rdx
    pop rbx
    xor eax, eax
    cmp byte ptr [rbx], 'r'
    jne 1f
    mov eax, 2
1:  lea eax, [rax + rdx + 3]     # quot32 is helper 4
    push rdx
    call helper_call
    pop rax
    ret

# Integer literal at r12; ecx = 1 if a '-' preceded it; eax = expected.
literal:
    push rax
    push rcx
    xor ebx, ebx
    cmp byte ptr [r12], '0'
    jne 3f
    mov al, [r12 + 1]
    or al, 32
    cmp al, 'x'
    jne 3f
    add r12, 2
    mov rdi, r12
1:  movzx eax, byte ptr [r12]
    sub eax, '0'
    cmp eax, 9
    jbe 2f
    movzx eax, byte ptr [r12]
    or eax, 32
    sub eax, 'a'
    cmp eax, 5
    ja 5f
    add eax, 10
2:  mov rcx, rbx
    shr rcx, 60
    jnz syntax
    shl rbx, 4
    or rbx, rax
    inc r12
    jmp 1b
5:  cmp r12, rdi
    je syntax
    jmp 6f
3:  movzx ecx, byte ptr [r12]
    sub ecx, '0'
    cmp ecx, 9
    ja 6f
    mov rax, rbx
    mov edx, 10
    mul rdx
    jo syntax
    add rax, rcx
    jc syntax
    mov rbx, rax
    inc r12
    jmp 3b
6:  mov al, [r12]
    cmp al, '.'
    je syntax
    call idchar
    jc syntax
    pop rcx
    pop rax
    test eax, eax
    jnz 7f
    mov eax, T_I64
7:  cmp eax, T_BOOL
    je syntax
    mov rdx, 0x7fffffffffffffff
    cmp eax, T_I32
    jne 8f
    mov edx, 0x7fffffff
8:  add rdx, rcx
    cmp rbx, rdx
    ja syntax
    test ecx, ecx
    jz 9f
    neg rbx
9:  push rax
    cmp eax, T_I32
    jne 10f
    mov al, 0xb8                 # mov eax, imm32
    call emit1
    mov eax, ebx
    call emit4
    pop rax
    ret
10: movsxd rax, ebx
    cmp rax, rbx
    jne 11f
    mov eax, 0xc0c748            # mov rax, simm32
    call emit3
    mov eax, ebx
    call emit4
    pop rax
    ret
11: mov eax, 0xb848              # movabs rax, imm64
    call emit2
    mov [r14], rbx
    add r14, 8
    pop rax
    ret

# Load (or store) local edx of type eax; loads return the type in eax.
load_local:
    lea rsi, [rip + loads]
    jmp 1f
store_local:
    lea rsi, [rip + stores]
1:  push rax
    lea rsi, [rsi + rax*4 - 4]
    movzx ecx, byte ptr [rsi]
    inc rsi
    call emit
    call emit_disp
    pop rax
    ret

emit_push:
    mov al, 0x50                 # push rax
    inc r15d
    jmp emit1
# mov rcx, rax; pop rax: the right operand to rcx, the left back to rax.
pop_left:
    dec r15d
    mov eax, 0x58c18948
    jmp emit4

# Match an operator from the table at rsi (entries: two characters, kind,
# code; a zero byte ends it). On a match advance r12 and return eax = kind,
# ecx = code with ZF clear; otherwise ZF set.
match_op:
1:  mov al, [rsi]
    test al, al
    jz 9f
    cmp al, [r12]
    jne 2f
    mov dl, [rsi + 1]
    test dl, dl
    jz 3f
    cmp dl, [r12 + 1]
    jne 2f
    add r12, 2
    jmp 4f
3:  test byte ptr [rsi + 2], NOT_BEFORE_EQ
    jz 5f
    cmp byte ptr [r12 + 1], '='
    je 2f
5:  inc r12
4:  movzx eax, byte ptr [rsi + 2]
    and eax, 0x7f
    movzx ecx, byte ptr [rsi + 3]
    test rsp, rsp
9:  ret
2:  add rsi, 4
    jmp 1b

# Lexical helpers.
# Skip ASCII whitespace and line comments. The zero sentinel ends the input.
skip:
    mov al, [r12]
    cmp al, 32
    je 3f
    cmp al, 9
    jb 1f
    cmp al, 13
    jbe 3f
1:  cmp word ptr [r12], 0x2d2d
    jne 4f
    lea rdx, [r12 + 2]           # long comments are outside the subset
    cmp byte ptr [rdx], '['
    jne 2f
5:  inc rdx
    cmp byte ptr [rdx], '='
    je 5b
    cmp byte ptr [rdx], '['
    je syntax
2:  inc r12
    cmp r12, r13
    je 4f
    cmp byte ptr [r12], 10
    je 3f
    cmp byte ptr [r12], 13
    jne 2b
3:  inc r12
    jmp skip
4:  ret

# Carry set for an ASCII name byte; name_start also excludes digits.
idchar:
    cmp al, '_'
    je 1f
    cmp al, '0'
    jb 2f
    cmp al, '9'
    jbe 1f
    or al, 32
    cmp al, 'a'
    jb 2f
    cmp al, 'z'
    ja 2f
1:  stc
    ret
2:  clc
    ret
name_start:
    cmp al, '0'
    jb idchar
    cmp al, '9'
    ja idchar
    clc
    ret

# Read a name at r12 into rdi..r12.
identifier:
    mov al, [r12]
    call name_start
    jnc syntax
1:  inc r12
    mov al, [r12]
    call idchar
    jc 1b
    ret
# A name that is not reserved.
name:
    call skip
    mov rdi, r12
    call identifier
    call reserved
    je syntax
    ret
# ZF set if rdi..r12 is a reserved word.
reserved:
    lea rsi, [rip + reserved_words]
1:  call equal_word
    je 2f
    cmp byte ptr [rsi], 0
    jne 1b
    test rsp, rsp
2:  ret

type_name:
    call skip
    mov rdi, r12
    call identifier
    mov eax, T_I32
    lea rsi, [rip + kw_i32]
    call equal_word
    je 1f
    mov eax, T_I64
    lea rsi, [rip + kw_i64]
    call equal_word
    je 1f
    mov eax, T_BOOL
    lea rsi, [rip + kw_bool]
    call equal_word
    jne syntax
1:  ret

# Compare the name rdi..r12 with the NUL-terminated word at rsi. Advance
# rsi past the word. Return ZF on match. Preserve rdi and eax.
equal_word:
    push rax
    mov rdx, rdi
    xor ecx, ecx
1:  lodsb
    test al, al
    jz 3f
    cmp rdx, r12
    jae 2f
    cmp al, [rdx]
    je 4f
2:  mov ecx, 1
4:  inc rdx
    jmp 1b
3:  pop rax
    cmp rdx, r12
    jne 5f
    test ecx, ecx
5:  ret

# Consume the token at rsi if it is next; ZF set when consumed. A token
# that starts with a name byte must not be followed by one. On success rsi
# points past the token.
accept:
    call skip
    mov rdi, r12
    mov dl, [rsi]
1:  lodsb
    test al, al
    jz 2f
    cmp al, [rdi]
    jne 3f
    inc rdi
    jmp 1b
2:  mov al, dl
    call idchar
    jnc 4f
    mov al, [rdi]
    call idchar
    jc 3f
4:  mov r12, rdi
    xor eax, eax
    ret
3:  test rsp, rsp
    ret
expect:
    call accept
    jne syntax
    ret

# Compare the name rdi..r8 with the name at rdx. ZF set when equal.
same_name:
    mov rcx, rdi
1:  cmp rcx, r8
    je 2f
    mov al, [rcx]
    cmp al, [rdx]
    jne 3f
    inc rcx
    inc rdx
    jmp 1b
2:  mov al, [rdx]
    call idchar
    jc 4f
    xor eax, eax
3:  ret
4:  test rsp, rsp
    ret

# Function named rdi..r8: rbx = its entry with ZF clear, or ZF set.
find_function:
    lea rbx, [rip + functions]
    mov r9d, [rip + function_count]
1:  test r9d, r9d
    jz 3f
    mov rdx, [rbx + F_NAME]
    call same_name
    je 2f
    add rbx, F_SIZE
    dec r9d
    jmp 1b
2:  test rbx, rbx
3:  ret

# Local named rdi..r8: edx = its index with ZF clear, or ZF set.
find_local:
    xor r9d, r9d
1:  cmp r9d, [rip + local_count]
    je 3f
    lea rax, [rip + local_names]
    mov rdx, [rax + r9*8]
    call same_name
    je 2f
    inc r9d
    jmp 1b
2:  mov edx, r9d
    test rsp, rsp
3:  ret

# Output.
emit1:
    mov [r14], al
    inc r14
    ret
emit2:
    mov [r14], ax
    add r14, 2
    ret
emit3:
    mov [r14], eax
    add r14, 3
    ret
emit4:
    mov [r14], eax
    add r14, 4
    ret
emit:
    mov rdi, r14
    rep movsb
    mov r14, rdi
    ret
# rel32 at r14 reaching image offset eax.
emit_rel:
    lea rcx, [rip + image]
    mov rdx, r14
    sub rdx, rcx
    add edx, 4
    sub eax, edx
    jmp emit4
# A rel32 field linked into the chain whose head (an image offset) is the
# dword at rdx. The field holds the previous head until it is patched.
emit_link:
    mov eax, [rdx]
    mov [r14], eax
    mov rax, r14
    lea rcx, [rip + image]
    sub rax, rcx
    mov [rdx], eax
    add r14, 4
    ret
# Point every rel32 in the chain eax at image offset edx.
patch_chain:
    lea rcx, [rip + image]
1:  test eax, eax
    jz 2f
    mov r8d, [rcx + rax]
    mov r9d, edx
    sub r9d, eax
    sub r9d, 4
    mov [rcx + rax], r9d
    mov eax, r8d
    jmp 1b
2:  ret
# Point the rel32 at address rax at r14.
patch_here:
    mov rcx, r14
    sub rcx, rax
    sub ecx, 4
    mov [rax], ecx
    ret

# Diagnostics: the message, " at byte ", the offset of r12, a newline.
syntax:
    lea rsi, [rip + bad]
    mov ecx, bad_end - bad
    jmp fail
limit:
    lea rsi, [rip + full]
    mov ecx, full_end - full
fail:
    lea rdi, [rip + diagnostic]
    rep movsb
    lea rsi, [rip + at_byte]
    mov ecx, 9
    rep movsb
    lea rax, [rip + source]
    neg rax
    add rax, r12
    lea r8, [rip + diagnostic + 127]
    mov r9, r8
    mov ecx, 10
1:  xor edx, edx
    div rcx
    add dl, '0'
    mov [r8], dl
    dec r8
    test rax, rax
    jnz 1b
    lea rsi, [r8 + 1]
    mov rcx, r9
    sub rcx, r8
    rep movsb
    mov byte ptr [rdi], 10
    inc rdi
    lea rsi, [rip + diagnostic]
    mov rdx, rdi
    sub rdx, rsi
2:  mov eax, 1
    mov edi, 2
    syscall
    cmp rax, -4
    je 2b
    test rax, rax
    jle io_error
    add rsi, rax
    sub rdx, rax
    jne 2b
    mov edi, 1
    jmp exit
io_error:
    mov edi, 2
exit:
    mov eax, 60
    syscall

.section .rodata
.balign 8
ignore_pipe: .quad 1, 0, 0, 0
prologue: .byte 0x55, 0x48, 0x89, 0xe5, 0x48, 0x81, 0xec
kw_systems: .asciz "systems"
kw_function: .asciz "function"
kw_main: .asciz "main"
kw_return: .asciz "return"
kw_break: .asciz "break"
kw_local: .asciz "local"
kw_end: .asciz "end"
kw_if: .asciz "if"
kw_else: .asciz "else"
kw_elseif: .asciz "elseif"
kw_then: .asciz "then"
kw_while: .asciz "while"
kw_do: .asciz "do"
kw_and: .asciz "and"
kw_or: .asciz "or"
kw_not: .asciz "not"
kw_true: .asciz "true"
kw_false: .asciz "false"
kw_i32: .asciz "i32"
kw_i64: .asciz "i64"
kw_bool: .asciz "bool"
kw_quot: .asciz "quot"
kw_rem: .asciz "rem"
tok_lparen: .asciz "("
tok_rparen: .asciz ")"
tok_comma: .asciz ","
tok_colon: .asciz ":"
tok_equals: .asciz "="
reserved_words:
.asciz "and","break","do","else","elseif","end","false","for","function"
.asciz "goto","if","in","local","nil","not","or","repeat","return","then"
.asciz "true","until","while","continue","export","type","typeof"
.asciz "systems","static","struct","unsafe","as","error","try","defer"
.asciz "errdefer","bool","i8","i16","i32","i64","u8","u16","u32","u64"
.asciz "isize","usize","f32","f64","quot","rem","zero","size","align"
.asciz "offset","static_assert","must","bitcast","fma","view_from"
.asciz "sys_read","sys_write","sys_exit"
.byte 0
# Operator tables: two characters, kind, code.
cmp_ops:
.byte '=','=',T_I32,0x94, '~','=',T_I32,0x95
.byte '<','=',T_BOOL,0x9e, '>','=',T_BOOL,0x9d
.byte '<',0,T_BOOL,0x9c, '>',0,T_BOOL,0x9f, 0
bor_ops: .byte '|',0,K_PLAIN,7, 0
bxor_ops: .byte '~',0,K_PLAIN|NOT_BEFORE_EQ,8, 0
band_ops: .byte '&',0,K_PLAIN,6, 0
shift_ops: .byte '<','<',K_SHIFT,0, '>','>',K_SHIFT,1, 0
add_ops:
.byte '+','%',K_PLAIN,3, '-','%',K_PLAIN,4
.byte '+',0,K_CHECK,0, '-',0,K_CHECK,1, 0
mul_ops:
.byte '*','%',K_PLAIN,5, '*',0,K_CHECK,2
.byte '/','/',K_HELPER,0, '%',0,K_HELPER,1, 0
# Instructions on eax and ecx (a 0x48 prefix makes them 64-bit): length
# then bytes.
op_codes:
.byte 2,0x01,0xc8,0, 2,0x29,0xc8,0, 3,0x0f,0xaf,0xc1  # add, sub, imul
.byte 2,0x01,0xc8,0, 2,0x29,0xc8,0, 3,0x0f,0xaf,0xc1  # wrapping forms
.byte 2,0x21,0xc8,0, 2,0x09,0xc8,0, 2,0x31,0xc8,0     # and, or, xor
.byte 2,0xf7,0xd0,0, 2,0xf7,0xd8,0                    # not, neg
loads:                           # [rbp + disp32] by type
.byte 2,0x8b,0x85,0, 3,0x48,0x8b,0x85, 3,0x0f,0xb6,0x85
stores:
.byte 2,0x89,0x85,0, 3,0x48,0x89,0x85, 2,0x88,0x85,0
spills:                          # mov [rbp + disp32], rdi .. r9
.byte 0x48,0x89,0xbd,0, 0x48,0x89,0xb5,0, 0x48,0x89,0x95,0
.byte 0x48,0x89,0x8d,0, 0x4c,0x89,0x85,0, 0x4c,0x89,0x8d,0
arg_pops:                        # pop rdi .. r9: length then bytes
.byte 1,0x5f,0, 1,0x5e,0, 1,0x5a,0, 1,0x59,0, 2,0x41,0x58, 2,0x41,0x59
.balign 4
overflow_messages:
.long BASE + CODE + (m_add32 - prelude), BASE + CODE + (m_sub32 - prelude)
.long BASE + CODE + (m_mul32 - prelude), BASE + CODE + (m_add64 - prelude)
.long BASE + CODE + (m_sub64 - prelude), BASE + CODE + (m_mul64 - prelude)
.long BASE + CODE + (m_stack - prelude)
helpers:
.long CODE + (fdiv32 - prelude), CODE + (fdiv64 - prelude)
.long CODE + (fmod32 - prelude), CODE + (fmod64 - prelude)
.long CODE + (quot32 - prelude), CODE + (quot64 - prelude)
.long CODE + (rem32 - prelude), CODE + (rem64 - prelude)
.long CODE + (shl32 - prelude), CODE + (shl64 - prelude)
.long CODE + (sar32 - prelude), CODE + (sar64 - prelude)
.long CODE + (to_i32 - prelude)
bad: .ascii "lub0: invalid or unsupported source"
bad_end:
full: .ascii "lub0: bootstrap limit exceeded"
full_end:
at_byte: .ascii " at byte "

# The ELF header and program header, followed directly by the runtime
# prelude that every program starts with. Both are copied verbatim.
.balign 8
elf_header:
.byte 0x7f,69,76,70,2,1,1,0
.quad 0
.short 2,62
.long 1
.quad BASE + CODE,64,0
.long 0
.short 64,56,1,0,0,0
.long 1,5
.quad 0,BASE,BASE,0,0,4096
prelude:
    # r15 = the lowest %rsp a function may start with: half of
    # min(RLIMIT_STACK, 8 MiB) below the entry stack. Functions check it
    # on entry and never change it.
    sub rsp, 16
    mov qword ptr [rsp], 0x200000  # used if prlimit64 fails
    xor edi, edi
    mov esi, 3                   # RLIMIT_STACK
    xor edx, edx
    mov r10, rsp
    mov eax, 302                 # prlimit64(0, RLIMIT_STACK, NULL, &old)
    syscall
    mov rax, [rsp]
    add rsp, 16
    mov ecx, 0x800000
    cmp rax, rcx
    cmova rax, rcx
    shr rax, 1
    mov r15, rsp
    sub r15, rax
call_main:
    .byte 0xe8                   # call main (patched)
    .long 0
    mov edi, eax
    mov eax, 231                 # exit_group
    syscall
# Trap reporter: edi = source byte offset, rsi = message (a length byte,
# then text). Writes "lub0: <message> at byte <offset>" and exits 134.
report:
    mov r8, rsi                  # syscall preserves r8 and r9
    mov r9d, edi
    mov eax, 13                  # rt_sigaction(SIGPIPE, SIG_IGN, NULL, 8)
    mov edi, 13
    lea rsi, [rip + pipe_ignored]
    xor edx, edx
    mov r10d, 8
    syscall
    sub rsp, 128
    mov rdi, rsp
    lea rsi, [rip + trap_prefix]
    mov ecx, 6
    rep movsb
    movzx ecx, byte ptr [r8]
    lea rsi, [r8 + 1]
    rep movsb
    lea rsi, [rip + trap_at]
    mov ecx, 9
    rep movsb
    mov eax, r9d
    lea r10, [rsp + 127]
    mov r11, r10
    mov ecx, 10
1:  xor edx, edx
    div ecx
    add dl, '0'
    mov [r10], dl
    dec r10
    test eax, eax
    jnz 1b
    lea rsi, [r10 + 1]
    mov rcx, r11
    sub rcx, r10
    rep movsb
    mov byte ptr [rdi], 10
    inc rdi
    mov rdx, rdi
    sub rdx, rsp
    mov rsi, rsp
2:  mov eax, 1
    mov edi, 2
    syscall
    cmp rax, -4
    je 2b
    test rax, rax
    jle 3f
    add rsi, rax
    sub rdx, rax
    jnz 2b
3:  mov edi, 134                 # M1 trap status
    mov eax, 231                 # exit_group
    syscall
# Runtime helpers: left operand in rax, right in rcx, source offset in
# edi. Each returns its result in rax or traps.
fdiv32:
    test ecx, ecx
    jz z_fdiv
    cmp ecx, -1
    jne 1f
    neg eax
    jo o_fdiv32
    ret
1:  cdq
    idiv ecx
    test edx, edx
    jz 2f
    xor edx, ecx
    jns 2f
    dec eax
2:  ret
fdiv64:
    test rcx, rcx
    jz z_fdiv
    cmp rcx, -1
    jne 1f
    neg rax
    jo o_fdiv64
    ret
1:  cqo
    idiv rcx
    test rdx, rdx
    jz 2f
    xor rdx, rcx
    jns 2f
    dec rax
2:  ret
fmod32:
    test ecx, ecx
    jz z_fmod
    cmp ecx, -1
    jne 1f
    xor eax, eax
    ret
1:  cdq
    idiv ecx
    mov eax, edx
    test edx, edx
    jz 2f
    xor edx, ecx
    jns 2f
    add eax, ecx
2:  ret
fmod64:
    test rcx, rcx
    jz z_fmod
    cmp rcx, -1
    jne 1f
    xor eax, eax
    ret
1:  cqo
    idiv rcx
    mov rax, rdx
    test rdx, rdx
    jz 2f
    xor rdx, rcx
    jns 2f
    add rax, rcx
2:  ret
quot32:
    test ecx, ecx
    jz z_quot
    cmp ecx, -1
    jne 1f
    neg eax
    jo o_quot32
    ret
1:  cdq
    idiv ecx
    ret
quot64:
    test rcx, rcx
    jz z_quot
    cmp rcx, -1
    jne 1f
    neg rax
    jo o_quot64
    ret
1:  cqo
    idiv rcx
    ret
rem32:
    test ecx, ecx
    jz z_rem
    cmp ecx, -1
    jne 1f
    cmp eax, 0x80000000
    je o_rem32
    xor eax, eax
    ret
1:  cdq
    idiv ecx
    mov eax, edx
    ret
rem64:
    test rcx, rcx
    jz z_rem
    cmp rcx, -1
    jne 1f
    mov rdx, rax
    neg rdx
    jo o_rem64
    xor eax, eax
    ret
1:  cqo
    idiv rcx
    mov rax, rdx
    ret
shl32:
    cmp rcx, 32
    jae t_shl
    shl eax, cl
    ret
shl64:
    cmp rcx, 64
    jae t_shl
    shl rax, cl
    ret
sar32:
    cmp rcx, 32
    jae t_sar
    sar eax, cl
    ret
sar64:
    cmp rcx, 64
    jae t_sar
    sar rax, cl
    ret
to_i32:
    movsxd rcx, eax
    cmp rcx, rax
    je 1f
    lea rsi, [rip + m_conv32]
    jmp report
1:  ret
z_fdiv: lea rsi, [rip + m_zfdiv]
    jmp report
z_fmod: lea rsi, [rip + m_zfmod]
    jmp report
z_quot: lea rsi, [rip + m_zquot]
    jmp report
z_rem: lea rsi, [rip + m_zrem]
    jmp report
o_fdiv32: lea rsi, [rip + m_fdiv32]
    jmp report
o_fdiv64: lea rsi, [rip + m_fdiv64]
    jmp report
o_quot32: lea rsi, [rip + m_quot32]
    jmp report
o_quot64: lea rsi, [rip + m_quot64]
    jmp report
o_rem32: lea rsi, [rip + m_rem32]
    jmp report
o_rem64: lea rsi, [rip + m_rem64]
    jmp report
t_shl: lea rsi, [rip + m_shl]
    jmp report
t_sar: lea rsi, [rip + m_sar]
    jmp report
.macro message label, text
\label: .byte 9f - 8f
8: .ascii "\text"
9:
.endm
message m_add32, "i32 overflow '+'"
message m_sub32, "i32 overflow '-'"
message m_mul32, "i32 overflow '*'"
message m_fdiv32, "i32 overflow '//'"
message m_quot32, "i32 overflow 'quot'"
message m_rem32, "i32 overflow 'rem'"
message m_add64, "i64 overflow '+'"
message m_sub64, "i64 overflow '-'"
message m_mul64, "i64 overflow '*'"
message m_fdiv64, "i64 overflow '//'"
message m_quot64, "i64 overflow 'quot'"
message m_rem64, "i64 overflow 'rem'"
message m_zfdiv, "zero divisor '//'"
message m_zfmod, "zero divisor '%'"
message m_zquot, "zero divisor 'quot'"
message m_zrem, "zero divisor 'rem'"
message m_shl, "shift count '<<'"
message m_sar, "shift count '>>'"
message m_conv32, "conversion range 'i32'"
message m_stack, "stack exhausted"
trap_prefix: .ascii "lub0: "
trap_at: .ascii " at byte "
.balign 8
pipe_ignored: .quad 1, 0, 0, 0   # struct sigaction with SIG_IGN
prelude_end:

.section .bss
.balign 8
source: .skip SOURCE_MAX + 1
source_end: .skip 15             # zero sentinel after the input
.balign 8
functions: .skip FUNCTIONS_MAX * F_SIZE
function_count: .skip 4
local_count: .skip 4
max_slots: .skip 4
block_depth: .skip 4
loop_depth: .skip 4
depth: .skip 4
break_chain: .skip 4
last_return: .skip 4
sig_count: .skip 4
main_pass: .skip 4
.balign 8
current: .skip 8
frame_site: .skip 8
function_start: .skip 8
local_names: .skip SLOTS_MAX * 8
local_info: .skip SLOTS_MAX
diagnostic: .skip 128
.balign 16
image:
.skip prelude_end - elf_header
# Each consumed source byte emits fewer than 32 bytes, checks included.
.skip 32 * (SOURCE_MAX + 1) + 64
.section .note.GNU-stack,"",@progbits
