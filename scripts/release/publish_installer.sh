#!/usr/bin/env bash
# Publish the installer somewhere other than GitHub: a copy of install.sh whose defaults point at that place, and,
# for an http server or a folder without git, a source tarball (the core and its asset set at one commit, eval/ left
# out) with its .sha256, which install.sh checks.
#
#   scripts/release/publish_installer.sh --installer <file> [--tarball <dir> --url <base URL of that dir>]
#                                         [--git <repository> [--assets-git <repository>]] [--ref <ref>]
#                                         [--repo <core repository>] [--images <dir>] [--references <dir>]
#
#   --installer <file>   where the install.sh copy goes (e.g. the web server's root/install.sh)
#   --tarball <dir>      write hic-agent.tar.gz and hic-agent.tar.gz.sha256 there, made from --repo at --ref (the
#                        assets at the submodule commit that ref pins, from --assets-repo or the submodule's URL), and
#                        make the copy install from <--url>/hic-agent.tar.gz
#   --git <repository>   make the copy install from this git repository instead (a path or URL its users can reach),
#                        at --ref; --assets-git: the asset set's repository when the submodule URL does not resolve
#   --ref <ref>          branch, tag or commit (default main)
#   --repo <repository>  the core repository the tarball is made from (default: this checkout)
#   --assets-repo <repo> the asset set's repository for the tarball (default: the submodule's URL as git resolves it)
#   --images, --references   folders written into the config of every install made with this copy
#   --public-check <patterns.tsv>   before the tarball is put in place, scan its core and its asset set with
#                        scripts/release/check.py --public (each as one commit of the public identity) and stop when
#                        it finds anything (Python 3.11+: $PYTHON). Required with --tarball: the tarball goes to a
#                        place anyone can download from
#   --no-public-check    publish a tarball without that scan (say so on purpose, e.g. for a private test server)
#
# The copy differs from install.sh only in its DEFAULT_* lines; the script prints them. Nothing is deleted besides the
# two tarball files it replaces.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
public_check="" no_public_check=0 installer="" tarball="" url="" git_source="" assets_git="" ref=main repo=$here assets_repo="" images="" references=""
while [ $# -gt 0 ]; do
    case $1 in
        --installer) installer=$2; shift ;;
        --tarball) tarball=$2; shift ;;
        --url) url=${2%/}; shift ;;
        --git) git_source=$2; shift ;;
        --assets-git) assets_git=$2; shift ;;
        --ref) ref=$2; shift ;;
        --repo) repo=$2; shift ;;
        --assets-repo) assets_repo=$2; shift ;;
        --images) images=$2; shift ;;
        --references) references=$2; shift ;;
        --public-check) public_check=$2; shift ;;
        --no-public-check) no_public_check=1 ;;
        -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
    esac
    shift
done
[ -n "$installer" ] || { echo "--installer <file> is required" >&2; exit 2; }
[ -n "$tarball" ] && [ -n "$git_source" ] && { echo "give --tarball or --git, not both" >&2; exit 2; }
[ -n "$tarball" ] && [ -z "$url" ] && { echo "--tarball needs --url (where that folder is served)" >&2; exit 2; }
[ -n "$tarball" ] && [ -z "$public_check" ] && [ "$no_public_check" = 0 ] && {
    echo "--tarball needs --public-check <patterns.tsv> (the scan for content that must not be public), or" \
         "--no-public-check to publish without it on purpose" >&2; exit 2; }

