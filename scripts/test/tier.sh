#!/usr/bin/env bash
# Run a test tier. See docs/TESTING.md.
#
#   scripts/test/tier.sh core|e2e|all [--full] [paths ...] [pytest options]
#
#   core   tests/core: behavior tests, synthetic data only. Blocks every commit (the whole tier takes about 2-5 min on the lab hosts).
#   e2e    tests/e2e smoke: one shipped query through the MCP stdio server with the default image runner, its rerun,
#          and the refusals (a few minutes). Blocks nothing; on demand and when MCP, lifecycle, runner or delivery
#          code changes. --full adds the other five shipped queries and the fresh-workspace identity cases (before a
#          release, and when the image, the asset set or the executor/runner changes).
#   all    both.
#   Paths given: only they run; a path that does not exist stops the run (exit 2) before anything else.
#
# What it does, in order:
#   1. uses the active Conda environment; compiles every .py file of the checkout (scripts/test/syntax_check.py)
#      and stops with exit 4 naming the file that does not parse; checks this host's environment (Python 3.12,
#      pandas, cooltools, xdist, ...) and stops with exit 3 and the reason when something is missing;
#   2. copies the checkout to a private scratch directory and runs there, so a test never writes into the
#      directory it was started from (never into a frozen snapshot);
#   3. writes SUMMARY.md, junit.xml and pytest.log to this run's record directory and prints the summary.
# Exit code is pytest's (0 = all passed), 2 for a bad argument or path, 3 when the host is not fit, 4 on a syntax error,
# 5 when e2e image cases were skipped because HICAGENT_E2E_CONFIG is unset (the gate checked nothing; core is unaffected).
# Record directory: $(Config().runs)/tests/<run>; scratch copy: $HICAGENT_TEST_SCRATCH (default ~/.cache/hicagent/tests).
set -uo pipefail
tier=${1:-}; shift || true
case "$tier" in
    core) dirs=(tests/core) ;;
    e2e) dirs=(tests/e2e) ;;
    all) dirs=(tests/core tests/e2e) ;;
    *) echo "usage: $0 core|e2e|all [paths ...] [pytest options]" >&2; exit 2 ;;
esac
src=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
host=$(hostname -s)
if [[ -z "${CONDA_PREFIX:-}" || ! -x "$CONDA_PREFIX/bin/python" ]]; then
    echo 'Activate the HiCAgent Conda environment before running tests.' >&2
    exit 3
fi
export PATH="$CONDA_PREFIX/bin:$PATH"

targets=() opts=() full=0
for arg in "$@"; do
    if [[ $arg == --full && ${#opts[@]} -eq 0 ]]; then full=1; continue; fi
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
# Each pytest worker peaks near 2 GiB (8 workers: 15.2 GiB on cornet, 11-21); a unit with a memory cap
# (bandoneon MemoryMax=16G OOM-killed 16 workers) gets at most MemoryMax / 2.5 GiB workers. PYTEST_WORKERS=0 stays serial.
memmax=$(cat "/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max" 2>/dev/null || echo max)
if [[ $memmax =~ ^[0-9]+$ ]] && (( workers > 0 )); then
    cap=$(( memmax * 2 / 5 / 1073741824 )); (( cap < 1 )) && cap=1
    (( workers > cap )) && { echo "workers $workers capped to $cap by the unit's memory limit"; workers=$cap; }
fi
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 HICAGENT_MAX_PROCS=${HICAGENT_MAX_PROCS:-2}
mkdir -p "$TMPDIR"
(( full )) || opts=(-m 'not full' "${opts[@]}")
echo "tier $tier on $host, code $commit: ${targets[*]}"
start=$(date +%s)
# Distribute individual tests, keeping each explicitly marked fixture group on one worker.
python -m pytest -p no:cacheprovider -n "$workers" --dist=loadgroup -q -rfE --basetemp="$work/bt" \
    --junitxml="$out/junit.xml" "${targets[@]}" "${opts[@]}" > "$out/pytest.log" 2>&1
rc=$?

# A gate that checked nothing must not look green: e2e image cases skip when no image config is given.
noimg=0 noimg_msg=""
if [[ $tier == e2e || $tier == all ]]; then
    noimg=$(grep -o 'message="six-query e2e needs the image runner' "$out/junit.xml" 2>/dev/null | wc -l)
    if (( noimg > 0 )); then
        noimg_msg="NOT A PASS: $noimg e2e image cases did not run: HICAGENT_E2E_CONFIG unset (set it to a config whose images directory holds the registered images, or HICAGENT_E2E_RUNNER=host on a machine without them). Exit 5."
        (( rc == 0 )) && rc=5
    fi
fi

python "$src/scripts/test/summary.py" summarize "$out" --tier "$tier" --host "$host" --source "$src" \
    --commit "$commit" --seconds $(( $(date +%s) - start )) --exit "$rc" --load "$(cut -d' ' -f1 /proc/loadavg)"
[[ -n $noimg_msg ]] && { printf '\n%s\n' "$noimg_msg" | tee -a "$out/SUMMARY.md" >&2; }
rm -rf "$work"
exit $rc
