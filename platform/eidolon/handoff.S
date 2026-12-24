.intel_syntax noprefix
.text
.equ abi_version, 1
.equ abi_args_max, 8
.equ abi_caps_max, 11
.equ file_read, 16
.equ handoff_cap, 512
.equ read_call, 11
.equ append_call, 24
.equ seal_call, 25
.equ exit_call, 4
.equ output_call, 3
.equ console_cap, 1
.equ mailbox, 0x100204000
.equ mailbox_length, 4
.equ mailbox_bytes, 88
.equ mailbox_chunk, 4096
.equ stack_guard, 0x10020d000
.equ handle_source, -16384
.equ handle_input, handle_source + 8
.equ handle_output, handle_source + 16
.equ offset_source, handle_source + 24
.equ offset_input, handle_source + 32
.equ offset_output, handle_source + 40
.equ console_granted, handle_source + 48

start:
    cmp qword ptr [rdi], abi_version
    jne entry_failed
    cmp qword ptr [rdi + 8], abi_args_max
    ja entry_failed
    mov rcx, [rdi + 48]
    cmp rcx, abi_caps_max
    ja entry_failed
    mov rsi, [rdi + 40]
    movabs r15, stack_guard
    xor eax, eax
    mov [r15 + handle_source], rax
    mov [r15 + handle_input], rax
    mov [r15 + handle_output], rax
    mov [r15 + offset_source], rax
    mov [r15 + offset_input], rax
    mov [r15 + offset_output], rax
    mov [r15 + console_granted], rax
scan_caps:
    test rcx, rcx
    je check_caps
    mov rax, [rsi + 8]
    cmp qword ptr [rsi], file_read
    jne scan_handoff
    cmp qword ptr [r15 + handle_source], 0
    jne scan_input
    mov [r15 + handle_source], rax
    jmp next_cap
scan_input:
    cmp qword ptr [r15 + handle_input], 0
    jne entry_failed
    mov [r15 + handle_input], rax
    jmp next_cap
scan_handoff:
    cmp qword ptr [rsi], console_cap
    jne scan_handoff_cap
    cmp qword ptr [r15 + console_granted], 0
    jne entry_failed
    mov qword ptr [r15 + console_granted], 1
    jmp next_cap
scan_handoff_cap:
    cmp qword ptr [rsi], handoff_cap
    jne entry_failed
    cmp qword ptr [r15 + handle_output], 0
    jne entry_failed
    mov [r15 + handle_output], rax
next_cap:
    add rsi, 16
    dec rcx
    jmp scan_caps
check_caps:
    cmp qword ptr [r15 + handle_source], 0
    je entry_failed
    cmp qword ptr [r15 + handle_input], 0
    je entry_failed
    cmp qword ptr [r15 + handle_output], 0
    je entry_failed
    sub rsp, 8
    .byte 0xe8
rel_init:
    .long 0
    .byte 0xe8
rel_main:
    .long 0
    test eax, eax
    jne report_exit
    .byte 0xe8
rel_finish:
    .long 0
report_exit:
    mov edi, eax
    jmp stub_exit
entry_failed:
    mov edi, 125
stub_exit:
    and edi, 255
    mov eax, exit_call
    int 0x80
    ud2

stub_read:
    cmp edi, 1
    ja io_failed
    push rbx
    push r12
    push r13
    mov ebx, edi
    mov r12, rsi
    mov eax, mailbox_chunk
    cmp rdx, rax
    cmova rdx, rax
    mov r13, rdx
    xor eax, eax
    test r13, r13
    je read_return
    mov rdi, [r15 + rbx*8 + handle_source]
    mov rsi, [r15 + rbx*8 + offset_source]
    mov eax, read_call
    int 0x80
    cmp rax, 1
    jne read_failed
    movabs rsi, mailbox
    mov eax, [rsi + mailbox_length]
    cmp rax, r13
    ja read_failed
    mov rdi, r12
    add rsi, mailbox_bytes
    mov rcx, rax
    cld
    rep movsb
    add [r15 + rbx*8 + offset_source], rax
read_return:
    pop r13
    pop r12
    pop rbx
    ret
read_failed:
    mov rax, -1
    jmp read_return

stub_write:
    cmp edi, 1
    je buffer_output
    cmp edi, 2
    je omit_diagnostic
    cmp edi, 3
    je seal_output
    cmp edi, 4
    jne io_failed
    mov eax, append_call
    jmp transfer
seal_output:
    mov eax, seal_call
transfer:
    push rbx
    mov ebx, mailbox_chunk
    cmp rdx, rbx
    cmovb rbx, rdx
    movabs rdi, mailbox
    mov [rdi + mailbox_length], ebx
    add rdi, mailbox_bytes
    mov rcx, rbx
    cld
    rep movsb
    mov rdi, [r15 + handle_output]
    mov rsi, [r15 + offset_output]
    xor edx, edx
    int 0x80
    cmp rax, 1
    jne transfer_failed
    add [r15 + offset_output], rbx
    mov rax, rbx
    pop rbx
    ret
transfer_failed:
    pop rbx
io_failed:
    mov rax, -1
    ret
omit_diagnostic:
    /* Diagnostics reach the console when the build job grants it (Eidolon
       workbench builds), and are dropped otherwise. Either way they never
       touch the artifact, the manifest or the exit status. */
    mov rax, rdx
    cmp qword ptr [r15 + console_granted], 0
    je diagnostic_done
    push rax
    push rbx
    push r12
    push r13
    mov r12, rsi
    mov r13, rdx
diagnostic_chunk:
    test r13, r13
    je diagnostic_sent
    mov ebx, mailbox_chunk
    cmp r13, rbx
    cmovb rbx, r13
    movabs rdi, mailbox
    mov [rdi + mailbox_length], ebx
    add rdi, mailbox_bytes
    mov rsi, r12
    mov rcx, rbx
    cld
    rep movsb
    mov eax, output_call
    xor edi, edi
    xor esi, esi
    xor edx, edx
    int 0x80
    add r12, rbx
    sub r13, rbx
    jmp diagnostic_chunk
diagnostic_sent:
    pop r13
    pop r12
    pop rbx
    pop rax
diagnostic_done:
    ret
buffer_output:
    mov rdi, rsi
    mov rsi, rdx
    .byte 0xe9
rel_buffer:
    .long 0

stub_trap:
    mov edi, 134
    jmp stub_exit
