/* System V AMD64: usize lub_bitmap_where(const u8 *bits, usize bit_count,
 *                                       usize *output, usize capacity)
 * Input bits are packed least-significant bit first. Return the number of
 * set bits. If capacity suffices, write their zero-based positions in order.
 * Otherwise leave output untouched. Input must remain stable during both
 * passes and must not overlap output. Empty spans need no backing storage.
 */
.text
.globl lub_bitmap_where
.type lub_bitmap_where, @function
lub_bitmap_where:
    xor %eax, %eax                /* required output slots */
    xor %r8d, %r8d                /* bit position */
    test %rsi, %rsi
    jz .Ldone
.Lcount:
    mov %r8, %r9
    shr $3, %r9
    movzbl (%rdi,%r9), %r10d
    mov %r8d, %r9d
    and $7, %r9d
    bt %r9d, %r10d
    adc $0, %rax
    inc %r8
    cmp %rsi, %r8
    jb .Lcount
    cmp %rcx, %rax
    ja .Ldone
    test %rax, %rax
    jz .Ldone
    xor %r8d, %r8d
.Lemit:
    mov %r8, %r9
    shr $3, %r9
    movzbl (%rdi,%r9), %r10d
    mov %r8d, %r9d
    and $7, %r9d
    bt %r9d, %r10d
    jnc .Lnext
    mov %r8, (%rdx)
    add $8, %rdx
.Lnext:
    inc %r8
    cmp %rsi, %r8
    jb .Lemit
.Ldone:
    ret
.size lub_bitmap_where, .-lub_bitmap_where
.section .note.GNU-stack,"",@progbits
