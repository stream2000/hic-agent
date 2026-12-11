#!/usr/bin/env bash
# HiCAgent installer. Installs `hic` (hicrun) and the analysis library into ~/.hicagent and the `hic` command into
# ~/.local/bin. No root, nothing outside your home; a rerun upgrades. Read it before you run it: usage() below is
# its help (`curl ... | bash -s -- --help` prints it), with every option and what it does.
#
# Everything is inside main(), called on the last line: a download cut short runs nothing.

set -euo pipefail

usage() {
    cat <<'HELP'
HiCAgent installer. Installs `hic` (hicrun) and the analysis library into ~/.hicagent and the `hic` command into
~/.local/bin. No root, nothing outside your home; a rerun upgrades. Read it before you run it.

  curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
  curl -fsSL .../install.sh | bash -s -- --yes          # answer yes to every question (no terminal needed)
  bash install.sh [options]                              # from a clone

Options:
  --from <source>      where the code comes from (or HICAGENT_SOURCE): a git repository (URL or local path, bare or
                       not), or an http(s) URL or path of a .tar.gz made by scripts/release/publish_installer.sh,
                       with its .sha256 beside it. Default: the GitHub repository.
  --assets-from <src>  the analysis library's git repository, when the submodule's own URL does not resolve from the source
                       (or HICAGENT_ASSETS_SOURCE)
  --version <ref>      the branch, tag or commit (whole or its first characters) to install from a git source
                       (default main; or HICAGENT_VERSION)
  --prefix <dir>       install into <dir> instead of ~/.hicagent: a new or empty folder, or an earlier install's.
                       Everything then stays in <dir>: the hic command is <dir>/bin/hic, no rc file is changed and
                       no agent is linked, unless --bin-dir or --agents asks for it
  --bin-dir <dir>      where the hic command goes (default ~/.local/bin; with --prefix, <prefix>/bin)
  --images <dir>       compute images are in (or are pulled into) <dir>; written into the config
  --references <dir>   reference tables are in (or are made in) <dir>; written into the config
  --edition light|full which images the analyses run in (or HICAGENT_EDITION); written into the config as
                       prefer_light_images. light (a new install's default): a small image registered as giving the
                       same outputs stands in where one is registered (custardpy-slim-3.6.1, 1.4 GB, for 71 analyses
                       and the comparison step of custardpy-3.6.1, 27.6 GB), so a first result takes minutes. full:
                       every analysis runs in the image it names. A rerun
                       without it keeps the config as it is; `hic settings set prefer_light_images false --reason ...`
                       switches later
  --no-agents          do not link the HiCAgent skill into your coding agents
  --agents             link it also with --prefix
  --no-modify-path     never offer to add the bin folder to your shell's rc file (or HICAGENT_NO_MODIFY_PATH=1)
  -y, --yes            answer yes to every question (add the PATH line)
  --dry-run            print what would be done; change nothing
  --uninstall          remove what the installer made, as its receipt <prefix>/installed.tsv lists it (it shows
                       the list first); your data, config and images stay

What it does, one line each: checks the system; gets the code (git, else the tarball); finds or makes a Python with
PyYAML (uv makes a private one when needed); writes the hic command; writes ~/.hicagent/config.yaml (kept on a
rerun); checks for Apptainer, Docker or Podman (prints how to install one); links the skill into Claude Code, Codex and the other agents found
(`hic setup agents`); runs `hic doctor`. It sends nothing anywhere but the downloads it names. Each file or folder
it makes is recorded in <prefix>/installed.tsv, and --uninstall removes those and nothing else.
HELP
}

DEFAULT_SOURCE="https://github.com/stream2000/hic-agent.git"   # publish_installer.sh may set another
DEFAULT_ASSETS_SOURCE=""                                        # publish_installer.sh may set one
DEFAULT_VERSION="main"
DEFAULT_IMAGES=""                                               # publish_installer.sh may set one
DEFAULT_REFERENCES=""                                           # publish_installer.sh may set one
UV_BASE="https://github.com/astral-sh/uv/releases/latest/download"
MARK="# hic launcher, written by the HiCAgent installer"

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then B=$'\033[1m' Y=$'\033[33m' R=$'\033[31m' N=$'\033[0m'; else B="" Y="" R="" N=""; fi
say()  { printf '%s\n' "$*"; }
step() { printf '%s==>%s %s\n' "$B" "$N" "$*"; }
warn() { printf '%s  ! %s%s\n' "$Y" "$*" "$N" >&2; }
die()  { printf '%serror: %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
run()  { if [ "$DRY" = 1 ]; then say "    would run: $*"; else "$@"; fi; }

# A yes/no question: yes with --yes; else read from the terminal (also when the script came through a pipe); no
# terminal: the default given.
ask_yes() {
    local question=$1 default=${2:-n} answer=""
    [ "$YES" = 1 ] && return 0
    if [ "$DRY" = 0 ] && { : </dev/tty; } 2>/dev/null; then
        printf '%s [%s] ' "$question" "$([ "$default" = y ] && echo Y/n || echo y/N)" >/dev/tty
        read -r answer </dev/tty || answer=""
    fi
    answer=${answer:-$default}
    case $answer in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

download() {   # url target
    if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 3 -o "$2" "$1"
    elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
    else die "neither curl nor wget is installed"; fi
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
    else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

verify_sha256() {   # file, file holding the expected digest first
    local want got
    want=$(cut -d' ' -f1 <"$2" | head -n1)
    got=$(sha256_of "$1")
    [ "$want" = "$got" ] || die "$(basename "$1"): sha256 $got, not the published $want"
}

is_git_source() {
    case $1 in
        *.tar.gz|*.tgz) return 1 ;;
        *.git|git@*|ssh://*|git://*) return 0 ;;
        http://*|https://*) return 1 ;;
    esac
    [ -d "$1" ] && { [ -d "$1/.git" ] || [ -f "$1/.git" ] || [ -f "$1/HEAD" ]; }
}

# ---- steps -----------------------------------------------------------------------------------------------------------

refuse_sudo() {
    if [ -n "${SUDO_USER:-}" ] && [ "$(id -u)" = 0 ]; then
        die "do not run the installer with sudo: it would install into root's home ($HOME), where your own account
       cannot use it. HiCAgent needs no root. Run it as yourself:
         curl -fsSL <the same URL> | bash"
    fi
}

# The receipt: one line per file or folder this installer made (made<TAB>path), and the PATH line it added
# (rcline<TAB>rc file<TAB>line). --uninstall removes exactly these.
made() {
    [ "$DRY" = 1 ] && return 0
    local path
    for path in "$@"; do
        [ -e "$path" ] || continue
        grep -qxF "made	$path" "$PREFIX/installed.tsv" 2>/dev/null || printf 'made\t%s\n' "$path" >>"$PREFIX/installed.tsv"
    done
}

# A prefix is ours when it is hic's own folder (~/.hicagent), holds the receipt, or holds an install made before the
# receipt existed (hic-agent/bin/hic). Anything else that exists and is not empty is someone else's folder.
check_prefix() {
    [ "$PREFIX" = "$HOME/.hicagent" ] || [ -f "$PREFIX/installed.tsv" ] || [ -f "$PREFIX/hic-agent/bin/hic" ] && return 0
    [ -d "$PREFIX" ] && [ -n "$(ls -A "$PREFIX" 2>/dev/null)" ] || return 0
    die "$PREFIX exists, is not empty and is not a HiCAgent install: give a new or empty folder (--prefix
       $PREFIX/hicagent, or leave --prefix out for ~/.hicagent); uninstall would not know which files there are hic's"
}

check_system() {
    local os arch
    os=$(uname -s) arch=$(uname -m)
    case $os in Linux|Darwin) ;; *) die "HiCAgent runs on Linux (and macOS with Docker), not $os" ;; esac
    case $arch in x86_64|amd64|aarch64|arm64) ;; *) die "unsupported processor $arch" ;; esac
    command -v tar >/dev/null 2>&1 || die "tar is needed"
    say "    $os $arch; user $(id -un); installing into $PREFIX"
    [ "$(id -u)" = 0 ] && warn "running as root (a container?): installing into root's home"
    return 0
}

