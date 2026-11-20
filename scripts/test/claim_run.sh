# Sourced by tier.sh. claim_run <tier> sets run, out and work to this run's own two directories:
#   <Config().runs>/tests/<run>/ (record) and $test_scratch/<run>/ (private copy of the code).
# <run> is <date-time>-<host>-<tier>-<pid>; each directory is made with a plain mkdir, which fails when the name is
# taken, so two runs started together never share one.
claim_run() {
    local tier=$1 base root
    root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
    base=$(PYTHONPATH="$root/src${PYTHONPATH:+:$PYTHONPATH}" python -c 'from hicagent_config import Config; print(Config().runs / "tests")') || return 1
    test_scratch="${HICAGENT_TEST_SCRATCH:-${XDG_CACHE_HOME:-$HOME/.cache}/hicagent/tests}"
    local stem name i
    stem="$(date +%Y%m%d-%H%M%S)-$(hostname -s)-$tier-$$"
    mkdir -p "$base" "$test_scratch" || return 1
    for i in 0 1 2 3 4 5 6 7 8 9; do
        name=$stem
        [[ $i -gt 0 ]] && name="$stem-$RANDOM"
        if mkdir "$base/$name" 2>/dev/null; then
            if mkdir "$test_scratch/$name" 2>/dev/null; then
                run=$name out="$base/$name" work="$test_scratch/$name"
                return 0
            fi
            rmdir "$base/$name"
        fi
    done
    echo "could not claim a run directory under $base and $test_scratch" >&2
    return 1
}
