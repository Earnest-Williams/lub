# Linux x86-64 bootstrap compiler. Read one Lub chunk on stdin, emit ELF on stdout.
# r12 = source cursor, r13 = source end, r14 = next output byte.
.intel_syntax noprefix
.global _start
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
.read:
    xor eax, eax
    xor edi, edi
    mov rsi, r13
    lea rdx, [rip + source_end]
    sub rdx, r13
    jz limit
    syscall
    cmp rax, -4
    je .read
    test rax, rax
    js io_error
    jz .parse
    add r13, rax
    jmp .read
.parse:
    lea rsi, [rip + elf_header]
    lea rdi, [rip + image]
    mov ecx, elf_header_end - elf_header
    rep movsb
    mov r14, rdi
    lea rsi, [rip + signature]
.next_word:
    call expect
    cmp byte ptr [rsi], 0
    jne .next_word
    # Reserve 256 bytes for up to 64 i32 locals.
    lea rsi, [rip + prologue]
    mov ecx, prologue_end - prologue
    call emit
.statement:
    call skip
    mov rbx, r12
    call identifier
    mov rdi, rbx
    lea rsi, [rip + kw_return]
    call equal_word
    je .return
    mov rdi, rbx
    lea rsi, [rip + kw_local]
    call equal_word
    je .declare
    lea rsi, [rip + kw_if]
    call equal_word
    je conditional
    lea rsi, [rip + kw_while]
    call equal_word
    je loop
    lea rsi, [rip + kw_end]
    call equal_word
    je block_end
    lea rsi, [rip + kw_else]
    call equal_word
    je block_else
    # Assignment to an existing local.
    call lookup
    je syntax
    inc eax
    push rax
    lea rsi, [rip + equals]
    call expect
    call expression
    pop rdx
    call store_slot
    jmp .statement
.declare:
    call skip
    mov rbx, r12
    call identifier
    mov rdi, rbx
    lea rsi, [rip + reserved]
.reserved:
    call equal_word
    je syntax
    cmp byte ptr [rsi], 0
    jne .reserved
    mov rdi, rbx
    call lookup
    jne syntax
    mov eax, dword ptr [rip + local_count]
    cmp eax, 64
    jae limit
    lea rdx, [rip + names]
    mov [rdx + rax*8], rbx
    lea rsi, [rip + decl_type]
    call expect
    call expect
    call expect
    call expression
    inc dword ptr [rip + local_count]
    mov edx, [rip + local_count]
    call store_slot
    jmp .statement
.return:
    call expression
    lea rsi, [rip + epilogue]
    mov ecx, epilogue_end - epilogue
    call emit
    cmp dword ptr [rip + block_depth], 0
    je .function_end
    call skip
    mov rdi, r12
    call identifier
    lea rsi, [rip + kw_else]
    call equal_word
    je block_else
    lea rsi, [rip + kw_end]
    call equal_word
    je block_end
    jmp syntax
.function_end:
    lea rsi, [rip + kw_end]
    call expect
    call skip
    cmp r12, r13
    jne syntax
    lea rsi, [rip + image]
    mov rdx, r14
    sub rdx, rsi
    mov [rsi + 96], rdx        # PT_LOAD file and memory sizes
    mov [rsi + 104], rdx
.write:
    mov eax, 1
    mov edi, 1
    syscall
    cmp rax, -4
    je .write
    test rax, rax
    jle io_error
    add rsi, rax
    sub rdx, rax
    jne .write
    xor edi, edi
    jmp exit

# Blocks leave their terminator in eax (0=end, 1=else) and release local slots.
block_end:
    xor eax, eax
    jmp finish_block
block_else:
    mov eax, 1
finish_block:
    cmp dword ptr [rip + block_depth], 0
    je syntax
    ret
block:
    inc dword ptr [rip + block_depth]
    cmp dword ptr [rip + block_depth], 64
    ja limit
    mov edx, [rip + local_count]
    push rdx
    call .statement
    pop rdx
    mov [rip + local_count], edx
    dec dword ptr [rip + block_depth]
    ret
store_slot:
    mov eax, 0x8589
    call emit2
    mov eax, edx
    neg eax
    shl eax, 2
    jmp emit4