get_code() {   # into $PREFIX/hic-agent
    local dest=$PREFIX/hic-agent
    if is_git_source "$SOURCE"; then
        command -v git >/dev/null 2>&1 || die "git is not installed: install git, or give --from <a .tar.gz URL>"
        local into=$dest
        if [ -d "$dest/.git" ]; then
            say "    upgrading $dest from $SOURCE ($VERSION)"
            run git -C "$dest" remote set-url origin "$SOURCE"
        else
            if [ -e "$dest" ]; then     # a tarball install of ours is replaced, as a tarball upgrade does
                [ -f "$dest/VERSION" ] && [ -f "$dest/bin/hic" ] \
                    || die "$dest exists and is neither a git checkout nor a tarball install of hic: move it away first"
                say "    replacing the tarball install in $dest with $SOURCE ($VERSION)"
                into=$dest.new
                run rm -rf "$into"
            else
                say "    cloning $SOURCE ($VERSION) into $dest"
            fi
            run mkdir -p "$into"
            run git -C "$into" init -q
            run git -C "$into" remote add origin "$SOURCE"
        fi
        local target=FETCH_HEAD
        if ! { run git -C "$into" fetch -q --depth 1 origin "$VERSION" 2>/dev/null \
               || run git -C "$into" fetch -q origin "$VERSION" 2>/dev/null; }; then
            # a commit by its first characters, which a server does not fetch by name: its branches and tags, then
            # the commit among them
            run git -C "$into" fetch -q --tags origin '+refs/heads/*:refs/remotes/origin/*' \
                || die "could not fetch from $SOURCE"
            target=$(git -C "$into" rev-parse -q --verify "$VERSION^{commit}") \
                || die "--version $VERSION: no branch, tag or commit of that name in $SOURCE"
        fi
        # eval/ (the lab's evaluation questions and judging sheets) is never checked out: a lab repository has it, a
        # public one does not, and an install is the same either way
        run git -C "$into" config core.sparseCheckout true
        [ "$DRY" = 1 ] || { mkdir -p "$into/.git/info" && printf '/*\n!/eval/\n' > "$into/.git/info/sparse-checkout"; }
        run git -C "$into" checkout -q -f --detach "$target"
        if [ -n "$ASSETS_SOURCE" ]; then
            run git -C "$into" config submodule.assets.url "$ASSETS_SOURCE"
        else
            run git -C "$into" submodule sync -q
        fi
        run git -C "$into" -c protocol.file.allow=always submodule update -q --init --force --recursive \
            || die "could not fetch the analysis library (submodule assets); give its repository with --assets-from"
        if [ "$into" != "$dest" ]; then
            run rm -rf "$dest.old"; run mv "$dest" "$dest.old"; run mv "$into" "$dest"; run rm -rf "$dest.old"
        fi
        [ "$DRY" = 1 ] || say "    code $(git -C "$dest" rev-parse --short HEAD), assets $(git -C "$dest/assets" rev-parse --short HEAD)"
    else
        local tmp=$WORKDIR/source.tar.gz
        say "    downloading $SOURCE"
        if [ "$DRY" = 1 ]; then say "    would download it and its .sha256, check, and unpack into $dest"; return; fi
        case $SOURCE in
            http://*|https://*) download "$SOURCE" "$tmp"; download "$SOURCE.sha256" "$tmp.sha256" \
                                    || die "no $SOURCE.sha256 to check the download against" ;;
            *) cp "$SOURCE" "$tmp"; cp "$SOURCE.sha256" "$tmp.sha256" || die "no $SOURCE.sha256 beside it" ;;
        esac
        verify_sha256 "$tmp" "$tmp.sha256"
        rm -rf "$dest.new" && mkdir -p "$dest.new"
        tar -xzf "$tmp" -C "$dest.new" --strip-components 1
        [ -f "$dest.new/bin/hic" ] && [ -f "$dest.new/assets/images.yaml" ] || die "the tarball holds no hic-agent with its analysis library (assets)"
        rm -rf "$dest.old"; [ -e "$dest" ] && mv "$dest" "$dest.old"
        mv "$dest.new" "$dest" && rm -rf "$dest.old"
        say "    sha256 checked; $(cat "$dest/VERSION" 2>/dev/null || echo unpacked)"
    fi
    made "$dest"
}

