#!/bin/sh
# Sourced by the hook entrypoints. Functions only, shell builtins only.
# marc_find_python sets marc_python to the first acceptable python3 on PATH and
# returns nonzero when there is none. Refused: empty and relative entries, the
# Windows Store shortcut (judged by its directory, before any file test), and the checkout
# of the current and of the project directory, which is everything in the
# outermost directory at or above them that holds .git. Without .git, only those
# start directories themselves are refused, not what is below them. A directory
# equal to or above HOME is never a checkout root, so a repository at or above
# HOME is not treated as a checkout, even when HOME is inside it.
# A python3 file that is a link is judged by its own location (#611), except after
# a shortcut, or a python3 in an empty or relative entry, was passed over: there
# it is refused, because its target is unknown.
# Every variable is prefixed marc_fp_ so that callers keep their own.

marc_fp_is_alias() {
    # App Execution Aliases are under AppData/Local/Microsoft/WindowsApps.
    # Installed Store packages can have an actual interpreter in Program Files/WindowsApps.
    case $1 in
        *[\\/][Mm][Ii][Cc][Rr][Oo][Ss][Oo][Ff][Tt][\\/][Ww][Ii][Nn][Dd][Oo][Ww][Ss][Aa][Pp][Pp][Ss][\\/]*) return 0 ;;
    esac
    return 1
}

# marc_fp_out: $1, with a Windows drive or UNC path rewritten to forward slashes.
marc_fp_slashes() {
    marc_fp_out=$1
    case $marc_fp_out in
        [A-Za-z]:[\\/]* | \\\\*)
            while :; do
                case $marc_fp_out in
                    *\\*) marc_fp_out=${marc_fp_out%%\\*}/${marc_fp_out#*\\} ;;
                    *) break ;;
                esac
            done ;;
    esac
}

