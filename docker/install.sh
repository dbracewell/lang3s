#!/bin/sh
# Downloads Lang3s into a new folder: install.sh [FOLDER] (default: lang3s)
# Get this script from a release on GitHub. Each release has its own, which installs exactly that version.
set -eu

# docker/release.py fills these in.
repository='@REPOSITORY@'
version='@VERSION@'

fail() {
    echo "Error: $*" >&2
    exit 1
}

download() {
    curl --fail --location --proto '=https' --silent --show-error --output "$temporary/$1" \
        "https://github.com/$repository/releases/download/v$version/$1" || fail "cannot download $1"
}

sha256() {
    if command -v sha256sum > /dev/null; then
        sha256sum < "$1"
    else
        shasum -a 256 < "$1"
    fi | cut -d ' ' -f 1
}

main() {
    case "$version" in
        @*) fail "this is the source of the script. Use the install.sh of a release on GitHub." ;;
    esac
    case "$#:${1-}" in
        0: | 1:[!-]*) ;;
        *) fail "usage: install.sh [FOLDER]" ;;
    esac
    folder=${1-lang3s}

    command -v curl > /dev/null || fail "curl is not installed"
    command -v sha256sum > /dev/null || command -v shasum > /dev/null || fail "sha256sum or shasum is not installed"
    if [ -e "$folder/compose.yaml" ] || [ -L "$folder/compose.yaml" ]; then
        fail "$folder already has a compose.yaml. Nothing was changed."
    fi

    temporary=$(mktemp -d)
    trap 'rm -rf "$temporary"' EXIT
    # Some shells skip the EXIT trap when a signal ends them.
    trap 'exit 1' HUP INT TERM

    download SHA256SUMS
    download compose.yaml
    expected=$(awk '$2 == "compose.yaml" { print $1 }' "$temporary/SHA256SUMS")
    if [ -z "$expected" ] || [ "$(sha256 "$temporary/compose.yaml")" != "$expected" ]; then
        fail "compose.yaml does not match its checksum. Nothing was installed."
    fi

    mkdir -p "$folder"
    mv "$temporary/compose.yaml" "$folder/compose.yaml"

    cat << END
Downloaded Lang3s $version to $folder/compose.yaml. It is not running yet. What is left to do, in that folder:

  1. Create the secrets.
  2. Start Lang3s: docker compose up --wait

"Run with Docker" describes both: https://github.com/$repository/blob/v$version/README.md#run-with-docker
END
}

# On the last line, so that a download that was cut off runs nothing.
main "$@"