python_ok() {   # path: Python 3.10+ with PyYAML
    "$1" -c 'import sys, yaml; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

get_python() {
    local cand
    if [ -x "$PREFIX/python/bin/python" ] && python_ok "$PREFIX/python/bin/python"; then
        PYTHON=$PREFIX/python/bin/python; say "    $PYTHON (private, made earlier)"
        made "$PREFIX/python" "$PREFIX/python-builds" "$PREFIX/cache/uv" "$PREFIX/bin/uv"
        return
    fi
    for cand in python3 /usr/bin/python3 /usr/local/bin/python3; do
        cand=$(command -v "$cand" 2>/dev/null) || continue
        if python_ok "$cand"; then PYTHON=$cand; say "    $cand ($("$cand" --version 2>&1)) with PyYAML"; return; fi
    done
    say "    no Python 3.10+ with PyYAML here: making a private one with uv in $PREFIX/python"
    local uv
    uv=$(command -v uv 2>/dev/null || true)
    if [ -z "$uv" ]; then
        local arch target
        arch=$(uname -m); [ "$arch" = arm64 ] && arch=aarch64; [ "$arch" = amd64 ] && arch=x86_64
        case $(uname -s) in Linux) target=$arch-unknown-linux-gnu ;; Darwin) target=$arch-apple-darwin ;; esac
        uv=$PREFIX/bin/uv
        if [ "$DRY" = 1 ]; then say "    would download uv ($UV_BASE/uv-$target.tar.gz) and check its sha256"
        else
            download "$UV_BASE/uv-$target.tar.gz" "$WORKDIR/uv.tar.gz"
            download "$UV_BASE/uv-$target.tar.gz.sha256" "$WORKDIR/uv.tar.gz.sha256"
            verify_sha256 "$WORKDIR/uv.tar.gz" "$WORKDIR/uv.tar.gz.sha256"
            mkdir -p "$PREFIX/bin"
            tar -xzf "$WORKDIR/uv.tar.gz" -C "$WORKDIR"
            cp "$WORKDIR/uv-$target/uv" "$uv" && chmod +x "$uv"
            made "$uv"
            say "    uv $("$uv" --version | cut -d' ' -f2) (sha256 checked) in $PREFIX/bin"
        fi
    fi
    export UV_PYTHON_INSTALL_DIR=$PREFIX/python-builds UV_CACHE_DIR=$PREFIX/cache/uv
    run "$uv" venv -q --allow-existing --python 3.12 "$PREFIX/python"
    run "$uv" pip install -q --python "$PREFIX/python/bin/python" pyyaml
    PYTHON=$PREFIX/python/bin/python
    made "$PREFIX/python" "$PREFIX/python-builds" "$PREFIX/cache/uv"
}

