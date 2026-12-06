#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
LUB1_PLATFORM_UNIT="$root/platform/eidolon/s3.lub" exec sh "$root/tools/build_lub1.sh" "$@"