# marc_fp_out: parent of $1. Fails at a root (/, //, C:, C:/), so walks end.
marc_fp_parent() {
    marc_fp_out=$1
    while :; do
        case $marc_fp_out in
            ?*/) marc_fp_out=${marc_fp_out%/} ;;
            *) break ;;
        esac
    done
    case $marc_fp_out in
        / | [A-Za-z]:) return 1 ;;
        */*) ;;
        *) return 1 ;;
    esac
    marc_fp_out=${marc_fp_out%/*}
    case $marc_fp_out in
        '') marc_fp_out=/ ;;
        [A-Za-z]:) marc_fp_out=$marc_fp_out/ ;;
    esac
}

# marc_fp_out: physical form of directory $1. cd -P, because a logical cd drops
# link/.. as text while the system follows the link. The trailing x keeps a directory
# name that ends in a newline intact.
marc_fp_physical() {
    case $1 in
        /* | [A-Za-z]:[\\/]*) marc_fp_out=$1 ;;
        *) marc_fp_out=./$1 ;;
    esac
    marc_fp_out=$(CDPATH='' cd -P -- "$marc_fp_out" 2>/dev/null && pwd -P && printf x) || return 1
    marc_fp_out=${marc_fp_out%x}
    marc_fp_out=${marc_fp_out%?}
}

marc_fp_same() {
    # shellcheck disable=SC3013 # -ef: probed by marc_find_python before use.
    [ "$1" = "$2" ] || [ "$1" -ef "$2" ]
}

# Is directory $2 equal to $1 or to one of the ancestors of $1?
marc_fp_within() {
    [ -n "$1" ] || return 1
    marc_fp_w=$1
    while :; do
        marc_fp_same "$marc_fp_w" "$2" && return 0
        marc_fp_parent "$marc_fp_w" || return 1
        marc_fp_w=$marc_fp_out
    done
}

# Is $1 a bare //server? For some servers Git Bash reports every //server/name as
# existing, so its /.git means nothing. A //dir that is only another spelling of /dir is not one.
marc_fp_bare_server() {
    case $1 in
        //*) marc_fp_b=${1#//} ;;
        *) return 1 ;;
    esac
    while :; do
        case $marc_fp_b in
            */) marc_fp_b=${marc_fp_b%/} ;;
            *) break ;;
        esac
    done
    case $marc_fp_b in
        '' | */*) return 1 ;;
    esac
    # shellcheck disable=SC3013
    ! [ "$1" -ef "/$marc_fp_b" ]
}

# marc_fp_top: outermost ancestor of $1 holding .git, ignoring /, a bare //server
# and any directory equal to or above HOME. Empty when there is none.
marc_fp_checkout() {
    marc_fp_top=
    marc_fp_c=$1
    while :; do
        if { [ -e "${marc_fp_c%/}/.git" ] || [ -L "${marc_fp_c%/}/.git" ]; } &&
            ! marc_fp_same "$marc_fp_c" / &&
            ! marc_fp_bare_server "$marc_fp_c" &&
            ! marc_fp_within "$marc_fp_home" "$marc_fp_c" &&
            ! marc_fp_within "$marc_fp_homep" "$marc_fp_c"; then
            marc_fp_top=$marc_fp_c
        fi
        marc_fp_parent "$marc_fp_c" || break
        marc_fp_c=$marc_fp_out
    done
}

# Is the candidate (marc_fp_lex, marc_fp_phys) outside the checkout of $1?
marc_fp_outside_checkout() {
    marc_fp_checkout "$1"
    [ -n "$marc_fp_top" ] || return 0
    ! marc_fp_within "$marc_fp_lex" "$marc_fp_top" &&
        ! marc_fp_within "$marc_fp_phys" "$marc_fp_top"
}

# Is the candidate acceptable for start directory $1? The directory itself is
# compared only with the candidate's own directory: in / or HOME, everything
# else below it stays usable.
marc_fp_outside() {
    marc_fp_slashes "$1"
    marc_fp_start=$marc_fp_out
    marc_fp_same "$marc_fp_lex" "$marc_fp_start" && return 1
    marc_fp_same "$marc_fp_phys" "$marc_fp_start" && return 1
    marc_fp_outside_checkout "$marc_fp_start" || return 1
    marc_fp_physical "$marc_fp_start" || return 0
    marc_fp_outside_checkout "$marc_fp_out"
}

# shellcheck disable=SC2034 # marc_python is the result, read by the caller.
marc_find_python() {
    marc_python=
    # Without a working -ef the checkout cannot be recognised: accept nothing.
    # shellcheck disable=SC3013
    [ / -ef / ] 2>/dev/null || return 1
    marc_fp_passed=
    marc_fp_rest=${PATH:-}:
    while [ -n "$marc_fp_rest" ]; do
        marc_fp_lex=${marc_fp_rest%%:*}
        marc_fp_rest=${marc_fp_rest#*:}
        case $marc_fp_lex in
            /*) ;;
            *)
                marc_fp_file=${marc_fp_lex:-.}/python3
                if [ -f "$marc_fp_file" ] && [ -x "$marc_fp_file" ]; then marc_fp_passed=1; fi
                continue ;;
        esac
        marc_fp_file=${marc_fp_lex%/}/python3
        if marc_fp_is_alias "$marc_fp_file"; then
            if [ -e "$marc_fp_file" ] || [ -L "$marc_fp_file" ]; then marc_fp_passed=1; fi
            continue
        fi
        if [ ! -f "$marc_fp_file" ] || [ ! -x "$marc_fp_file" ]; then continue; fi
        marc_fp_physical "$marc_fp_lex" || continue
        marc_fp_phys=$marc_fp_out
        if marc_fp_is_alias "${marc_fp_phys%/}/python3"; then
            marc_fp_passed=1
            continue
        fi
        if [ -n "$marc_fp_passed" ] && [ -L "$marc_fp_file" ]; then continue; fi

        marc_fp_home=
        marc_fp_homep=
        case ${HOME:-} in
            /* | [A-Za-z]:[\\/]*)
                marc_fp_slashes "$HOME"
                marc_fp_home=$marc_fp_out
                marc_fp_physical "$marc_fp_home" && marc_fp_homep=$marc_fp_out ;;
        esac
        marc_fp_cwd=
        marc_fp_physical . && marc_fp_cwd=$marc_fp_out

        if [ -n "${PWD:-}" ]; then
            marc_fp_outside "$PWD" || continue
        fi
        # The project variable of each harness; unset ones leave only the cwd.
        for marc_fp_s in "$marc_fp_cwd" "${CLAUDE_PROJECT_DIR:-}" "${CODEX_PROJECT_DIR:-}" \
            "${COPILOT_PROJECT_DIR:-}" "${AGY_PROJECT_DIR:-}"; do
            if [ -z "$marc_fp_s" ] || [ "$marc_fp_s" = "${PWD:-}" ]; then continue; fi
            marc_fp_outside "$marc_fp_s" || continue 2
        done
        marc_python=$marc_fp_file
        return 0
    done
    return 1
}