write_launcher() {
    local target=$BIN_DIR/hic
    if [ -e "$target" ] && ! grep -qF "$MARK" "$target" 2>/dev/null; then
        die "$target exists and is not hic's launcher: move it away first"
    fi
    local config_line=""
    [ "$PREFIX" != "$HOME/.hicagent" ] && config_line="export HICRUN_CONFIG=\"\${HICRUN_CONFIG:-$PREFIX/config.yaml}\""
    if [ "$DRY" = 1 ]; then say "    would write $target"; return; fi
    mkdir -p "$BIN_DIR"
    cat >"$target" <<EOF
#!/usr/bin/env bash
$MARK (rerun it to upgrade; install.sh --uninstall removes this file)
export HICRUN_PYTHON="\${HICRUN_PYTHON:-$PYTHON}"
$config_line
exec "$PREFIX/hic-agent/bin/hic" "\$@"
EOF
    chmod +x "$target"
    made "$target"
    say "    $target"
}

path_line() {
    case ":$PATH:" in *":$BIN_DIR:"*) say "    $BIN_DIR is on PATH"; return ;; esac
    local line="export PATH=\"$BIN_DIR:\$PATH\"" rc
    case ${SHELL:-} in */zsh) rc=$HOME/.zshrc ;; */bash) rc=$HOME/.bashrc ;; *) rc=$HOME/.profile ;; esac
    if [ "$NO_MODIFY_PATH" = 1 ]; then
        say "    $BIN_DIR is not on PATH; add it yourself: $line"; export PATH="$BIN_DIR:$PATH"; return
    fi
    if [ -f "$rc" ] && grep -Fxq "$line" "$rc"; then
        say "    $rc already adds $BIN_DIR (open a new shell)"; RC_ADDED=1; export PATH="$BIN_DIR:$PATH"; return
    fi
    say "    $BIN_DIR is not on PATH. The line that adds it: $line"
    if ask_yes "    Append it to $rc?" n; then
        if [ "$DRY" = 1 ]; then say "    would append it to $rc"; else
            printf '\n# added by the HiCAgent installer\n%s\n' "$line" >>"$rc"
            printf 'rcline\t%s\t%s\n' "$rc" "$line" >>"$PREFIX/installed.tsv"
            RC_ADDED=1
            say "    added to $rc (open a new shell, or run the line above)"
        fi
    else
        say "    not added: run the line above, or add it to $rc"
    fi
    export PATH="$BIN_DIR:$PATH"
}

