#!/usr/bin/env bash
# Run the test tier. See docs/TESTING.md.
#
#   scripts/test/tier.sh core|all [paths ...] [pytest options]
#
#   core   tests/: the runtime (hicrun), synthetic data only. Blocks every commit. `all` is the same tier.
#          The asset set's own tests run separately: scripts/test/integration.sh in the assets repository.
#   Paths given: only they run; a path that does not exist stops the run (exit 2) before anything else.
#
# What it does, in order:
#   1. uses the active Conda environment; compiles every .py file of the checkout (scripts/test/syntax_check.py),
#      and src/ and assets/ again under the Python bin/hic runs (HICRUN_PYTHON, else /usr/bin/python3)
#      and stops with exit 4 naming the file that does not parse; checks this host's environment (Python 3.12,
#      PyYAML, pytest, xdist, ...) and stops with exit 3 and the reason when something is missing;
#   2. copies the checkout to a private scratch directory and runs there, so a test never writes into the
#      directory it was started from (never into a frozen snapshot);
#   3. writes SUMMARY.md, junit.xml and pytest.log to this run's record directory and prints the summary.
# Exit code is pytest's (0 = all passed), 2 for a bad argument or path, 3 when the host is not fit, 4 on a syntax error.
# Record directory: $(Config().runs)/tests/<run>; scratch copy: $HICAGENT_TEST_SCRATCH (default ~/.cache/hicagent/tests).
set -uo pipefail
tier=${1:-}; shift || true
case "$tier" in
    core|all) dirs=(tests) ;;                # the runtime (hicrun)
    *) echo "usage: $0 core|all [paths ...] [pytest options]" >&2; exit 2 ;;
esac
src=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
[[ -d "$src/eval/tests" ]] && dirs+=(eval/tests)   # the evaluation questions' own test, where eval/ is present
host=$(hostname -s)
if [[ -z "${CONDA_PREFIX:-}" || ! -x "$CONDA_PREFIX/bin/python" ]]; then
    echo 'Activate the HiCAgent Conda environment before running tests.' >&2
    exit 3
fi
export PATH="$CONDA_PREFIX/bin:$PATH"

targets=() opts=()
for arg in "$@"; do
    if [[ $arg == -* || ${#opts[@]} -gt 0 ]]; then
        opts+=("$arg")
    elif [[ -e "$src/${arg%%::*}" ]]; then
        targets+=("$arg")
    else
        echo "not run: no such test path in $src: $arg" >&2
        exit 2
    fi
done
[[ ${#targets[@]} -eq 0 ]] && targets=("${dirs[@]}")

source "$src/scripts/test/claim_run.sh"
claim_run "$tier" || exit 3
if ! python "$src/scripts/test/syntax_check.py" "$src" > "$out/SYNTAX.txt" 2>&1; then
    cat "$out/SYNTAX.txt"; echo "not run: syntax errors (record: $out/SYNTAX.txt)"
    rm -rf "$work"; exit 4
fi
# the runtime and the asset set also under the Python bin/hic runs (HICRUN_PYTHON, else /usr/bin/python3, often older
# than the environment's): a construct only a newer Python parses breaks hic there
launcher_python=${HICRUN_PYTHON:-/usr/bin/python3}
if [[ -x "$launcher_python" ]]; then
    for part in src assets; do
        if [[ -d "$src/$part" ]] && ! "$launcher_python" "$src/scripts/test/syntax_check.py" "$src/$part" >> "$out/SYNTAX.txt" 2>&1; then
            cat "$out/SYNTAX.txt"; echo "not run: $part does not parse under $launcher_python, which bin/hic runs (record: $out/SYNTAX.txt)"
            rm -rf "$work"; exit 4
        fi
    done
fi
if ! python "$src/scripts/test/summary.py" preflight > "$out/PREFLIGHT.txt" 2>&1; then
    cat "$out/PREFLIGHT.txt"; echo "not run: $host is not fit for tests (see above); record: $out/PREFLIGHT.txt"
    rm -rf "$work"; exit 3
fi

commit=$(git -C "$src" rev-parse --short HEAD 2>/dev/null || cat "$src/COMMIT" 2>/dev/null || echo "${HICAGENT_COMMIT:-unknown}")
if ! rsync -a --exclude .git --exclude __pycache__ --exclude .pytest_cache --exclude scratch "$src/" "$work/code/"; then
    rm -rf "$work"
    exit 3
fi
cd "$work/code"
export PYTHONPATH="$work/code/src:$work/code" HICAGENT_ROOT="$work/code" TMPDIR="$work/tmp"
workers=${PYTEST_WORKERS:-${HICAGENT_MAX_PROCS:-}}
if [[ -z "$workers" ]]; then
    cpus=$(nproc)
    workers=$(( cpus < 32 ? cpus : 32 ))
fi
# Each pytest worker peaks near 2 GiB (8 workers: 15.2 GiB measured); a unit with a memory cap (MemoryMax=16G
# OOM-killed 16 workers) gets at most MemoryMax / 2.5 GiB workers. PYTEST_WORKERS=0 stays serial.
memmax=$(cat "/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max" 2>/dev/null || echo max)
if [[ $memmax =~ ^[0-9]+$ ]] && (( workers > 0 )); then
    cap=$(( memmax * 2 / 5 / 1073741824 )); (( cap < 1 )) && cap=1
    (( workers > cap )) && { echo "workers $workers capped to $cap by the unit's memory limit"; workers=$cap; }
fi
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 HICAGENT_MAX_PROCS=${HICAGENT_MAX_PROCS:-2}
mkdir -p "$TMPDIR"
echo "tier $tier on $host, code $commit: ${targets[*]}"
start=$(date +%s)
# Distribute individual tests across the workers.
python -m pytest -p no:cacheprovider -n "$workers" --dist=load -q -rfE --basetemp="$work/bt" \
    --junitxml="$out/junit.xml" "${targets[@]}" "${opts[@]}" > "$out/pytest.log" 2>&1
rc=$?

python "$src/scripts/test/summary.py" summarize "$out" --tier "$tier" --host "$host" --source "$src" \
    --commit "$commit" --seconds $(( $(date +%s) - start )) --exit "$rc" --load "$(cut -d' ' -f1 /proc/loadavg)"
rm -rf "$work"
exit $rc
