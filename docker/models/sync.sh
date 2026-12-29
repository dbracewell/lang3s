#!/bin/sh
# Copies the models in SOURCE to the volume TARGET, unless this version is already there.
# Usage: sync.sh [SOURCE] [TARGET]
#
# SOURCE holds VERSION, SHA256SUMS and files/. On the volume, models/.lang3s-models/ holds two records:
#   owned      Every file that this script copied, or was about to copy. Only these are ever removed.
#   installed  VERSION and SHA256SUMS of the last complete copy. Absent while a copy is under way.
set -u
umask 022
export LC_ALL=C

source=${1:-/models}
target=${2:-/filestore}
sums=$source/SHA256SUMS
records=$target/models/.lang3s-models

fail() {
    echo "Models not installed: $*" >&2
    exit 1
}

# Follows links, because a Hugging Face cache on the volume may consist of links.
size() {
    ls -lnL "$1" 2>/dev/null | {
        read -r _ _ _ _ bytes _
        echo "$bytes"
    }
}

checksum() {
    sum=$(sha256sum 2>/dev/null <"$1") && echo "${sum%% *}"
}

# In the same folder, so that moving the file into place cannot leave half a file.
temporary() {
    echo "${1%/*}/.${1##*/}.lang3s-tmp"
}

is_installed() {
    cat "$source/VERSION" "$sums" | cmp -s - "$records/installed" || return 1
    while read -r _ name; do
        [ -f "$target/$name" ] && [ "$(size "$target/$name")" = "$(size "$source/files/$name")" ] || return 1
    done <"$sums"
}

copy() {
    file=$target/$2
    partial=$(temporary "$file")
    [ ! -d "$file" ] || fail "$file is a folder"
    error=$(mkdir -p "${file%/*}" 2>&1) || fail "could not create the folder of $2: $error"
    error=$(cp "$source/files/$2" "$partial" 2>&1) || {
        rm -f "$partial" # On a full volume, the partial file would take the last space.
        fail "could not copy $2: $error"
    }
    [ "$(checksum "$partial")" = "$1" ] || {
        rm -f "$partial"
        fail "the checksum of $2 does not match"
    }
    error=$(chmod 644 "$partial" 2>&1 && mv -f "$partial" "$file" 2>&1) || fail "could not replace $2: $error"
}

main() {
    [ -s "$sums" ] && [ -s "$source/VERSION" ] || fail "$source does not hold a models release"
    read -r version <"$source/VERSION"

    if is_installed; then
        echo "Models $version are already installed"
        exit 0
    fi

    error=$(mkdir -p "$records" 2>&1) || fail "user $(id -u) cannot write to $target: $error"
    [ -w "$records" ] || fail "user $(id -u) cannot write to $records"
    full="could not write to $records. Is the volume full?"

    # A file that is already right may be someone else's. It is not copied, so it does not become ours.
    while read -r sum name; do
        [ "$(checksum "$target/$name")" = "$sum" ] || echo "$sum  $name" || fail "$full"
    done <"$sums" >"$records/missing" || fail "$full"

    # From here on the volume may hold a mix of versions. The next run has to know every file that this one touches,
    # even after a power cut, so the record reaches the disk before the first copy does.
    touch "$records/owned" || fail "$full"
    {
        cat "$records/owned" && cut -c 67- "$records/missing"
    } >"$records/owned.new" || fail "$full"
    sort -u -o "$records/owned.new" "$records/owned.new" || fail "$full"
    mv -f "$records/owned.new" "$records/owned" || fail "$full"
    rm -f "$records/installed" || fail "could not remove $records/installed"
    sync

    # Partial files of an interrupted run go first, because the new files may need their space.
    while read -r name; do
        partial=$(temporary "$target/$name")
        [ ! -e "$partial" ] || rm -f "$partial" || fail "could not remove $partial"
    done <"$records/owned"

    while read -r sum name; do
        echo "Copying $name"
        copy "$sum" "$name"
    done <"$records/missing"

    # The new version is complete, so files that only earlier versions had can go.
    cut -c 67- "$sums" >"$records/current" || fail "$full"
    while read -r name; do
        grep -qxF -e "$name" "$records/current"
        lookup=$?
        [ "$lookup" -le 1 ] || fail "could not look up $name in $records/current" # 1 only means "not found".
        if [ "$lookup" -eq 0 ]; then
            echo "$name" || fail "$full"
        else
            rm -f "$target/$name" || fail "could not remove $name"
            rmdir "$target/${name%/*}" 2>/dev/null # Only succeeds when the folder is now empty.
        fi
    done <"$records/owned" >"$records/owned.new" || fail "$full"
    mv -f "$records/owned.new" "$records/owned" || fail "$full"
    rm -f "$records/current" "$records/missing"

    cat "$source/VERSION" "$sums" >"$records/installed.new" || fail "$full"
    sync
    mv -f "$records/installed.new" "$records/installed" || fail "$full"
    echo "Models $version installed"
}

# As PID 1 in a container the shell would ignore SIGTERM, and it runs a trap only after the current command. Waiting
# for a background job is interrupted at once, so a stop does not have to wait for a large file. The stop may also come
# when nothing is left to copy, so the message leaves that open.
stop() {
    kill "$job" 2>/dev/null
    echo "Stopped. If the models are not complete yet, the next run completes them." >&2
    exit 1
}

main &
job=$!
trap stop TERM INT
wait "$job"
