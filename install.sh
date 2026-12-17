#!/usr/bin/env bash
# DJyx installer for Arch Linux: install, update, repair and uninstall.
# Everything lives inside main() so that an update can safely replace this file while it runs.
set -Eeuo pipefail

REPO=${DJYX_REPO:-https://github.com/darioarto/DJyx.git}
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
CONFIG=${XDG_CONFIG_HOME:-$HOME/.config}/djyx
BIN=$HOME/.local/bin/djyx
DEFAULT_DIR=$DATA/djyx-app
PACKAGES=(base-devel git pipewire pipewire-pulse wireplumber pyside6 qt6-svg python-numpy playerctl)
PY=/usr/bin/python
DIR="" YES=0 PORTABLE="" ACTION=""

if [[ -t 1 && -z ${NO_COLOR:-} ]]; then
    O=$'\e[38;5;208m' G=$'\e[32m' R=$'\e[31m' Y=$'\e[33m' D=$'\e[2m' B=$'\e[1m' N=$'\e[0m'
else
    O="" G="" R="" Y="" D="" B="" N=""
fi

say() { printf '%s\n' "$*"; }
step() { printf '\n%s==>%s %s%s%s\n' "$O" "$N" "$B" "$*" "$N"; }
ok() { printf '  %sok%s    %s\n' "$G" "$N" "$*"; }
warn() { printf '  %snote%s  %s\n' "$Y" "$N" "$*"; }
bad() { printf '  %sfail%s  %s\n' "$R" "$N" "$*"; }
die() { printf '%serror:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }

usage() {
    cat <<EOF
DJyx installer

  ./install.sh [action] [options]

Actions (a menu opens when none is given)
  install      install packages, build DJyx and add it to the menu
  update       download the latest version and rebuild
  repair       find problems and choose what to fix
  check        only look for problems, change nothing
  uninstall    remove DJyx

Options
  --dir PATH   where DJyx lives (default: this clone, or $DEFAULT_DIR)
  --portable   build for any 64-bit PC from about 2009 on, for example for a USB drive
  --native     build for this processor only (default)
  -y, --yes    accept the default choices without asking
  -h, --help   show this help
EOF
}

interactive() { [[ $YES -eq 0 && -t 0 && -t 1 ]]; }

confirm() {
    interactive || return "$((1 - YES))"
    local a
    read -rp "  $1 [y/N] " a
    [[ $a == [yY]* ]]
}

# Reads one key into KEY: up, down, space, enter, quit or the character itself.
read_key() {
    local rest=""
    IFS= read -rsn1 KEY || { KEY=quit; return; }
    case $KEY in
        $'\e')
            IFS= read -rsn2 -t 0.05 rest || true
            case $rest in "[A" | OA) KEY=up ;; "[B" | OB) KEY=down ;; "") KEY=quit ;; *) KEY="" ;; esac ;;
        "") KEY=enter ;;
        " ") KEY=space ;;
        k) KEY=up ;;
        j) KEY=down ;;
        q) KEY=quit ;;
    esac
}

# menu TITLE single|multi: shows LABELS. "multi" toggles ON, "single" leaves the choice in CHOICE.
menu() {
    local title=$1 mode=$2 at=0 i mark n=${#LABELS[@]}
    say
    say "${B}$title${N}"
    if [[ $mode == multi ]]; then say "${D}up/down move · space toggles · a all · enter continues · q quits${N}"
    else say "${D}up/down move · enter chooses · q quits${N}"; fi
    printf '\e[?25l'
    while :; do
        for ((i = 0; i < n; i++)); do
            mark=""
            [[ $mode == multi ]] && { [[ ${ON[i]} -eq 1 ]] && mark="${O}[x]${N} " || mark="[ ] "; }
            if ((i == at)); then printf '\r\e[K %s>%s %s%s%s%s\n' "$O" "$N" "$mark" "$B" "${LABELS[i]}" "$N"
            else printf '\r\e[K   %s%s\n' "$mark" "${LABELS[i]}"; fi
        done
        read_key
        case $KEY in
            up) at=$(((at + n - 1) % n)) ;;
            down) at=$(((at + 1) % n)) ;;
            space) if [[ $mode == multi ]]; then ON[at]=$((1 - ON[at])); fi ;;
            a) if [[ $mode == multi ]]; then for ((i = 0; i < n; i++)); do ON[i]=1; done; fi ;;
            enter) break ;;
            quit) printf '\e[?25h'; say; say "Nothing changed."; exit 0 ;;
        esac
        printf '\e[%dA' "$n"
    done
    printf '\e[?25h'
    CHOICE=$at
}