conditional:
    call condition
    push rax                     # rel32 field for the false branch
    lea rsi, [rip + kw_then]
    call expect
    call block
    test eax, eax
    jz .patch_if
    mov al, 0xe9
    call emit1
    mov rdx, r14
    xor eax, eax
    call emit4
    pop rax
    push rdx
    call patch_here
    call block
    test eax, eax
    jnz syntax
.patch_if:
    pop rax
    call patch_here
    jmp .statement
loop:
    push r14                     # start of predicate
    call condition
    push rax
    lea rsi, [rip + kw_do]
    call expect
    call block
    test eax, eax
    jnz syntax
    pop rdx
    pop rax
    sub rax, r14
    sub eax, 5
    push rax
    mov al, 0xe9
    call emit1
    pop rax
    call emit4
    mov rax, rdx
    call patch_here
    jmp .statement
patch_here:
    mov rcx, r14
    sub rcx, rax
    sub ecx, 4
    mov [rax], ecx
    ret

# Emit a signed comparison and return the displacement field of its false jump.
condition:
    call expression
    call skip
    movzx edx, word ptr [r12]
    lea rsi, [rip + comparisons]
.search_op:
    movzx eax, byte ptr [rsi + 2]
    test eax, eax
    jz syntax
    cmp dl, [rsi]
    jne .next_op
    cmp byte ptr [rsi + 1], 0
    je .single_op
    cmp dh, [rsi + 1]
    jne .next_op
    inc r12
.single_op:
    inc r12
    push rax
    mov al, 0x50
    call emit1
    call expression
    lea rsi, [rip + compare_code]
    mov ecx, compare_end - compare_code
    call emit
    pop rax
    call emit1
    mov rdx, r14
    xor eax, eax
    call emit4
    mov rax, rdx
    ret
.next_op:
    add rsi, 3
    jmp .search_op

# Skip ASCII whitespace and line comments. The zero sentinel is outside the input.
skip:
    mov al, [r12]
    cmp al, 32
    je .advance
    cmp al, 9
    jb .comment
    cmp al, 13
    jbe .advance
.comment:
    cmp word ptr [r12], 0x2d2d
    jne .done
    # Long comments are outside this subset. Reject valid long-bracket openers.
    lea rdx, [r12 + 2]
    cmp byte ptr [rdx], '['
    jne .line
    inc rdx
.equals:
    cmp byte ptr [rdx], '='
    jne .bracket
    inc rdx
    jmp .equals
.bracket:
    cmp byte ptr [rdx], '['
    je syntax
.line:
    inc r12
    cmp r12, r13
    je .done
    cmp byte ptr [r12], 10
    je .advance
    cmp byte ptr [r12], 13
    jne .line
.advance:
    inc r12
    jmp skip
.done:
    ret

# Carry set for an ASCII identifier continuation byte.
idchar:
    cmp al, '_'
    je .yes
    cmp al, '0'
    jb .no
    cmp al, '9'
    jbe .yes
    or al, 32
    cmp al, 'a'
    jb .no
    cmp al, 'z'
    ja .no
.yes:
    stc
    ret
.no:
    clc
    ret
identifier:
    mov al, [r12]
    cmp al, '0'
    jb .first
    cmp al, '9'
    jbe syntax
.first:
    call idchar
    jnc syntax
.idnext:
    inc r12
    mov al, [r12]
    call idchar
    jc .idnext
    ret

# Compare the identifier rdi..r12 with the NUL-terminated word at rsi.
# Advance rsi past the word. Return ZF on match. Preserve rdi.
equal_word:
    mov rdx, rdi
    xor ecx, ecx
.eqloop:
    lodsb
    test al, al
    jz .eqend
    cmp rdx, r12
    jae .mismatch
    cmp al, [rdx]
    je .eqnext
.mismatch:
    mov ecx, 1
.eqnext:
    inc rdx
    jmp .eqloop
.eqend:
    cmp rdx, r12
    jne .equnequal
    test ecx, ecx
.equnequal:
    ret

# Consume a literal token at rsi and advance rsi to the following literal.
expect:
    call skip
    mov dl, [rsi]
.exloop:
    lodsb
    test al, al
    jz .boundary
    cmp al, [r12]
    jne syntax
    inc r12
    jmp .exloop
.boundary:
    mov al, dl
    call idchar
    jnc .exdone
    mov al, [r12]
    call idchar
    jc syntax
