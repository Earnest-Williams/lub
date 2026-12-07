#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
profile=${1:-full}
selection=${2:-luau}
case "$profile" in
    ci) samples=1000; seeds=(1); mutations=2000 ;;
    full) samples=2000; seeds=(1 2); mutations=5000 ;;
    *) echo "usage: bash tests/front/milestone.sh [ci|full] [luau|lua5.4] [seed ...]" >&2; exit 2 ;;
esac
if (( $# > 2 )); then
    seeds=("${@:3}")
fi
if [[ $profile == full ]] && (( ${#seeds[@]} != 2 )); then
    echo "full profile requires exactly two seeds" >&2
    exit 2
fi
for seed in "${seeds[@]}"; do
    [[ $seed =~ ^[0-9]+$ ]] || { echo "invalid seed: $seed" >&2; exit 2; }
done
if [[ $profile == full && ${seeds[0]} == "${seeds[1]}" ]]; then
    echo "full profile requires different seeds" >&2
    exit 2
fi
trap 'rc=$?; echo "P1 $profile gate failed ($selection; seeds: ${seeds[*]}; exit $rc)" >&2; exit "$rc"' ERR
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
echo "P1 $profile gate ($selection; seeds: ${seeds[*]})"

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
python3 tests/front/test_mutate.py
python3 tests/front/test_interpolation.py
python3 tests/front/test_locations.py --interpreter "$runtime"
python3 tests/front/test_resolution.py --interpreter "$runtime"
python3 tests/front/differential.py "$runtime" "${seeds[0]}" 5000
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
python3 tests/front/gen.py --kind chunk --dialect lua51 --count "$samples" --seed "${seeds[0]}" --out "$work/lua51"
reject_count=$((samples / 10))
for dialect in luau lua51; do
    python3 tests/front/gen.py --kind chunk --dialect "$dialect" --reject \
        --count "$reject_count" --seed "${seeds[0]}" --out "$work/reject-$dialect"
done
python3 tests/front/test_acceptance.py --interpreter "$runtime" \
    --reject-luau "$work/reject-luau" --reject-lua51 "$work/reject-lua51"
python3 tests/front/roundtrip.py --pinned-corpus "$runtime" >"$work/roundtrip.log" ||
    { cat "$work/roundtrip.log"; exit 1; }
tail -n1 "$work/roundtrip.log"
python3 tests/front/compare.py --pinned-corpus --locations --resolve --interpreter "$runtime" "${generated[@]}"
python3 tests/front/compare51.py --accepted-corpus --interpreter "$runtime" "$work/lua51"

python3 tests/front/mutate.py --from .seed/luau --count "$mutations" --seed "${seeds[0]}" --out "$work/mut-ref"
if [[ $profile == full ]]; then
    python3 tests/front/mutate.py --from "$work/chunk-${seeds[0]}" "$work/chunk-${seeds[1]}" \
        --count 3500 --seed "${seeds[1]}" --out "$work/mut-chunk"
    python3 tests/front/mutate.py --from "$work/typed-${seeds[0]}" "$work/typed-${seeds[1]}" \
        --count 1500 --seed "${seeds[1]}" --out "$work/mut-typed"
    python3 tests/front/recovery_check.py --require-coverage --interpreter "$runtime" "$work/mut-ref" "$work/mut-chunk" "$work/mut-typed"
    python3 tests/front/mutate.py --from "$work/lua51" --count 1000 --seed "${seeds[1]}01" --dialect lua51 --out "$work/mut-lua51"
    python3 tests/front/recovery_check.py --interpreter "$runtime" "$work/mut-lua51"
else
    python3 tests/front/recovery_check.py --interpreter "$runtime" "$work/mut-ref"
fi
echo "P1 $profile gate passed ($selection)"