hic() { if [ "$DRY" = 1 ]; then say "    would run: hic $*"; else "$BIN_DIR/hic" "$@"; fi; }

write_config() {
    local args=(setup config)
    [ "$PREFIX" != "$HOME/.hicagent" ] && args+=(--path "$PREFIX/config.yaml")
    [ -n "$IMAGES" ] && args+=(--set "images=$IMAGES")
    [ -n "$REFERENCES" ] && args+=(--set "references=$REFERENCES")
    case $EDITION in
        light) args+=(--set prefer_light_images=true) ;;
        full)  args+=(--set prefer_light_images=false) ;;
    esac
    hic "${args[@]}" | sed 's/^/    /'
}

engine_name() {
    local e
    for e in apptainer singularity docker podman; do command -v $e >/dev/null 2>&1 && { echo $e; return; }; done
    echo none
}

check_engine() {
    local e
    e=$(engine_name)
    if [ "$e" = none ]; then
        warn "no container engine (Apptainer, Docker or Podman): every analysis runs in one; the doctor below says how to install one"
    else
        say "    $($e --version 2>&1 | head -n1)"
    fi
}

ours_launcher() {   # the hic command in $BIN_DIR, when it is hic's launcher for this prefix
    [ -f "$1" ] && grep -qF "$MARK" "$1" && grep -qF "$PREFIX/hic-agent/bin/hic" "$1"
}