.exdone:
    ret

# Return ZF on miss, otherwise eax is the zero-based local slot.
lookup:
    xor eax, eax
    lea rsi, [rip + names]
.find:
    cmp eax, [rip + local_count]
    je .miss
    mov rdx, [rsi + rax*8]
    mov rcx, rdi
.compare:
    cmp rcx, r12
    je .checkend
    mov r8b, [rcx]
    cmp r8b, [rdx]
    jne .another
    inc rcx
    inc rdx
    jmp .compare
.checkend:
    push rax
    mov al, [rdx]
    call idchar
    pop rax
    jnc .hit
.another:
    inc eax
    jmp .find
.hit:
    or edx, 1
.miss:
    ret

expression:
    call product
.addloop:
    call skip
    mov al, [r12]
    cmp al, '+'
    je .addop
    cmp al, '-'
    jne .adddone
.addop:
    push r12
    inc r12
    mov al, 0x50                # push rax (left operand)
    call emit1
    call product
    mov rcx, [rsp]
    cmp byte ptr [rcx], '+'
    jne .subtract
    lea rsi, [rip + plus]
    jmp .binary
.subtract:
    lea rsi, [rip + minus]
.binary:
    mov ecx, 5
    call emit
    pop rdx
    call overflow
    jmp .addloop
.adddone:
    ret
product:
    call factor
.mulloop:
    call skip
    cmp byte ptr [r12], '*'
    jne .muldone
    push r12
    inc r12
    mov al, 0x50
    call emit1
    call factor
    lea rsi, [rip + times]
    mov ecx, 6
    call emit
    pop rdx
    call overflow
    jmp .mulloop
.muldone:
    ret
factor:
    inc dword ptr [rip + depth]
    cmp dword ptr [rip + depth], 128
    ja limit
    call skip
    mov al, [r12]
    cmp al, '('
    jne .sign
    inc r12
    call expression
    lea rsi, [rip + close_paren]
    call expect
    jmp .factorend
.sign:
    cmp al, '-'
    jne .positive
    push r12
    inc r12
    call skip
    mov al, [r12]
    cmp al, '0'
    jb .negate
    cmp al, '9'
    ja .negate
    pop rcx
    mov edi, 1
    jmp .number
.negate:
    call factor
    mov eax, 0xd8f7             # neg eax
    call emit2
    pop rdx
    call overflow
    jmp .factorend
.positive:
    cmp al, '0'
    jb .variable
    cmp al, '9'
    ja .variable
    xor edi, edi
.number:
    xor ebx, ebx
.digits:
    movzx eax, byte ptr [r12]
    sub eax, '0'
    cmp eax, 9
    ja .literal
    imul rbx, rbx, 10
    add rbx, rax
    mov eax, 0x7fffffff
    add rax, rdi
    cmp rbx, rax
    ja syntax
    inc r12
    jmp .digits
.literal:
    mov al, [r12]
    call idchar
    jc syntax
    test edi, edi
    jz .imm
    neg ebx
.imm:
    mov al, 0xb8
    call emit1
    mov eax, ebx
    call emit4
    jmp .factorend
.variable:
    mov rdi, r12
    call identifier
    call lookup
    je syntax
    inc eax
    neg eax
    shl eax, 2
    push rax
    mov eax, 0x858b             # mov eax,[rbp+disp32]
    call emit2
    pop rax
    call emit4
.factorend:
    dec dword ptr [rip + depth]
    ret
overflow:
    # On overflow, pass the source byte offset and operator to one shared reporter.
    mov eax, 0x0f71              # jno +15
    call emit2
    mov al, 0xbf                 # mov edi, imm32
    call emit1
    lea rax, [rip + source]
    neg rax
    add rax, rdx
    call emit4
    mov al, 0xbe                 # mov esi, imm32
    call emit1
    movzx eax, byte ptr [rdx]
    call emit4
    mov al, 0xe9
    call emit1
    lea rax, [rip + image + (elf_header_end - elf_header) + (report_overflow - prologue)]
    sub rax, r14
    sub eax, 4
    jmp emit4
emit1:
    mov [r14], al
    inc r14
    ret
emit2:
    mov [r14], ax
    add r14, 2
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
syntax:
    lea rsi, [rip + bad]
    mov edx, bad_end - bad
    jmp fail
