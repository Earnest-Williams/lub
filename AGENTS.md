# Start here

1. [README](README.md): what Lub is, what works today, and the status of
   each specification.
2. [Eidolon's purpose page](https://github.com/Earnest-Williams/eidolon/blob/main/docs/purpose.md),
   section "Lub". When Lub's goals conflict, the systems tier that can build
   Eidolon wins.
3. The [roadmap](docs/roadmap.md) phase you are working on, and the
   specification it names in [`docs/spec/`](docs/spec/). Recorded choices
   are in [`docs/decisions/`](docs/decisions/). A new language decision is
   Earnest's to make; record it there.

# Rules

- **No version is stable** until Earnest says so. Don't add compatibility
  code, migration or version negotiation for earlier versions.
- **Licence boundary.** Lub is MIT; Eidolon is all rights reserved. Never
  copy Eidolon code into this repository. CI fetches it at a pinned revision
  instead ([ground rules](https://github.com/Earnest-Williams/eidolon/blob/main/docs/lub-convergence.md#ground-rules)).
- **`lub1`'s own source must stay inside S3**, the last level of the
  [bootstrap subset](docs/spec/bootstrap-subset.md), so that `lub0` can
  build it.
- When behaviour changes, update the specification's status and the README's
  "What works today" in the same pull request.

# Build and test

On Linux x86-64 with GCC, binutils, GDB and Python 3:

```sh
sh tools/build_lub1.sh /tmp/lub1                  # lub0 builds lub1
python3 tools/check.py                            # ABI fixtures
python3 tests/bootstrap/native.py                 # the seed
python3 tests/bootstrap/fixed_point.py /tmp/fp    # lub1 rebuilds itself
python3 -B tests/p2/check.py                      # IR back end
```

The other suites need Eidolon's ELF checker or a pinned Luau build. Their
exact commands are in [`.github/workflows/`](.github/workflows/).
