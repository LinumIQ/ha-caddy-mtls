#!/usr/bin/env bash
# ==============================================================================
# Copies the shared files of LinumIQ/ha-shared into this repository.
#
# usage: scripts/sync-shared.sh                    sync from the pinned commit
#        scripts/sync-shared.sh --check            exit 1 if a copy or a pin differs from
#                                                  what the pinned commit gives (CI)
#        scripts/sync-shared.sh --update [<commit>]
#                                                  move the pin (default: the newest
#                                                  commit of main on GitHub), sync
#
# The pin is the commit in shared.lock. Every reference to a workflow of
# another repository in .github/workflows/ must be exactly
#   LinumIQ/ha-shared/.github/workflows/<file>@<the commit in shared.lock>
# --check fails on any other (another commit, a branch, another letter case,
# another owner; comment lines are not read), --update moves every reference
# to LinumIQ/ha-shared in any letter case to the new commit. This reads text,
# so --check also refuses a `uses:` whose value text cannot show plainly: an
# escape (a backslash), an alias, a block scalar, a tag, a value on another
# line, or an escaped key. CI then reads the files as YAML as well
# (ha-shared's scripts/check-workflow-refs.sh, from app-ci.yml).
#
# Without HA_SHARED_DIR the pinned commit is downloaded from GitHub without
# credentials, and only if it is on LinumIQ/ha-shared's main branch (GitHub
# also serves a fork's commits under LinumIQ/ha-shared's URLs): the history of
# main is fetched without trees or file contents and must contain the commit,
# and the downloaded archive (codeload.github.com) must name the commit
# (git get-tar-commit-id). Its scripts/sync.sh then does the copying.
#
# With HA_SHARED_DIR=<checkout> that local checkout of ha-shared is used as it
# is (working tree, uncommitted changes included), and neither check is made:
# that is how a change in ha-shared is developed and tested here before it is
# pushed. --update with HA_SHARED_DIR needs a clean checkout whose HEAD is the
# commit to pin; CI then checks that the commit reached main.
#
# What is copied where, and the GENERATED headers: scripts/sync.sh in
# LinumIQ/ha-shared. Never edit a copy; change ha-shared and sync.
#
# Needs bash, git, curl, gzip, tar. Exit codes: 0 = done / in sync, 1 = copies
# or pins out of date, or the pin is not on main; 2 = usage error, missing
# tool, failed download, refused commit or a placeholder pin.
# ==============================================================================
set -euo pipefail
export LC_ALL=C

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# This product's parameters for ha-shared's scripts/sync.sh. The wrappers of
# the product repositories differ in these four lines only.
APP="caddy-mtls"
PANEL="cert-mgr"
BRAND="caddy-mtls"
DOMAIN="caddy_mtls"

SHARED_REPO="LinumIQ/ha-shared"
SHARED_URL="https://github.com/${SHARED_REPO}"
LOCK="${ROOT}/shared.lock"
PLACEHOLDER="0000000000000000000000000000000000000000"
WORKFLOWS="${ROOT}/.github/workflows"
# A reference to a workflow of another repository: owner/repo/.github/workflows/
# <file>, usually with @<ref>; the folder in any letter case.
REF_RE='[^/[:space:]"'"'"'#]+/[^/[:space:]"'"'"'#]+/\.[Gg][Ii][Tt][Hh][Uu][Bb]/[Ww][Oo][Rr][Kk][Ff][Ll][Oo][Ww][Ss]/[^[:space:]"'"'"'#]+'

die() { printf '%s\n' "$*" >&2; exit 2; }
usage() { printf 'usage: %s [--check | --update [<commit>]]\n' "${0##*/}" >&2; exit 2; }
# git with no credential helper and no prompt: GitHub is read anonymously.
git_public() {
    GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c credential.https://github.com.helper= "$@"
}

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

# The pinned commit: the first line of shared.lock that is not a comment.
pinned() {
    local sha
    [[ -f "${LOCK}" ]] || die "missing ${LOCK}"
    sha="$(grep -v -e '^[[:space:]]*#' -e '^[[:space:]]*$' "${LOCK}" | head -n 1 | tr -d '[:space:]')"
    [[ "${sha}" =~ ^[0-9a-f]{40}$ ]] || die "shared.lock holds no commit (40 hex digits): '${sha}'"
    printf '%s\n' "${sha}"
}

