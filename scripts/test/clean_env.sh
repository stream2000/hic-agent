#!/usr/bin/env bash
# Run the default test tier in an offline Apptainer container.
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)
conda_env=$(realpath -e "${CONDA_PREFIX:?Activate the hicagent Conda environment first}")
image=$(realpath -e "${HICAGENT_CLEAN_IMAGE:?Set HICAGENT_CLEAN_IMAGE to a local test image}")
if [[ ! -x "$conda_env/bin/python" || ! -f "$image" ]]; then
    echo "Expected a Conda environment with Python and a local Apptainer image file" >&2
    exit 2
fi

output=${HICAGENT_CLEAN_OUTPUT:-${XDG_STATE_HOME:-$HOME/.local/state}/hicagent/clean-env}
mkdir -p "$output"
output=$(cd "$output" && pwd -P)
if [[ "$output/" == "$repo/"* ]]; then
    echo "Set HICAGENT_CLEAN_OUTPUT outside the checkout" >&2
    exit 2
fi
run=$(mktemp -d "$output/run.XXXXXXXX")
mkdir "$run/home" "$run/results"
printf 'Clean environment test results: %s/results\n' "$run"

# Clear runtime environment overrides before Apptainer parses bind options.
cd "$run"
exec env -i HOME="$HOME" PATH="$PATH" apptainer exec \
    --containall --cleanenv --no-home --no-mount cwd,hostfs,bind-paths \
    --net --network none --pwd /checkout \
    --bind "$repo:/checkout:ro" \
    --bind "$conda_env:/opt/conda/hicagent:ro" \
    --bind "$run:/run/hicagent:rw" \
    "$image" /usr/bin/env -i \
    HOME=/run/hicagent/home HICAGENT_HOME=/run/hicagent/home \
    HICAGENT_RUNS=/run/hicagent/results CONDA_PREFIX=/opt/conda/hicagent \
    HICAGENT_COMMIT="${HICAGENT_COMMIT:-unknown}" \
    PATH=/opt/conda/hicagent/bin:/usr/bin:/bin \
    PYTEST_WORKERS="${PYTEST_WORKERS:-8}" HICAGENT_MAX_PROCS="${HICAGENT_MAX_PROCS:-2}" \
    /bin/bash -c '
        set -eu
        for root in work work2 work3; do
            if [[ -e "/$root" ]]; then
                printf "Unexpected mount or directory: /%s\n" "$root" >&2
                exit 3
            fi
        done
        if awk -F: "NR > 2 && \$1 !~ /^ *lo *\$/ { exit 1 }" /proc/net/dev; then
            echo "Isolation verified: shared roots absent and only loopback networking is visible"
        else
            echo "Unexpected network interface in test container" >&2
            exit 3
        fi
        exec scripts/test/tier.sh all "$@"
    ' clean-env "$@"
