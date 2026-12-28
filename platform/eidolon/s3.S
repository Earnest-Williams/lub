/* The Eidolon S3 platform stubs: entry, exit, sys_read, sys_write and the
   trap stub. emit_s3_stubs.py assembles this file and writes the bytes
   into platform_stubs() in s3.lub, which the frozen seed needs as data;
   emit_s3_stubs.py --check checks the two agree. README.md
   describes the ABI. */
.intel_syntax noprefix
.text
.equ abi_version, 1
.equ abi_args_max, 8
.equ abi_caps_max, 13
.equ file_read, 16
.equ file_write, 256
.equ read_call, 11
.equ write_call, 23
.equ write_append, 2
.equ exit_call, 4
.equ output_call, 3
.equ mailbox, 0x100204000
.equ mailbox_length, 4
.equ mailbox_bytes, 88
.equ mailbox_chunk, 4096
.equ stack_guard, 0x10020d000
/* Words at the bottom of the reserved area below r15. */
.equ inputs, -16384
.equ file_count, 4
.equ directory, inputs + 16 * file_count
.equ handle_write, directory + 16
.equ write_started, handle_write + 8
.equ dir_read, 128
.equ dir_entry, 20
.equ entry_size, 96

start:
    cmp qword ptr [rdi], abi_version
    jne entry_failed
    cmp qword ptr [rdi + 8], abi_args_max
    ja entry_failed
    mov rcx, [rdi + 48]
    cmp rcx, abi_caps_max
    ja entry_failed
    mov rsi, [rdi + 40]
    sub rsp, 8
    movabs r15, stack_guard
    mov rdx, rcx
    lea rdi, [r15 + inputs]
    mov ecx, (write_started + 8 - inputs) / 8
    xor eax, eax
    cld
    rep stosq
    mov rcx, rdx
    lea r8, [r15 + inputs]
scan_caps:
    test rcx, rcx
    je caps_done
    mov rax, [rsi + 8]
    cmp qword ptr [rsi], file_read
    jne scan_dir
    lea rdx, [r15 + directory]
    cmp r8, rdx
    jae entry_failed
    mov [r8], rax
    add r8, 16
    jmp next_cap
scan_dir:
    cmp qword ptr [rsi], dir_read
    jne scan_write
    mov [r15 + directory], rax
    jmp next_cap
scan_write:
    cmp qword ptr [rsi], file_write
    jne next_cap
    cmp qword ptr [r15 + handle_write], 0
    jne next_cap
    mov rax, [rsi + 8]
    mov [r15 + handle_write], rax
next_cap:
    add rsi, 16
    dec rcx
    jmp scan_caps
caps_done:
rel_init:
    .byte 0xe8
    .long 0
rel_main:
    .byte 0xe8
    .long 0
    mov edi, eax
    jmp stub_exit
entry_failed:
    mov edi, 125
stub_exit:
    and edi, 0xff
    mov eax, exit_call
    int 0x80
    ud2

/* Each input owns a handle and a cursor. Files count bytes, the
   directory counts whole records. Descriptors 1 and 2 are output. */
stub_read:
    cmp edi, 6
    je read_directory
    test edi, edi
    je read_file
    sub edi, 3
    cmp edi, file_count - 1
    jae read_failed
    inc edi
read_file:
    mov edi, edi
    shl rdi, 4
    lea r8, [r15 + rdi + inputs + 8]
    mov rdi, [r8 - 8]
read_handle:
    test rdi, rdi
    je read_failed
    xor eax, eax
    test rdx, rdx
    je read_done
    push rbx
    push r12
    push r13
    mov rbx, rsi
    mov r13, r8
    mov eax, mailbox_chunk
    cmp rdx, rax
    cmova rdx, rax
    mov r12, rdx
    mov rsi, [r13]
    mov eax, read_call
    int 0x80
    cmp rax, 1
    jne read_refused
    movabs rsi, mailbox
    mov eax, [rsi + mailbox_length]
    cmp rax, r12
    ja read_refused
    mov rdi, rbx
    lea rsi, [rsi + mailbox_bytes]
    mov rcx, rax
    cld
    rep movsb
    add [r13], rax
    pop r13
    pop r12
    pop rbx
    ret