not_pinned_yet() {
    die "shared.lock holds the placeholder commit: ${SHARED_REPO} is not pinned yet.
Pin it once it is on GitHub: scripts/sync-shared.sh --update
(or work against a local checkout: HA_SHARED_DIR=../ha-shared scripts/sync-shared.sh)"
}

# main_history: the commits of ha-shared's main (no trees, no file contents)
# in ${TMP_DIR}/main.git; prints the newest commit of main.
main_history() {
    command -v git >/dev/null || die "git is needed to read the history of ${SHARED_REPO}"
    git_public clone --quiet --bare --filter=tree:0 --single-branch --branch main --no-tags \
        "${SHARED_URL}" "${TMP_DIR}/main.git" 2>"${TMP_DIR}/clone.log" \
        || die "could not read the history of ${SHARED_REPO}'s main: $(cat "${TMP_DIR}/clone.log")"
    git -C "${TMP_DIR}/main.git" rev-parse --verify --quiet refs/heads/main \
        || die "${SHARED_REPO} has no main branch"
}

# on_main <commit>: the commit is in the history fetched by main_history (no
# lazy fetch of a missing commit: a commit that is not there is not on main).
on_main() {
    GIT_NO_LAZY_FETCH=1 git -C "${TMP_DIR}/main.git" merge-base --is-ancestor "$1" refs/heads/main 2>/dev/null
}

# fetch <commit>: sets SRC to a directory with ha-shared at that commit (or to
# HA_SHARED_DIR). The archive must name the commit it was asked for.
SRC=""
fetch() {
    local sha="$1" id
    if [[ -n "${HA_SHARED_DIR:-}" ]]; then
        [[ -f "${HA_SHARED_DIR}/scripts/sync.sh" ]] || die "HA_SHARED_DIR=${HA_SHARED_DIR} is no ha-shared checkout"
        SRC="$(cd "${HA_SHARED_DIR}" && pwd)"
        return
    fi
    local tool
    for tool in curl gzip tar git; do
        command -v "${tool}" >/dev/null || die "${tool} is needed to download ${SHARED_REPO}"
    done
    curl -fsSL --proto '=https' --tlsv1.2 --retry 3 -o "${TMP_DIR}/ha-shared.tar.gz" \
        "https://codeload.github.com/${SHARED_REPO}/tar.gz/${sha}" \
        || die "could not download ${SHARED_REPO} at ${sha}"
    gzip -dc "${TMP_DIR}/ha-shared.tar.gz" >"${TMP_DIR}/ha-shared.tar" \
        || die "the download of ${SHARED_REPO} at ${sha} is no gzip archive"
    id="$(git get-tar-commit-id <"${TMP_DIR}/ha-shared.tar")" || id=""
    [[ "${id}" == "${sha}" ]] || die "the archive downloaded for ${sha} is of commit '${id:-(none)}': refused"
    mkdir "${TMP_DIR}/ha-shared"
    tar -x -f "${TMP_DIR}/ha-shared.tar" -C "${TMP_DIR}/ha-shared" --strip-components=1 \
        || die "could not unpack ${SHARED_REPO} at ${sha}"
    [[ -f "${TMP_DIR}/ha-shared/scripts/sync.sh" ]] || die "${SHARED_REPO} at ${sha} has no scripts/sync.sh"
    SRC="${TMP_DIR}/ha-shared"
}

# Tell the developer that a run compared with a local checkout.
describe_local() {
    local sha="$1" head dirty=""
    [[ -n "${HA_SHARED_DIR:-}" ]] || return 0
    if head="$(git -C "${HA_SHARED_DIR}" rev-parse HEAD 2>/dev/null)"; then
        [[ -z "$(git -C "${HA_SHARED_DIR}" status --porcelain 2>/dev/null)" ]] || dirty=", with uncommitted changes"
        head="HEAD ${head:0:12}${dirty}"
    else
        head="not a git checkout"
    fi
    printf 'Note: comparing with the local checkout HA_SHARED_DIR=%s (%s), not with the pinned %s;\n' \
        "${HA_SHARED_DIR}" "${head}" "${sha:0:12}" >&2
    printf '      whether the pin is on %s main is not checked.\n' "${SHARED_REPO}'s" >&2
}

# run_sync [--check]: ha-shared's scripts/sync.sh from SRC with this product's parameters.
run_sync() {
    bash "${SRC}/scripts/sync.sh" --target "${ROOT}" --app "${APP}" --panel "${PANEL}" \
        --brand "${BRAND}" --domain "${DOMAIN}" "$@"
}

