# Ordinary-tier bytecode

**Status: proposed P5 specification, 7 December 2026. Not implemented.**
This is an internal compiler artifact, not Lub source, an interchange
standard, or an input to the native bootstrap. It defines a starting
format and execution model for the Lub-built interpreter. The Lua and
Luau source promises and [platform grants](../design.md#the-language)
still apply to code after lowering.

## Decisions for Earnest

| Decide | Recommendation |
| --- | --- |
| Instruction encoding | Start with a register machine and fixed 16-byte instruction records. Prefer simple decoding, checked offsets, and instruction-index PCs over a compact encoding. Size can be revisited under a new format version after measuring. |
| Reuse and source binding | One compiled chunk per artifact, deterministic little-endian encoding, exact source SHA-256, and a full cache key. Admit compiler-created artifacts from the same trusted build/cache authority only; no direct source-free import or Lua/Luau bytecode compatibility. |
| Values and dialects | Keep Lua 5.1 and Luau numeric semantics at observable operations; ordinary Lub can observe exact int64 under decision 0001. Use a per-prototype dialect/edition selected at compile time, not a VM-wide switch. Later syntax/editions need their own review and tests. |
| Calls, closures and scope exits | Contiguous register windows with explicit arity, promoted cells for captured locals, explicit lexical scope-exit instructions and unwinder metadata. Keep proper tail calls where required by the dialect; do not invent Lua 5.4 close syntax in P5. |
| Poll placement | Materialize one poll at function entry and on a continuing back-edge, never on the terminating branch. A poll uses the shared countdown protocol. Compiler-authored slow paths retain precise bytecode resume positions; P5 does not implement JIT invalidation/deoptimization. |
| Artifact checking and limits | Require bounded structural validation before dispatch, even on trusted bytes, but do not represent it as a security boundary. Keep explicit frame, file, and section limits; refuse rather than truncate. |
| Debug and optimization metadata | Keep byte spans and local/upvalue names in P5 artifacts. Use instruction-index PCs plus active ranges for later tools; keep native stack maps and deoptimization records out of version 1. |

## Artifact identity and admission

A platform compiles source under a declared dialect/edition, compiler
revision and settings. Artifact reuse binds these to the checked
revision and all inputs, following [roadmap decision 7](../roadmap.md#part-1-decisions-to-make-before-code).
Keep three distinct identifiers: a function identity across edits, a
revision that changes with meaning/dependencies, and a cache key for
a particular build. The source digest is SHA-256 over exactly the input
bytes: no newline conversion, removed shebang or decoded string
substitution. The cache key also binds the source bytes, so changing
even trivia cannot silently reuse outdated debug spans; it includes
dependency revisions, staging inputs, target, hardware and compiler
settings, and any profile input. The compiler emits one dialect and
edition for the entire chunk, copied into its prototypes. A closure
called from another chunk retains its own dialect, while operations
of its caller use the caller's dialect.

Accept bytes sent internally by the authorized compiler, or reopen a
cache object whose trusted manifest binds the expected key to the
artifact's digest and authorized compiler recipe. The loader compares
source digest, key, dialect and format against separately established
expectations before dispatch. Digests in a bytecode header prove no
provenance by themselves, and a digest mismatch is never permission to
reuse an older object. On missing, stale or damaged cache entry,
compile from the authorized source or report failure. The program API
accepts source where its profile allows dynamic loading; it does not
expose serialized prototype loading or an artifact signing interface.
A bytecode file confers no authority: it contains no native pointers,
addresses, import handles or platform grants. FFI resolves checked
declarations through separately granted bindings at runtime, never
addresses supplied by bytecode data.

## Version 1 wire layout

All sizes are bytes unless named otherwise. Integers are unsigned
little-endian except the two's-complement `I64` payload. There is no
host padding, pointer material, or native alignment dependency. Offsets
and PCs are zero-based. No unknown sections, trailing bytes, nonzero
reserved fields, or alternate encodings in version 1.

**Header** (88 bytes, fields in order):

| Field | Type | Rule |
| --- | --- | --- |
| magic | 8 bytes | hex `4c 55 42 42 43 00 0d 0a` |
| version, dialect | u16 each | version 1; dialect 1 Lua 5.1, 2 Luau, 3 Lub |
| edition, source size | u32 each | edition 0 for Lua 5.1 or Luau; versioned nonzero Lub edition from the build |
| prototype count | u32 | nonzero; root is prototype 0 |
| source digest, cache key | 32 bytes each | source SHA-256 and expected build key |

**Prototype sequence.** Each entry begins with nine u32 fields:
`parent, parameters, registers, flags, constants, captures, instructions,
spans, locals`. Root `parent` is `0xffffffff`; other parents strictly
precede their children. Only flags bit 0 (variadic) is used. `parameters`
must fit the window `registers`. The root has no captures. Emit parents
before children in pre-order, in checked source order (generated items
use stable expansion order). Each record then contains, in order:

1. **Constants**, indexed within the prototype: u8 tag then its payload.
   Tag 0 nil; 1 false; 2 true; 3 signed `I64` (eight bytes);
   4 IEEE-754 binary64 (eight bytes); 5 byte string (u32 length plus
   exactly that many bytes, NUL permitted). Encode literal kinds rather
   than infer from a float's value. Preserve signed zero, use
   `0x7ff8000000000000` for serialized NaN, and never serialize heap
   objects, tags from the in-memory value layout, host symbols or FFI
   data. Assign constant indices in first-use emission order; identical
   tag/payload pairs in one prototype share an index.
2. **Captures**, one per upvalue: u8 origin (0 parent's local register,
   1 parent's capture), u32 index, then a name (u32 byte count and bytes).
   Emit in first lexical use order within resolved code. An empty name
   is allowed for generated hidden debug bindings.
3. **Instructions**, each `opcode:u8, mode:u8, reserved:u16, A:u32,
   B:u32, C:u32`. Operands are register indices, table indices, counts
   or absolute instruction indices as specified below. Mode, reserved
   and unused operands are zero unless explicitly defined.
4. **Span runs**, each `first_pc, limit_pc, first_byte, limit_byte`,
   all u32. Runs are nonempty, sorted and partition the instruction
   indices without overlaps. A zero-width source span is allowed for
   synthesized instructions. Repeated adjacent identical spans merge.
   Byte ranges refer to this chunk's exact source. An expanded span
   from another source projects to the originating splice or
   specialization site in this chunk; cross-file expansion chains
   remain in staging diagnostics, not in the v1 loader.
5. **Locals**, each `register, first_pc, limit_pc` (u32 each), then
   a counted name. Emit in declaration order. The half-open active
   range describes when the binding exists, not all uses of that slot.
   No overlapping occupants of one local slot in a prototype. Captures
   are named by the capture table, not by stack addresses. Raw source
   bytes and host paths are not stored; the debugger obtains the source
   from its digest and declared logical module identity.

Proposed implementation ceilings: 64 MiB serialized artifact; 65,535
prototypes; 65,535 registers, constants and captures per prototype;
1,048,576 instructions per prototype; 1,048,576 bytes per string or
debug name; and 65,535 active ordinary frames per coroutine, subject to
a potentially smaller platform memory/stack budget. Apply the file cap
to aggregate sizes; check lengths and products before allocation or
advance; do not reserve the maximum array for each prototype. A
prototype has at least one instruction. PC targets, indices, arity
and spans must fit their declared domain; the last instruction does not
fall through. Roots, map/table sizes, GC memory, and runtime recursion
remain subject to host/runtime resource limits, not authority conveyed
by any artifact field.

## Operations and execution

The following initial assignments are one proposed opcode book. Names
describe ordinary language operations; metamethod selection, arithmetic,
coercion, error construction, and evaluation order follow the source
dialect, not the host libc or the optimizing back end. Except for
branches, returns or errors, advance PC by one. Encoding operations
against an intentional source fixture is part of the first P5 change.

| Hex opcode | Operation | Operands |
| --- | --- | --- |
| 00–02 | `POLL`, `MOVE`, `LOADK` | none; A=destination B=source; A=destination B=constant |
| 03–06 | `GETGLOBAL`, `SETGLOBAL`, `GETUP`, `SETUP` | A=value/destination B=string constant, or A=value/destination B=capture |
| 07–09 | `NEWTABLE`, `GETTABLE`, `SETTABLE` | A=destination; A=destination B=table C=key; A=table B=key C=value |
| 0a–0c | `CLOSURE`, `CLOSEUP`, `VARARG` | A=destination B=direct child prototype; A=first register to close, inclusive; A=first result B=result count |
| 0d–10 | `CALL`, `TAILCALL`, `RETURN`, `JUMP` | A=callee B=argument count C=requested result count; A=callee B=argument count; A=first result B=result count; A=target PC |
| 11–12 | `TESTFALSE`, `TESTTRUE` | A=source B=target PC, otherwise fall through |
| 13–14 | `UNARY`, `BINARY` | A=destination B=left/input C=right for binary; mode selects operation |
| 15–16 | `FORPREP`, `FORSTEP` | A=base B=target PC; each uses four consecutive registers |
| 17 | `SETLIST` | A=table, values from A+1, B=value count, C=positive first integer key |

Unary modes, in order from 0: negate, logical not, length. Binary
modes from 0: add, subtract, multiply, divide, remainder, power,
concatenate, equality, less-than, less-or-equal, floor divide. The
selected dialect/edition must support the operation (e.g. Lua 5.1
does not emit floor divide). Other comparisons lower by swapping
operands after preserving their source evaluation order, or by
negation as defined by the dialect; `and` and `or` are branches,
not eager binary operations. Concatenation preserves right grouping;
table indexing invokes the normal table path. `SETLIST` fills a
compiler-created constructor table in consecutive array positions
using raw stores; named and explicit keys follow source constructor
semantics. A method call evaluates the receiver once and prepends
it to the arguments; generic `for` lowers to calls and branches
under the dialect's iterator protocol.

`FORPREP` initializes numeric-for state with the three evaluated
expressions in A..A+2 (initial value, limit, step), applies the
selected dialect's checks/conversions, sets A+3 to the first loop
variable and falls through when a first iteration exists; otherwise
jumps to B. `FORSTEP` advances the hidden induction state and jumps
to B with A+3 updated only when another iteration exists; otherwise
falls through. Distinguish hidden state from assignment to the
user-visible loop variable. A continuing backward target has a
dedicated poll block. Use per-dialect numerical loop behavior, not
the systems checked-add rule.

### Frames, calls and captures

- Each coroutine has its own stack; a frame tracks prototype, next PC,
  environment, registers, return continuation, and an optional
  multi-value tail. Registers have initialized ordinary values (initially
  nil except bound arguments); no interpreter operation or GC reads
  uninitialized system memory. Parameters consume positional arguments,
  fill missing arguments with nil and retain extras as varargs only in
  variadic functions.
- Arguments start at A+1 in a call. A fixed operand count is exactly
  that number, including zero. Count `0xffffffff` means take a live
  multi-value tail after the fixed prefix already set by the producer.
  It is legal for the argument count, requested result count, return
  count, vararg result count and constructor value count only. Its
  producer is `VARARG` or `CALL` requesting all results. It records
  the start register and a managed value sequence of exact length,
  including nils; fixed prefix begins at the consumer's specified
  register, ends at that start and can be empty. Values outside the
  fixed register window stay in bounded managed storage. The producer
  must be immediately followed by its unique consumer in the same
  block (no branch target at the consumer); an instruction cannot
  consume another path's tail. A `CALL` can consume one tail and
  produce another. Fixed results overwrite from A, padding with
  nil or dropping extras; fixed varargs follow the same rule.
- `RETURN` copies values to the caller's requested continuation;
  `TAILCALL` forwards that continuation without growing the stack
  for a source-language proper tail call. Both close captured locals
  of the departing frame. A dialect not requiring proper tail calls
  may lower its source tail position as ordinary call and return
  when observable behavior requires it. P5 still implements resumable
  error/yield continuations for supported operations, including calls
  and metamethods, and never replays one that already had effects.
- A captured live local cell reads and writes its owning stack
  register. All captures of that binding share the same cell.
  `CLOSEUP A` closes cells at or above A in this frame, moving the
  current value into the cell and severing its stack reference.
  The lowerer places this on the relevant lexical exits before
  slot reuse, including loop iteration renewal when the dialect
  creates a new binding, branch, break, return and later `goto`.
  On an error the unwinder follows the same lexical lifetimes.
  Frame retention and slot reuse must not keep an old capture
  pointed at a new binding. P5's `CLOSEUP` closes cells, not user
  resources. Future Lua 5.4 to-be-closed variables need explicit
  ordered cleanup on all exits (including error/coroutine close);
  reserve the design space but reject unsupported syntax in P5.
- Lua errors and protected calls preserve the dialect's propagation
  and distinction between errors and yields. A protected native
  call respects the [systems error contract](systems-errors.md)
  across systems frames. Coroutine frame, open cells, live result
  tail, pending native bindings and handles must remain visible to
  GC for as long as the runtime holds them. Stack maps for native
  code are a separate representation, not artifact fields.
- Lua 5.1 and Luau observe doubles. An implicit crossing with a Lub
  int64 outside inclusive `[-2^53, +2^53]` gives an error rather
  than rounding. Apply [decision 0001](../decisions/0001-values.md)
  to arguments, results and observable table keys or values.
  The wire tags are not the tagged in-memory representation.

### Memory and persistent state

The first VM uses non-moving, incremental mark-and-sweep with weak
tables and dialect-appropriate finalization. Objects shared across
dialects retain identity; prototype metadata is immutable, while
closure environments and cells are runtime state. Interning strings
and table storage must not expose addresses or cross isolate ownership.
No serialized artifact contains a heap snapshot or transfers open
capabilities between activations. Each new activation gets the
environment and grants selected by the platform, never those of the
compiler or cache writer.

### Polls and resume points

The first instruction of each prototype is `POLL`. A loop uses a
dedicated continuation edge with a `POLL`, then a branch to the header;
a terminating edge must not execute the continuation poll. The initial
entry poll is not the loop header's continuation poll. Dispatch
decrements the current thread's allowance using [decision 0003](../decisions/0003-polls-count-down.md);
only the slow path asks the platform. A host binding which cannot
return to a poll must have its own supervisor budget; adding a flag
read on every bytecode dispatch is not the protocol. Dynamic
instructions may allocate and collect; roots remain sound at those
points as well as at explicit polls. Suspended activations keep the
same PC space and revision when reloaded; later tiering must be able
to reconstruct registers, continuation and whether an effect has
happened. No code is reexecuted just because a frame is resumed.

## Wire example

For the exact ten source bytes `return 42\n` in Lua 5.1 (LF is byte
ten), take a synthetic 32-byte fixture key containing byte values 0
through 31. This is a format fixture, not authority to load an
artifact. Encode one root, no parameters or captures, one register
and binary64 constant 42. The three instructions are `POLL`,
`LOADK r0, k0`, and `RETURN r0, 1`. The span runs are
`(0,1,0,0)`, `(1,2,7,9)`, and `(2,3,0,9)`; the root has no named
locals. The header, prototype prefix, constant, instruction array,
and span section occupy 88, 36, 9, 48, and 48 bytes respectively.
The 229-byte artifact hashes to
`8cd786236ee21427c8c61906cf357c68e88a596f98cc0fb40b2d59b9d77d45f2`.

## Checking and P5 exit

Even trusted bytes can be corrupt. Validate header, counts, exact
extent, canonical/reserved fields, section indices, parent/capture
relationships, arity and window ranges, branch targets, spans, active
ranges, continuation tail adjacency, and supplied dialect before
dispatch. Reject an invalid artifact without running any part of it.
Check entry and back-edge poll placement on compiler output; if needed
for complex jumps, remove poll nodes from the control-flow graph and
require that no reachable cycle remains. This is structural hardening,
not a claim of a verifier sufficient to run untrusted artifacts.
Authority comes from source admission, provenance and the platform's
capability/sandbox boundary.

P5 must build the ordinary compiler and VM with native Lub and
exercise a declared native-call fixture under an actual grant and a
denied call without it. Golden wire fixtures are encoded independently,
verify exact bytes and deterministic output across workdirs, and
reject bad lengths, version, key, hash, dialect, registers, spans and
targets before executing. Test closures outliving frames and lexical
branches, captures across iterations, varargs/multiple nil results,
tail recursion, nested protected errors, metatables, weak keys,
finalizers, yield/resume, and counted entry/continuation polls.
Check source/line/local/upvalue mapping including CRLF and byte
columns. Check the int64 boundary in both directions against
independent expectations.

Keep upstream Lua 5.1 and pinned Luau suites as source-language
oracles, separate from the byte encoding goldens and independent
native ABI fixtures. P5 is not the P6 conformance claim, the P7 shell,
or proof of equivalence with future JIT/AOT execution.