uninstall() {
    local receipt=$PREFIX/installed.tsv items=() kind path launcher=$BIN_DIR/hic
    [ -f "$receipt" ] || die "no install receipt at $receipt: nothing removed (an install from before the receipt:
       run the installer once more with the same --prefix, which writes it, then --uninstall)"
    while IFS=$'\t' read -r kind path _; do
        [ "$kind" = made ] && [ -e "$path" ] || continue
        case $path in */hic) ours_launcher "$path" && launcher=$path ;; esac     # wherever that install wrote it
        case $path in "$PREFIX"/?*) ;; */hic) ours_launcher "$path" || continue ;; *) continue ;; esac
        items+=("$path")
    done <"$receipt"
    BIN_DIR=$(dirname "$launcher")
    say "This removes:"
    for path in "${items[@]}"; do say "  $path"; done
    ours_launcher "$BIN_DIR/hic" && say "  the skill links in your agents (hic setup agents --remove)"
    grep '^rcline' "$receipt" | while IFS=$'\t' read -r _ rc line; do say "  the line '$line' in $rc"; done || true
    say "It keeps everything else in $PREFIX: your config, registry, work folder, images, references and downloaded maps."
    [ "$DRY" = 1 ] && return
    ask_yes "Remove them?" n || { say "Nothing removed."; return; }
    if ours_launcher "$BIN_DIR/hic"; then "$BIN_DIR/hic" setup agents --remove || true; fi
    { grep '^rcline' "$receipt" || true; } | while IFS=$'\t' read -r _ rc line; do
        [ -f "$rc" ] || continue
        { grep -vFx -e "$line" -e '# added by the HiCAgent installer' "$rc" || true; } >"$rc.hicagent-tmp"
        cat "$rc.hicagent-tmp" >"$rc" && rm -f "$rc.hicagent-tmp"
    done
    for path in "${items[@]}"; do rm -rf "$path"; done
    rm -f "$receipt"
    for path in "$PREFIX/cache" "$PREFIX/bin"; do rmdir "$path" 2>/dev/null || true; done   # only when left empty
    say "Removed. To delete your data too: rm -rf $PREFIX"
}

installed_version() {   # the code now in $PREFIX/hic-agent: its commit, or the tarball's VERSION line
    local d=$PREFIX/hic-agent
    if [ -d "$d/.git" ]; then git -C "$d" rev-parse --short HEAD 2>/dev/null
    elif [ -f "$d/VERSION" ]; then head -n1 "$d/VERSION" | sed 's/.*(\([0-9a-f]*\)).*/\1/'
    fi
    return 0
}

path_reminder() {   # the hic of `hic ...` above, when the user's shell does not find it by that name
    [ "$ON_PATH" = 1 ] && return
    if [ "$RC_ADDED" = 1 ]; then say "  (open a new shell first, or: export PATH=\"$BIN_DIR:\$PATH\")"
    else say "  ($BIN_DIR is not on PATH: run $BIN_DIR/hic, or first: export PATH=\"$BIN_DIR:\$PATH\")"; fi
}

final_screen() {   # what to do next is read from this machine (hic doctor --next), not asked
    local agents linked="" now
    now=$(installed_version)
    agents=$("$BIN_DIR/hic" setup agents --list 2>/dev/null)
    [ "$NO_AGENTS" = 1 ] && linked=" (skill not linked: ${NO_AGENTS_WHY:---no-agents})"
    say ""
    say "${B}HiCAgent is installed${N} in $PREFIX (config $PREFIX/config.yaml)."
    say "  Command:  $BIN_DIR/hic$([ "$ON_PATH" = 1 ] && echo ' (on PATH)')"
    say "  Agents:   ${agents:-none found}$linked"
    say "  Engine:   $(engine_name)"
    if [ -n "$OLD_VERSION" ]; then   # an upgrade: the results are there already
        if [ "$OLD_VERSION" = "$now" ]; then say "  Updated:  already $now; your results: hic ui   (hic history lists them)"
        else say "  Updated:  $OLD_VERSION -> $now; your results: hic ui   (hic history lists them)"; fi
        path_reminder
        return
    fi
    say "  Next:"
    "$BIN_DIR/hic" doctor --next 2>/dev/null || true
    path_reminder
}