# workflow_refs: "<file>:<line>: <reference>" for every reference to a workflow
# of another repository in .github/workflows/*.y(a)ml (comment lines skipped).
workflow_refs() {
    local file n line rest
    for file in "${WORKFLOWS}"/*.yml "${WORKFLOWS}"/*.yaml; do
        [[ -f "${file}" ]] || continue
        n=0
        while IFS= read -r line || [[ -n "${line}" ]]; do
            n=$((n + 1))
            [[ ! "${line}" =~ ^[[:space:]]*# ]] || continue
            rest="${line}"
            while [[ "${rest}" =~ ${REF_RE} ]]; do
                printf '%s:%d: %s\n' "${file#"${ROOT}/"}" "${n}" "${BASH_REMATCH[0]}"
                rest="${rest#*"${BASH_REMATCH[0]}"}"
            done
        done <"${file}"
    done
}

# unreadable_uses: "<file>:<line>: (<reason>) <line>" for every line with a
# `uses` key whose value the text scan above cannot judge: YAML could turn it
# into a reference that the text does not show.
USES_KEY_RE='(^|[[:space:]{,])["'"'"']?uses["'"'"']?[[:space:]]*:([[:space:]]+(.*))?$'
ESCAPED_KEY_RE='^[[:space:]]*(-[[:space:]]+)?"[^"]*\\[^"]*"[[:space:]]*:'
unreadable_uses() {
    local file n line value reason
    for file in "${WORKFLOWS}"/*.yml "${WORKFLOWS}"/*.yaml; do
        [[ -f "${file}" ]] || continue
        n=0
        while IFS= read -r line || [[ -n "${line}" ]]; do
            n=$((n + 1))
            [[ ! "${line}" =~ ^[[:space:]]*# ]] || continue
            reason=""
            if [[ "${line}" =~ ${ESCAPED_KEY_RE} ]]; then
                reason="an escaped key"
            elif [[ "${line}" =~ ${USES_KEY_RE} ]]; then
                value="${BASH_REMATCH[3]}"
                [[ ! "${value}" =~ ^\&[^[:space:]]*[[:space:]]* ]] || value="${value#"${BASH_REMATCH[0]}"}"
                case "${value}" in
                    *\\*) reason="an escape" ;;
                    "" | "#"*) reason="the value is not on this line" ;;
                    "*"*) reason="an alias" ;;
                    ">"* | "|"*) reason="a block scalar" ;;
                    "!"*) reason="a tag" ;;
                esac
            fi
            [[ -z "${reason}" ]] || printf '%s:%d: (%s) %s\n' "${file#"${ROOT}/"}" "${n}" "${reason}" "${line#"${line%%[![:space:]]*}"}"
        done <"${file}"
    done
}

# check_pins <commit>: every reference is LinumIQ/ha-shared/.github/workflows/<file>@<commit>,
# written plainly on its `uses:` line.
check_pins() {
    local sha="$1" ref bad=0
    while IFS= read -r ref; do
        printf 'workflow reference cannot be checked as text: %s\n' "${ref}"
        bad=1
    done < <(unreadable_uses)
    while IFS= read -r ref; do
        [[ ! "${ref##*: }" =~ ^${SHARED_REPO}/\.github/workflows/[A-Za-z0-9._-]+@${sha}$ ]] || continue
        printf 'workflow reference is not %s/.github/workflows/<file>@%s (shared.lock): %s\n' \
            "${SHARED_REPO}" "${sha:0:12}" "${ref}"
        bad=1
    done < <(workflow_refs)
    if (( bad )); then
        printf 'Write every reference plainly on its uses: line; move the references to %s with:\n' \
            "${SHARED_REPO}" >&2
        printf 'scripts/sync-shared.sh --update %s (a workflow of any other repository is not allowed)\n' "${sha}" >&2
        return 1
    fi
}

# write_pin <commit>: shared.lock, and every reference to LinumIQ/ha-shared
# (any letter case, any ref) in .github/workflows/*.y(a)ml. Plain bash, no
# sed -i (BSD and GNU sed differ); the files keep their mode.
write_pin() {
    local sha="$1" file line rest out ref owner repo name
    {
        printf '# Pinned commit of https://github.com/%s. Moved only by\n' "${SHARED_REPO}"
        printf '# scripts/sync-shared.sh --update, which also moves the %s\n' "${SHARED_REPO}"
        printf '# `uses:` lines in .github/workflows/ to the same commit.\n'
        printf '%s\n' "${sha}"
    } >"${LOCK}"
    for file in "${WORKFLOWS}"/*.yml "${WORKFLOWS}"/*.yaml; do
        [[ -f "${file}" ]] || continue
        while IFS= read -r line || [[ -n "${line}" ]]; do
            out="" rest="${line}"
            if [[ ! "${line}" =~ ^[[:space:]]*# ]]; then
                while [[ "${rest}" =~ ${REF_RE} ]]; do
                    ref="${BASH_REMATCH[0]}"
                    out+="${rest%%"${ref}"*}"
                    rest="${rest#*"${ref}"}"
                    owner="${ref%%/*}" repo="${ref#*/}" repo="${repo%%/*}"
                    name="${ref#*/*/*/*/}" name="${name%%@*}"
                    if [[ "${owner,,}/${repo,,}" == "${SHARED_REPO,,}" ]]; then
                        ref="${SHARED_REPO}/.github/workflows/${name}@${sha}"
                    fi
                    out+="${ref}"
                done
            fi
            printf '%s\n' "${out}${rest}"
        done <"${file}" >"${TMP_DIR}/workflow"
        cat "${TMP_DIR}/workflow" >"${file}"
    done
}

