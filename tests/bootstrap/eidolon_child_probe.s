.intel_syntax noprefix
.text
.global _start
_start:
    movabs r15, 0x100204000
    mov r12d, 1
    mov r13d, 37
    call check_child
    mov r12d, 2
    mov r13d, 134
    call check_child
    mov edi, 42
    jmp finish
check_child:
    lea rdi, [r15+88]
    xor eax, eax
    mov ecx, 9
    cld
    rep stosq
    mov [r15+88], r12
    mov QWORD PTR [r15+96], 2000
    mov QWORD PTR [r15+104], 1048576
    mov eax, 13
    int 0x80
    test rax, rax
    je fail
    mov r14, rax
wait_child:
    mov rdi, r14
    mov esi, 10
    mov eax, 14
    int 0x80
    cmp rax, 1
    je wait_child
    cmp rax, 2
    jne fail
    cmp [r15+88], r14
    jne fail
    cmp QWORD PTR [r15+96], 1
    jne fail
    cmp [r15+104], r13
    jne fail
    mov rdi, r14
    mov eax, 16
    int 0x80
    cmp rax, 1
    jne fail
    ret
fail:
    mov edi, 90
finish:
    mov eax, 4
    int 0x80
    ud2