# Runs a command quietly and shows its output only if it fails.
quiet() {
    local what=$1 log
    shift
    log=$(mktemp)
    if "$@" >"$log" 2>&1; then ok "$what"; rm -f "$log"
    else bad "$what"; tail -n 25 "$log" | sed 's/^/        /'; rm -f "$log"; return 1; fi
}

is_djyx() { [[ -f $1/engine/params.hpp && -f $1/djyx/__main__.py ]]; }

has_spotify() {
    command -v spotify-launcher spotify >/dev/null 2>&1 ||
        { command -v flatpak >/dev/null && flatpak info com.spotify.Client >/dev/null 2>&1; }
}

running() { pgrep -u "$UID" -f 'python[0-9.]* -m djyx' >/dev/null; }

# Packages

missing_packages() { pacman -T "${PACKAGES[@]}" || true; }

install_packages() {
    local want flags=(--needed)
    mapfile -t want < <(missing_packages)
    want+=("$@")
    if [[ ${#want[@]} -eq 0 ]]; then ok "every package is already installed"; return; fi
    [[ $YES -eq 1 ]] && flags+=(--noconfirm)
    say "  packages: ${want[*]}"
    sudo pacman -S "${flags[@]}" "${want[@]}" ||
        die "pacman could not install the packages. If it says 404 or 'target not found', run 'sudo pacman -Syu' and try again."
}

# Program

fetch() {
    if is_djyx "$DIR"; then ok "using $DIR"; return; fi
    if [[ -e $DIR && -n $(ls -A "$DIR" 2>/dev/null) ]]; then die "$DIR exists and is not DJyx. Choose another folder with --dir."; fi
    mkdir -p "$(dirname "$DIR")"
    quiet "downloaded to $DIR" git clone --depth 1 "$REPO" "$DIR" || die "the download failed"
}

# config.mk keeps the choice, so later builds use it too.
set_build() {
    case $PORTABLE in
        1)
            [[ $(uname -m) == x86_64 ]] || die "the portable build needs a 64-bit Intel or AMD processor"
            echo 'CXXFLAGS ?= -O3 -march=x86-64-v2' >"$DIR/config.mk" ;;
        0) rm -f "$DIR/config.mk" ;;
    esac
}

build() {
    local kind=native
    rm -rf "$DIR/build"
    [[ -f $DIR/config.mk ]] && kind=portable
    quiet "engine built ($kind)" make -C "$DIR" || return 1
    quiet "engine and interface load" engine_loads
}

engine_loads() {
    (cd "$DIR" && QT_QPA_PLATFORM=offscreen "$PY" -c 'import djyx.window; from djyx.core import Engine; Engine().close()')
}

add_launcher() { quiet "menu entry and icon" make -C "$DIR" install; }

add_command() {
    mkdir -p "$(dirname "$BIN")"
    printf '#!/bin/sh\n# Created by the DJyx installer\nexec env PYTHONPATH=%q %s -m djyx "$@"\n' "$DIR" "$PY" >"$BIN"
    chmod 755 "$BIN"
    ok "command: djyx"
    [[ :$PATH: == *":$(dirname "$BIN"):"* ]] || warn "$(dirname "$BIN") is not in your PATH; add it to use the command"
}

# Checks. Each one prints a short problem and returns 1, or returns 0.

check_packages() {
    local m
    m=$(missing_packages | tr '\n' ' ')
    [[ -z $m ]] || { echo "missing: $m"; return 1; }
}

check_files() {
    is_djyx "$DIR" || { echo "DJyx is not in $DIR"; return 1; }
    [[ -d $DIR/.git ]] || return 0
    local gone
    gone=$(git -C "$DIR" ls-files --deleted | wc -l)
    ((gone == 0)) || { echo "missing files: $gone"; return 1; }
}

check_engine() {
    [[ -f $DIR/build/libdjyx.so ]] || { echo "not built"; return 1; }
    make -q -C "$DIR" >/dev/null 2>&1 || { echo "older than the source code"; return 1; }
    engine_loads >/dev/null 2>&1 || { echo "does not load; it may have been built on another processor"; return 1; }
}

check_launcher() {
    local f=$DATA/applications/djyx.desktop
    [[ -f $f ]] || { echo "no menu entry"; return 1; }
    grep -qxF "Path=$DIR" "$f" || { echo "the menu entry points to another folder"; return 1; }
    [[ -f $DATA/icons/hicolor/scalable/apps/djyx.svg ]] || { echo "the icon is missing"; return 1; }
}

check_command() {
    [[ -f $BIN ]] || return 0 # optional
    grep -qF "PYTHONPATH=$(printf %q "$DIR") " "$BIN" || { echo "the djyx command points to another folder"; return 1; }
}

check_audio() {
    local s off=()
    for s in pipewire.socket pipewire-pulse.socket wireplumber.service; do
        systemctl --user is-active --quiet "$s" || off+=("${s%.*}")
    done
    ((${#off[@]} == 0)) || { echo "not running: ${off[*]}"; return 1; }
}

# Lists Spotify streams still pinned to the DJyx output although DJyx is closed.
pinned_streams() {
    pw-dump 2>/dev/null | "$PY" -c '
import json, sys
d = json.load(sys.stdin)
props = {o["id"]: (o.get("info") or {}).get("props") or {} for o in d if o["type"].endswith(":Node")}
for o in d:
    for m in o.get("metadata") or []:
        p = props.get(m.get("subject"), {})
        name = "{} {}".format(p.get("node.name", ""), p.get("application.name", "")).lower()
        if m.get("key") == "target.object" and "spotify" in name:
            print(m["subject"])' 2>/dev/null || true
}

check_route() {
    running && return 0
    [[ -z $(pinned_streams) ]] || { echo "Spotify is still pointing at DJyx, which is closed"; return 1; }
}

broken_settings() {
    local f
    for f in "$CONFIG"/*.json "$CONFIG"/banks/*.json; do
        [[ -f $f ]] || continue
        "$PY" -c 'import json, sys; assert isinstance(json.load(open(sys.argv[1])), dict)' "$f" 2>/dev/null || echo "$f"
    done
}

check_settings() {
    local n
    n=$(broken_settings | wc -l)
    ((n == 0)) || { echo "damaged files: $n"; return 1; }
}

# Fixes

fix_packages() { install_packages; }

fix_files() {
    is_djyx "$DIR" || { fetch; return; }
    # Only brings back deleted files: your own edits stay as they are.
    git -C "$DIR" ls-files --deleted -z | git -C "$DIR" checkout-index -z --stdin
    ok "files restored"
}

fix_engine() { build; }
fix_launcher() { add_launcher; }
fix_command() { add_command; }

fix_audio() {
    quiet "audio services enabled" systemctl --user enable pipewire.socket pipewire-pulse.socket wireplumber.service
    quiet "audio services restarted" systemctl --user restart pipewire.service pipewire-pulse.service wireplumber.service
}

fix_route() {
    local id
    for id in $(pinned_streams); do pw-metadata -d "$id" target.object >/dev/null; done
    ok "Spotify released"
}

fix_settings() {
    local f
    while IFS= read -r f; do
        mv -- "$f" "$f.broken-$(date +%Y%m%d-%H%M%S)"
        ok "set aside: ${f##*/}"
    done < <(broken_settings)
}

ITEMS=(packages files engine launcher command audio route settings)
declare -A NAME=(
    [packages]="System packages" [files]="Program files" [engine]="Audio engine" [launcher]="Menu entry and icon"
    [command]="Terminal command" [audio]="PipeWire services" [route]="Spotify connection" [settings]="Settings files"
)

diagnose() {
    local i why
    ON=() LABELS=() PROBLEMS=0
    step "Checking $DIR"
    for i in "${ITEMS[@]}"; do
        if why=$("check_$i"); then
            ok "${NAME[$i]}"; ON+=(0); LABELS+=("${NAME[$i]}")
        else
            bad "${NAME[$i]}: $why"; ON+=(1); LABELS+=("${NAME[$i]} ${D}— $why${N}")
            PROBLEMS=$((PROBLEMS + 1))
        fi
    done
}

# Actions

do_install() {
    local launcher=1 command=1 spotify=0 upgrade=0 tests=0 extra=()
    has_spotify || spotify=1
    LABELS=("Application menu entry and icon" "Terminal command: djyx" "Spotify, from the official repositories"
        "Portable build: works on other PCs, for example from a USB drive" "Upgrade the whole system first (pacman -Syu)"
        "Run the self-tests at the end")
    ON=(1 1 "$spotify" "$([[ $PORTABLE == 1 || (-z $PORTABLE && -f $DIR/config.mk) ]] && echo 1 || echo 0)" 0 0)
    if interactive; then
        say "  folder: $DIR"
        menu "What should be installed?" multi
    fi
    launcher=${ON[0]} command=${ON[1]} spotify=${ON[2]} PORTABLE=${ON[3]} upgrade=${ON[4]} tests=${ON[5]}

    step "Packages"
    if [[ $upgrade -eq 1 ]]; then
        if [[ $YES -eq 1 ]]; then sudo pacman -Syu --noconfirm; else sudo pacman -Syu; fi
    fi
    if [[ $spotify -eq 1 ]] && ! has_spotify; then extra+=(spotify-launcher); fi
    if pacman -Qq pulseaudio >/dev/null 2>&1; then
        warn "PulseAudio is installed. DJyx needs pipewire-pulse, so pacman will offer to replace it."
    fi
    install_packages "${extra[@]}"

    step "DJyx"
    fetch
    set_build
    build || die "the build failed"
    [[ $launcher -eq 1 ]] && add_launcher
    [[ $command -eq 1 ]] && add_command
    if [[ $tests -eq 1 ]]; then quiet "self-tests passed" make -C "$DIR" test || warn "DJyx is installed, but a self-test failed"; fi

    step "Audio"
    local why
    if why=$(check_audio); then ok "PipeWire is running"
    else warn "$why. Log out and back in, or run: ./install.sh repair"; fi
    finish
}

finish() {
    say
    say "${O}DJyx is ready.${N} Open it from the application menu$([[ -f $BIN ]] && echo ' or run: djyx')"
}

do_update() {
    is_djyx "$DIR" || die "DJyx is not in $DIR. Install it first."
    [[ -d $DIR/.git ]] || die "$DIR is not a git clone, so it cannot be updated"
    step "Update"
    if [[ -n $(git -C "$DIR" status --porcelain --untracked-files=no) ]]; then
        die "there are local changes in $DIR. Commit or discard them first."
    fi
    local before after
    before=$(git -C "$DIR" rev-parse --short HEAD)
    git -C "$DIR" pull --ff-only --quiet || die "the update could not be downloaded"
    after=$(git -C "$DIR" rev-parse --short HEAD)
    if [[ $before == "$after" ]]; then ok "already up to date ($after)"; else ok "$before → $after"; fi
    if [[ $before == "$after" && -z $PORTABLE ]] && check_engine >/dev/null; then return; fi
    # A new version may need new packages: ask the new installer, not this copy.
    if [[ $before != "$after" ]]; then
        local args=(_rebuild --dir "$DIR")
        [[ $YES -eq 1 ]] && args+=(--yes)
        [[ $PORTABLE == 1 ]] && args+=(--portable)
        [[ $PORTABLE == 0 ]] && args+=(--native)
        exec bash "$DIR/install.sh" "${args[@]}"
    fi
    do_rebuild
}

do_rebuild() {
    install_packages
    set_build
    build || die "the build failed"
    if [[ -f $DATA/applications/djyx.desktop ]]; then add_launcher; fi
    if [[ -f $BIN ]]; then add_command; fi
    if running; then warn "DJyx is open: restart it to use the new version"; fi
    finish
}

do_repair() {
    local i any=0 failed=0
    diagnose
    if interactive; then
        ((PROBLEMS)) || say "  No problems found. You can still redo any part."
        menu "What should be repaired?" multi
    elif ((PROBLEMS == 0)); then
        say "  No problems found."
        return
    elif [[ $YES -eq 0 ]]; then
        die "run it in a terminal to choose, or add --yes to fix everything found"
    fi
    step "Repair"
    for i in "${!ITEMS[@]}"; do
        [[ ${ON[i]} -eq 1 ]] || continue
        any=1
        "fix_${ITEMS[i]}" || failed=1
    done
    ((any)) || { say "  Nothing selected."; return; }
    diagnose
    ((PROBLEMS == 0 && failed == 0)) || die "some problems remain"
    finish
}

do_uninstall() {
    step "Uninstall"
    running && die "close DJyx first"
    if interactive; then confirm "Remove DJyx from this user?" || { say "Nothing changed."; return; }; fi
    rm -f "$DATA/applications/djyx.desktop" "$DATA/icons/hicolor/scalable/apps/djyx.svg"
    if [[ -f $BIN ]] && grep -q "Created by the DJyx installer" "$BIN"; then rm -f "$BIN"; fi
    command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
    ok "menu entry, icon and command removed"
    # Only the folder this installer created is deleted, and never with unsaved work in it.
    if [[ $DIR != "$DEFAULT_DIR" ]]; then
        warn "kept your clone: $DIR"
    elif is_djyx "$DIR"; then
        if [[ -n $(git -C "$DIR" status --porcelain 2>/dev/null) ]]; then warn "kept $DIR: it has local changes"
        else rm -rf -- "$DIR"; ok "program removed"; fi
    fi
    if [[ -d $CONFIG ]]; then
        if interactive && confirm "Delete your scenes, banks and device equalisers too?"; then
            rm -rf -- "$CONFIG"
            ok "settings deleted"
        else
            warn "kept your settings: $CONFIG"
        fi
    fi
    say "  System packages were left installed."
}

main() {
    while (($#)); do
        case $1 in
            install | update | repair | check | uninstall | _rebuild) ACTION=$1 ;;
            --dir) [[ -n ${2:-} ]] || die "--dir needs a folder"; DIR=$(realpath -m -- "$2"); shift ;;
            --portable) PORTABLE=1 ;;
            --native) PORTABLE=0 ;;
            -y | --yes) YES=1 ;;
            -h | --help) usage; exit 0 ;;
            *) usage >&2; die "unknown option: $1" ;;
        esac
        shift
    done
    ((EUID != 0)) || die "run it as your normal user; it asks for sudo only to install packages"
    command -v pacman >/dev/null || die "this installer is for Arch Linux"
    trap '[[ ! -t 1 ]] || printf "\e[?25h"' EXIT
    trap 'say; exit 130' INT

    if [[ -z $DIR ]]; then
        local here=${BASH_SOURCE[0]:-}
        here=$(cd "$(dirname "${here:-.}")" 2>/dev/null && pwd || true)
        if [[ -n $here ]] && is_djyx "$here"; then DIR=$here; else DIR=$DEFAULT_DIR; fi
    fi

    if [[ -z $ACTION ]]; then
        [[ -t 0 && -t 1 ]] || { usage; exit 1; }
        say "${O}${B}DJyx${N}  ${D}real-time DJ panel for Spotify${N}"
        LABELS=("Install" "Update" "Repair" "Uninstall")
        menu "What do you want to do?" single
        local actions=(install update repair uninstall)
        ACTION=${actions[CHOICE]}
    fi
    case $ACTION in
        install) do_install ;;
        update) do_update ;;
        repair) do_repair ;;
        check) diagnose; ((PROBLEMS == 0)) ;;
        uninstall) do_uninstall ;;
        _rebuild) do_rebuild ;;
    esac
}

main "$@"
exit