update() {
    local sha="${1:-}" head
    if [[ -n "${HA_SHARED_DIR:-}" ]]; then
        head="$(git -C "${HA_SHARED_DIR}" rev-parse HEAD 2>/dev/null)" || die "HA_SHARED_DIR=${HA_SHARED_DIR} is not a git checkout"
        [[ -z "$(git -C "${HA_SHARED_DIR}" status --porcelain)" ]] || die "HA_SHARED_DIR=${HA_SHARED_DIR} has uncommitted changes: commit them first"
        [[ -n "${sha}" ]] || sha="${head}"
        [[ "${sha}" == "${head}" ]] || die "HA_SHARED_DIR=${HA_SHARED_DIR} is at ${head}, not at ${sha}"
        printf 'Note: pinning the local checkout HA_SHARED_DIR=%s at %s; whether the commit is on %s main\n' \
            "${HA_SHARED_DIR}" "${sha:0:12}" "${SHARED_REPO}'s" >&2
        printf '      is not checked here (CI checks it: push it first).\n' >&2
    else
        [[ -z "${sha}" || "${sha}" =~ ^[0-9a-f]{40}$ ]] || die "not a full commit id (40 hex digits): '${sha}'"
        head="$(main_history)"
        [[ -n "${sha}" ]] || sha="${head}"
        on_main "${sha}" || die "refused: ${sha} is not on ${SHARED_REPO}'s main (a fork's commit, or not pushed)"
    fi
    [[ "${sha}" =~ ^[0-9a-f]{40}$ ]] || die "not a full commit id (40 hex digits): '${sha}'"
    fetch "${sha}"
    run_sync
    write_pin "${sha}"
    printf 'Pinned %s at %s (shared.lock and .github/workflows).\n' "${SHARED_REPO}" "${sha}"
    check_pins "${sha}"
}

# pin_on_main <commit>: without HA_SHARED_DIR, exit 1 unless the pinned commit
# is on ha-shared's main (exit 2 for the placeholder).
pin_on_main() {
    local sha="$1"
    [[ -z "${HA_SHARED_DIR:-}" ]] || return 0
    [[ "${sha}" != "${PLACEHOLDER}" ]] || not_pinned_yet
    main_history >/dev/null
    on_main "${sha}" && return 0
    printf 'shared.lock pins %s, which is not on %s main (a fork'"'"'s commit, or not pushed):\n' \
        "${sha}" "${SHARED_REPO}'s" >&2
    printf 'pin a commit of main with scripts/sync-shared.sh --update [<commit>].\n' >&2
    exit 1
}

case "${1:-}" in
    "")
        [[ $# -eq 0 ]] || usage
        sha="$(pinned)"
        describe_local "${sha}"
        pin_on_main "${sha}"
        fetch "${sha}"
        run_sync
        ;;
    --check)
        [[ $# -eq 1 ]] || usage
        sha="$(pinned)"
        describe_local "${sha}"
        pin_on_main "${sha}"
        fetch "${sha}"
        status=0
        run_sync --check || status=$?
        check_pins "${sha}" || status=$(( status > 1 ? status : 1 ))
        exit "${status}"
        ;;
    --update)
        [[ $# -le 2 ]] || usage
        update "${2:-}"
        ;;
    *) usage ;;
esac
