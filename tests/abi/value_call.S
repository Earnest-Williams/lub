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
.section .note.GNU-stack,"",@progbits