source_line=$git_source version_line=$ref
if [ -n "$tarball" ]; then
    work=$(mktemp -d "${TMPDIR:-/tmp}/hicagent-publish.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    commit=$(git -C "$repo" rev-parse --verify "$ref^{commit}")
    assets_commit=$(git -C "$repo" rev-parse "$commit:assets")
    if [ -z "$assets_repo" ]; then
        rel=$(git -C "$repo" config -f <(git -C "$repo" show "$commit:.gitmodules") submodule.assets.url)
        # a relative submodule URL is read against the superproject: a bare repository's folder, else the main
        # checkout's top folder
        if [ "$(git -C "$repo" rev-parse --is-bare-repository)" = true ]; then base=$(git -C "$repo" rev-parse --absolute-git-dir)
        else base=$(cd "$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir)/.." && pwd); fi
        case $rel in ../*|./*) assets_repo=$(cd "$base/$rel" && pwd) ;; *) assets_repo=$rel ;; esac
    fi
    mkdir -p "$work/hic-agent/assets"
    git -C "$repo" archive "$commit" | tar -x -C "$work/hic-agent"
    git -C "$assets_repo" archive "$assets_commit" | tar -x -C "$work/hic-agent/assets"
    rm -rf "$work/hic-agent/eval"
    name="$ref "; case $commit in "$ref"*) name= ;; esac     # a commit given as the ref is named once
    printf 'hic-agent %s(%s), assets %s\n' "$name" "${commit:0:10}" "${assets_commit:0:10}" >"$work/hic-agent/VERSION"
    # receipts the ledger reads where there is no .git (hicrun/provenance.py): without them every export of a
    # tarball install says the code and asset commits are unknown
    echo "$commit" >"$work/hic-agent/COMMIT"
    echo "$assets_commit" >"$work/hic-agent/assets/COMMIT"
    if [ -n "$public_check" ]; then
        # the core with its asset set as a submodule (a git link to a checkout), as check.py reads a release
        d=$work/check
        cp -a "$work/hic-agent" "$d"
        for repo_dir in "$d/assets" "$d"; do
            git -C "$repo_dir" init -q && git -C "$repo_dir" add -A 2>/dev/null
            GIT_AUTHOR_NAME=stream2000 GIT_AUTHOR_EMAIL=39240496+stream2000@users.noreply.github.com \
            GIT_COMMITTER_NAME=stream2000 GIT_COMMITTER_EMAIL=39240496+stream2000@users.noreply.github.com \
                git -C "$repo_dir" commit -q -m "public check of the installer tarball"
        done
        for part in "$d"; do      # check.py scans the pinned assets submodule as part of the core
            echo "public check of the tarball's ${part#$work/}:"
            "${PYTHON:-python3}" "$here/scripts/release/check.py" --repo "$part" --public --patterns "$public_check" \
                || { echo "the tarball fails the public check (${part#$work/}): nothing published" >&2; exit 1; }
        done
    fi
    mkdir -p "$tarball"
    tar -czf "$work/hic-agent.tar.gz" -C "$work" hic-agent
    (cd "$work" && sha256sum hic-agent.tar.gz >hic-agent.tar.gz.sha256)
    mv "$work/hic-agent.tar.gz" "$work/hic-agent.tar.gz.sha256" "$tarball/"
    echo "tarball: $tarball/hic-agent.tar.gz ($(( $(stat -c %s "$tarball/hic-agent.tar.gz") / 1000000 )) MB; $(cat "$work/hic-agent/VERSION"))"
    source_line=$url/hic-agent.tar.gz version_line=""
fi

mkdir -p "$(dirname "$installer")"
sed -e "s|^DEFAULT_SOURCE=\"[^\"]*\"|DEFAULT_SOURCE=\"${source_line:-https://github.com/stream2000/hic-agent.git}\"|" \
    -e "s|^DEFAULT_ASSETS_SOURCE=\"[^\"]*\"|DEFAULT_ASSETS_SOURCE=\"$assets_git\"|" \
    -e "s|^DEFAULT_VERSION=\"[^\"]*\"|DEFAULT_VERSION=\"${version_line:-main}\"|" \
    -e "s|^DEFAULT_IMAGES=\"[^\"]*\"|DEFAULT_IMAGES=\"$images\"|" \
    -e "s|^DEFAULT_REFERENCES=\"[^\"]*\"|DEFAULT_REFERENCES=\"$references\"|" \
    "$here/install.sh" >"$installer.tmp"
chmod +x "$installer.tmp" && mv "$installer.tmp" "$installer"
echo "installer: $installer"
grep '^DEFAULT_' "$installer" | sed 's/^/  /'
