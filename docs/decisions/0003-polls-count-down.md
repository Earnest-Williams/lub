# Polls count down

Decided on 7 December 2026, for R8 of Eidolon's
[replay plan](https://github.com/Earnest-Williams/eidolon/blob/main/docs/native-replay.md).
Earnest accepted that plan's first rule, "one machine, recorded or not",
and asked that the decisions following from it be settled. This is one of
them (the plan's decision 7), settled by the plan's author (Claude).

The roadmap's polling protocol (Part 1, item 3) puts one poll on loop
back-edges and function entry, and had it read a per-thread flag. A flag
that another thread, a signal handler or the kernel can set arrives
between two instructions. A recording cannot say which poll first saw it,
so a replay cannot reproduce it. This note changes what a poll reads.
Where polls go, and what a poll may do in each context, are unchanged.

## Rules

1. **A poll counts down.** It decrements the thread's allowance and takes
   the slow path when the allowance reaches zero. It reads nothing that
   anything outside the thread can write.
2. **The slow path asks the platform.** The platform answers with any
   pending requests and the next allowance. On Eidolon this is one native
   call, `GU_YIELD`, whose result is recorded like any other call's. On
   Linux the runtime reads its own pending-request word, which a signal
   handler may set; only the slow path reads it.
3. **Outside requests arrive only on a slow path:** cancellation, time
   and instruction budgets, preemption, debugger breaks, JIT invalidation,
   and a stop requested by another isolate. What a thread asks of itself
   needs no poll. An isolate's own collector runs at its own allocations.
4. **Every build counts down.** There is no recording build. A build made
   only for recording would be a different program from the one that
   failed.
5. **The allowance counts polls, not time.** The platform chooses each
   allowance to bound how long a request can wait. An instruction budget
   can be given directly as an allowance.
6. **`@nopoll` and interrupt code are unchanged:** they have no polls. A
   `@nopoll` loop that outlasts its time slice cannot be replayed exactly
   by this method, and Eidolon marks such a run.
7. **Isolates observe each other only through messages,** and the result
   of each receive (which message, or none) is obtained at a point the
   platform can record. Frozen values shared without copying are
   immutable, so sharing them reveals no timing. A transferred buffer is
   visible to one isolate at a time. This adds one requirement to the
   isolate decision: a receive may not be a bare read of shared memory.

## Cost

A decrement and a rarely taken branch at each poll, where a load and a
test were planned. The optimizer may charge a counted inner loop once, by
subtracting its trip count before the loop, since the result is the same
for a given binary. Measure when the first back end emits polls, and
again in P9. No code generator emits polls today, so nothing changes yet.

## Deferred

- **Where the allowance lives** (a reserved register or the thread block)
  and the slow path's calling convention: `abi-x86-64.md`, with the first
  back end that polls.
- **`GU_YIELD`'s number and result layout:** Eidolon assigns them at R8
  of its replay plan, and Lub takes them at a pin bump, as the
  convergence plan describes for any call number.
- **The allowance for kernel code,** which is per CPU, not per thread:
  with P11's kernel features.