read_directory:
    mov rdi, [r15 + directory]
    test rdi, rdi
    je read_failed
    xor eax, eax
    test rdx, rdx
    je read_done
    cmp rdx, entry_size
    jb read_failed
    push rbx
    mov rbx, rsi
    movabs rax, mailbox
    mov dword ptr [rax + mailbox_length], 0
    mov rsi, [r15 + directory + 8]
    mov eax, dir_entry
    int 0x80
    pop rdi
    test rax, rax
    je read_done
    cmp rax, 1
    jne read_failed
    movabs rsi, mailbox
    cmp dword ptr [rsi + mailbox_length], entry_size
    jne read_failed
    add rsi, mailbox_bytes
    mov ecx, entry_size
    cld
    rep movsb
    inc qword ptr [r15 + directory + 8]
    mov eax, entry_size
read_done:
    ret
read_refused:
    pop r13
    pop r12
    pop rbx
read_failed:
    mov rax, -1
    ret

/* sys_write(fd, bytes, n). With a write grant, descriptor 1 builds the
   granted file's new contents: the first write replaces it and later
   writes append (GU_WRITE_APPEND), in 4,096-byte calls, up to what the
   kernel stages (248 KiB). Otherwise 1 and 2 go to the console. */
stub_write:
    cmp edi, 1
    jne write_console_fd
    mov rax, [r15 + handle_write]
    test rax, rax
    je write_console
    push rbx
    push rbp
    push r12
    push r13
    mov rbx, rsi
    mov r12, rdx
    mov r13, rdx
    mov rbp, rax
write_file_chunk:
    mov ecx, mailbox_chunk
    cmp r12, rcx
    cmovb rcx, r12
    movabs rdi, mailbox
    mov [rdi + mailbox_length], ecx
    add rdi, mailbox_bytes
    mov rsi, rbx
    mov r8, rcx
    cld
    rep movsb
    mov rdi, rbp
    xor esi, esi
    mov edx, write_append
    /* The launch's first write replaces the file (mode 0). */
    cmp qword ptr [r15 + write_started], 0
    jne write_file_call
    xor edx, edx
write_file_call:
    mov eax, write_call
    int 0x80
    cmp rax, 1
    jne write_file_refused
    mov qword ptr [r15 + write_started], 1
    add rbx, r8
    sub r12, r8
    jne write_file_chunk
    mov rax, r13
    jmp write_file_done
write_file_refused:
    mov rax, -1
write_file_done:
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret
write_failed:
    mov rax, -1
    ret
write_console_fd:
    cmp edi, 2
    jne write_failed
write_console:
    push rbx
    push rbp
    push r12
    push r13
    mov rbx, rsi
    mov r12, rdx
    mov r13, rdx
console_chunk:
    mov ebp, mailbox_chunk
    cmp r12, rbp
    cmovb rbp, r12
    movabs rdi, mailbox
    mov [rdi + mailbox_length], ebp
    add rdi, mailbox_bytes
    mov rsi, rbx
    mov rcx, rbp
    cld
    rep movsb
    mov eax, output_call
    int 0x80
    test rax, rax
    jne console_refused
    add rbx, rbp
    sub r12, rbp
    jne console_chunk
    mov rax, r13
console_done:
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret
console_refused:
    mov rax, -1
    jmp console_done

/* The checked-trap stub: report on descriptor 2, exit 134. */
stub_trap:
    and rsp, -16
    mov rdx, rsi
    mov rsi, rdi
    mov edi, 2
    call write_console_fd
    mov edi, 134
    jmp stub_exit
