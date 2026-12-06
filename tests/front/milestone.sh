#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
profile=${1:-full}
selection=${2:-luau}
case "$profile" in
    ci) samples=1000; seeds=(1); mutations=2000 ;;
    full) samples=2000; seeds=(1 2); mutations=5000 ;;
    *) echo "usage: bash tests/front/milestone.sh [ci|full] [luau|lua5.4]" >&2; exit 2 ;;
esac
case "$selection" in
    luau) runtime=.seed/build/luau ;;
    lua5.4) runtime=${LUA54:-lua5.4} ;;
    *) echo "unknown interpreter: $selection" >&2; exit 2 ;;
esac
for program in "$runtime" .seed/build/luau-ast luac5.1 python3 mypy black; do
    command -v "$program" >/dev/null || { echo "missing required tool: $program" >&2; exit 1; }
done
export LC_ALL=C
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
echo "P1 $profile gate ($selection)"

units=0
for test in tests/front/*.luau; do
    case "${test##*/}" in
        roundtrip.luau|roundtrip_check.luau|robustness.luau) continue ;;
    esac
    "$runtime" "$test"
    units=$((units + 1))
done
python3 tests/front/robustness.py --interpreter "$runtime"
echo "$((units + 1)) standalone Lua test suites passed, plus the round-trip entry point below"
python3 tests/front/test_oracle.py
python3 tests/front/test_interpolation.py
python3 tests/front/test_locations.py --interpreter "$runtime"
python3 tests/front/differential.py "$runtime" 20261205 5000
mypy --strict tests/front/*.py
black --check --line-length 88 tests/front/*.py

generated=()
for seed in "${seeds[@]}"; do
    for kind in expr chunk typed; do
        directory="$work/$kind-$seed"
        python3 tests/front/gen.py --kind "$kind" --count "$samples" --seed "$seed" --out "$directory"
        generated+=("$directory")
    done
done
python3 tests/front/gen.py --kind chunk --dialect lua51 --count "$samples" --seed 1 --out "$work/lua51"
python3 tests/front/roundtrip.py --pinned-corpus "$runtime" >"$work/roundtrip.log" ||
    { cat "$work/roundtrip.log"; exit 1; }
tail -n1 "$work/roundtrip.log"
python3 tests/front/compare.py --pinned-corpus --locations --interpreter "$runtime" "${generated[@]}"
python3 tests/front/compare51.py --accepted-corpus --interpreter "$runtime" "$work/lua51"

python3 tests/front/mutate.py --from .seed/luau --count "$mutations" --seed 1 --out "$work/mut-ref"
if [[ $profile == full ]]; then
    python3 tests/front/mutate.py --from "$work/chunk-1" "$work/chunk-2" --count 5000 --seed 2 --out "$work/mut-chunk"
    python3 tests/front/recovery_check.py --require-coverage --interpreter "$runtime" "$work/mut-ref" "$work/mut-chunk"
    python3 tests/front/mutate.py --from "$work/lua51" --count 1000 --seed 3 --dialect lua51 --out "$work/mut-lua51"
    python3 tests/front/recovery_check.py --interpreter "$runtime" "$work/mut-lua51"
else
    python3 tests/front/recovery_check.py --interpreter "$runtime" "$work/mut-ref"
fi
echo "P1 $profile gate passed ($selection)"