limit:
    lea rsi, [rip + full]
    mov edx, full_end - full
fail:
    mov eax, 1
    mov edi, 2
    syscall
    cmp rax, -4
    je fail
    test rax, rax
    jle io_error
    add rsi, rax
    sub rdx, rax
    jne fail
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
signature: .asciz "systems","function","main","(",")",":","i32"
.byte 0
decl_type: .asciz ":","i32","="
close_paren: .asciz ")"
kw_return: .asciz "return"
kw_local: .asciz "local"
kw_end: .asciz "end"
kw_if: .asciz "if"
kw_else: .asciz "else"
kw_then: .asciz "then"
kw_while: .asciz "while"
kw_do: .asciz "do"
equals: .asciz "="
comparisons:
.byte '<','=',0x8f, '>','=',0x8c, '=','=',0x85, '~','=',0x84
.byte '<',0,0x8d, '>',0,0x8e, 0,0,0
compare_code:
    pop rcx
    cmp ecx, eax
    .byte 0x0f
compare_end:
reserved: .asciz "local","return","end","function","systems","i32","if","else","elseif","then","while","do","for","in","repeat","until","break","and","or","not","true","false","nil","goto"
.byte 0
prologue:
    jmp program_entry
report_overflow:
    # Ignore SIGPIPE first, so a broken stderr pipe cannot replace the
    # trap's exit status with a signal (docs/spec/abi-x86-64.md).
    mov r8d, esi                 # syscall preserves r8 and r9
    mov r9d, edi
    mov eax, 13                  # rt_sigaction(SIGPIPE, SIG_IGN, NULL, 8)
    mov edi, 13
    lea rsi, [rip + pipe_ignored]
    xor edx, edx
    mov r10d, 8
    syscall
    mov eax, r9d
    sub rsp, 64
    lea rdi, [rsp+63]
    mov byte ptr [rdi], 10
    mov ecx, 10
.decimal:
    xor edx, edx
    div ecx
    add dl, '0'
    dec rdi
    mov [rdi], dl
    test eax, eax
    jnz .decimal
    sub rdi, prefix_end - prefix
    mov r9, rdi
    lea rsi, [rip + prefix]
    mov ecx, prefix_end - prefix
    rep movsb
    mov [r9 + (operator_char - prefix)], r8b
    lea rdx, [rsp+64]
    sub rdx, r9
    mov rsi, r9
.report_write:
    mov eax, 1
    mov edi, 2
    syscall
    cmp rax, -4
    je .report_write
    test rax, rax
    jle .report_exit
    add rsi, rax
    sub rdx, rax
    jnz .report_write
.report_exit:
    mov edi, 134                 # M1 trap status
    mov eax, 231                 # exit_group
    syscall
prefix: .ascii "lub0: i32 overflow '"
operator_char: .ascii "?' at byte "
prefix_end:
.balign 8
pipe_ignored: .quad 1, 0, 0, 0   # struct sigaction with SIG_IGN
program_entry: .byte 0x48,0x89,0xe5,0x48,0x81,0xec,0,1,0,0
prologue_end:
plus: .byte 0x89,0xc1,0x58,0x01,0xc8
minus: .byte 0x89,0xc1,0x58,0x29,0xc8
times: .byte 0x89,0xc1,0x58,0x0f,0xaf,0xc1
epilogue:
    mov edi, eax
    mov eax, 231                 # exit_group
    syscall
epilogue_end:
bad: .ascii "lub0: invalid or unsupported source\n"
bad_end:
full: .ascii "lub0: bootstrap limit exceeded\n"
full_end:
.balign 8
elf_header:
.byte 0x7f,69,76,70,2,1,1,0
.quad 0
.short 2,62
.long 1
.quad 0x400078,64,0
.long 0
.short 64,56,1,0,0,0
.long 1,5
.quad 0,0x400000,0x400000,0,0,4096
elf_header_end:
.section .bss
image:
.skip elf_header_end - elf_header
# Each consumed byte emits at most 32 bytes including its overflow check.
.skip 32 * 65536 + (prologue_end - prologue) + 64
.section .bss
source: .skip 65536
source_end: .skip 2
.balign 8
names: .skip 512
local_count: .skip 4
depth: .skip 4
block_depth: .skip 4
.section .note.GNU-stack,"",@progbits