main() {
    SOURCE=${HICAGENT_SOURCE:-$DEFAULT_SOURCE}
    ASSETS_SOURCE=${HICAGENT_ASSETS_SOURCE:-$DEFAULT_ASSETS_SOURCE}
    VERSION=${HICAGENT_VERSION:-$DEFAULT_VERSION}
    PREFIX="" BIN_DIR="" PYTHON="" IMAGES=$DEFAULT_IMAGES REFERENCES=$DEFAULT_REFERENCES AGENTS_ASKED=0 RC_ADDED=0
    EDITION=${HICAGENT_EDITION:-}
    NO_AGENTS=0 NO_MODIFY_PATH=${HICAGENT_NO_MODIFY_PATH:-0} YES=0 DRY=0 UNINSTALL=0
    while [ $# -gt 0 ]; do
        case $1 in
            --from) SOURCE=$2; shift ;;
            --assets-from) ASSETS_SOURCE=$2; shift ;;
            --version) VERSION=$2; shift ;;
            --prefix) PREFIX=$2; shift ;;
            --images) IMAGES=$2; shift ;;
            --references) REFERENCES=$2; shift ;;
            --edition) EDITION=$2; shift ;;
            --bin-dir) BIN_DIR=$2; shift ;;
            --no-agents) NO_AGENTS=1 ;;
            --agents) AGENTS_ASKED=1 ;;
            --no-modify-path) NO_MODIFY_PATH=1 ;;
            -y|--yes) YES=1 ;;
            --dry-run) DRY=1 ;;
            --uninstall) UNINSTALL=1 ;;
            -h|--help) usage; exit 0 ;;
            *) die "unknown option $1 (--help lists them)" ;;
        esac
        shift
    done
    case $EDITION in ""|light|full) ;; *) die "--edition takes light or full, not $EDITION" ;; esac
    refuse_sudo
    # --prefix keeps every file the installer writes under it: the hic command, no rc line, no agent's skill link,
    # unless --bin-dir or --agents says otherwise (a test install must not replace the user's own hic)
    if [ -n "$PREFIX" ]; then
        if [ -z "$BIN_DIR" ]; then BIN_DIR=$PREFIX/bin NO_MODIFY_PATH=1; fi
        if [ "$AGENTS_ASKED" = 0 ] && [ "$NO_AGENTS" = 0 ]; then
            NO_AGENTS=1 NO_AGENTS_WHY="--prefix keeps it in $PREFIX; --agents links it"
        fi
    fi
    PREFIX=${PREFIX:-$HOME/.hicagent} BIN_DIR=${BIN_DIR:-$HOME/.local/bin}
    case $PREFIX in /*) ;; *) PREFIX=$PWD/$PREFIX ;; esac
    case $BIN_DIR in /*) ;; *) BIN_DIR=$PWD/$BIN_DIR ;; esac
    case ":$PATH:" in *":$BIN_DIR:"*) ON_PATH=1 ;; *) ON_PATH=0 ;; esac
    if [ "$UNINSTALL" = 1 ]; then uninstall; return; fi
    check_prefix
    [ "$DRY" = 1 ] || mkdir -p "$PREFIX"
    case $SOURCE in
        /*|http://*|https://*|git@*|ssh://*|git://*) ;;
        *) if [ -d "$SOURCE" ]; then SOURCE=$(cd "$SOURCE" && pwd)
           elif [ -e "$SOURCE" ]; then SOURCE=$(cd "$(dirname "$SOURCE")" && pwd)/$(basename "$SOURCE"); fi ;;
    esac
    WORKDIR=$(mktemp -d "${TMPDIR:-/tmp}/hicagent-install.XXXXXX")
    trap 'rm -rf "$WORKDIR"' EXIT
    local t0=$SECONDS
    [ "$DRY" = 1 ] && say "Dry run: nothing is changed."
    OLD_VERSION=$([ "$DRY" = 1 ] || [ ! -x "$BIN_DIR/hic" ] || installed_version)
    step "System";            check_system
    step "Code";              get_code
    step "Python";            get_python
    step "The hic command";   write_launcher; path_line
    step "Config";            write_config
    step "Container engine";  check_engine
    if [ "$NO_AGENTS" = 0 ]; then step "Coding agents"; hic setup agents || warn "hic setup agents failed (above)"; fi
    step "Doctor";            hic doctor --missing || true
    [ "$DRY" = 1 ] || final_screen
    say "  (took $((SECONDS - t0)) s)"
}

main "$@"
