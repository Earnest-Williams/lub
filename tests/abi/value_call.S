/* System V AMD64: the integer member gives the union INTEGER class.
 * Both eightbytes travel in general registers, including float payloads. */
.text
.globl asm_echo
.type asm_echo, @function
asm_echo:
    mov %rdi, %rax
    mov %rsi, %rdx
    ret
.size asm_echo, .-asm_echo

.globl asm_check_c
.type asm_check_c, @function
asm_check_c:
    sub $8, %rsp
    mov $2, %edi
    movabs $0xbff4000000000000, %rsi
    call c_echo
    add $8, %rsp
    cmp $2, %rax
    jne .Lbad
    movabs $0xbff4000000000000, %rcx
    cmp %rcx, %rdx
    sete %al
    movzbl %al, %eax
    ret
.Lbad:
    xor %eax, %eax
    ret
.size asm_check_c, .-asm_check_c
.globl asm_entry_alignment
.type asm_entry_alignment, @function
asm_entry_alignment:
    mov %esp, %eax
    and $15, %eax
    ret
.size asm_entry_alignment, .-asm_entry_alignment

.globl asm_take_triple
.type asm_take_triple, @function
asm_take_triple:
    mov 8(%rsp), %rax
    mov 16(%rsp), %rcx
    lea (%rax,%rcx,2), %rax
    mov 24(%rsp), %rcx
    lea (%rax,%rcx,4), %rax
    lea (%rax,%rdi,8), %rax
    ret
.size asm_take_triple, .-asm_take_triple

.globl asm_check_c_memory
.type asm_check_c_memory, @function
asm_check_c_memory:
    sub $56, %rsp
    movq $11, 0(%rsp)
    movq $13, 8(%rsp)
    movq $17, 16(%rsp)
    lea 24(%rsp), %rdi
    mov $19, %esi
    call c_shift_triple
    lea 24(%rsp), %rdx
    cmp %rdx, %rax
    jne .Lbad_memory
    cmpq $32, 24(%rsp)
    jne .Lbad_memory
    cmpq $36, 32(%rsp)
    jne .Lbad_memory
    cmpq $30, 40(%rsp)
    jne .Lbad_memory
    mov $1, %eax
    jmp .Ldone_memory
.Lbad_memory:
    xor %eax, %eax
.Ldone_memory:
    add $56, %rsp
    ret
.size asm_check_c_memory, .-asm_check_c_memory

.section .note.GNU-stack,"",@progbits
