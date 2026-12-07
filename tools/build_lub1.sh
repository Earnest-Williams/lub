#!/bin/sh
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: build_lub1.sh OUTPUT [LUB0]' >&2
    exit 2
fi
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
profile=${LUB1_HARDWARE_PROFILE:-scalar}
case "$profile" in
    scalar|avx2) ;;
    *) printf 'unknown Lub hardware profile: %s\n' "$profile" >&2; exit 2 ;;
esac
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
seed=${2:-"$scratch/lub0"}
if [ "$#" -eq 1 ]; then
    as --64 -o "$scratch/lub0.o" "$root/bootstrap/x86_64/lub0.s"
    ld -o "$seed" "$scratch/lub0.o"
fi
src="$root/bootstrap/lub1"
while IFS= read -r unit; do
    if [ "$unit" = '@platform' ]; then
        cat -- "${LUB1_PLATFORM_UNIT:-"$src/linux.lub"}"
    elif [ "$unit" = hardware.lub ] && [ "$profile" = avx2 ]; then
        cat -- "$src/hardware-avx2.lub"
    else
        cat -- "$src/$unit"
    fi
done < "$src/manifest" > "$scratch/source"
"$seed" < "$scratch/source" > "$scratch/stage1"
chmod +x "$scratch/stage1"
mkdir -p -- "$(dirname -- "$1")"
cp -- "$scratch/stage1" "$1"
