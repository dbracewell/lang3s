#!/bin/sh
# Installs Lang3s with Docker, and starts it. "Run with Docker" in the README describes the options.
# Get this script from a release on GitHub. Each release has its own, which installs that version.

# The shell reads everything up to the last brace before it runs anything. A download that was cut off is a syntax
# error, so it does nothing.
{
set -eu
export LC_ALL=C # Otherwise ranges such as a-z can include other letters.

# docker/release.py fills these in.
repository='@REPOSITORY@'
version='@VERSION@'

volume=lang3s-app_database
start_timeout=1800 # Seconds. The first start copies the models, which is slow on some disks.
newline='
'

say() {
    printf '%s\n' "$*"
}

fail() {
    say "Error: $*" >&2
    exit 1
}

usage() {
    # Does not repeat the wrong argument, because it could be a key.
    fail "unknown option, or more than one folder. Usage:
  install.sh [FOLDER] [--version V] [--address A] [--domain D] [--http-port N] [--https-port N]
             [--llm-url U] [--llm-model M] [--llm-key-file F]"
}

# --- Options ----------------------------------------------------------------------------------------------------------

# These use "case", because grep would accept a value when only one of its lines is right.

is_version() {
    case $1 in
        *[!0-9A-Za-z.-]*) return 1 ;;
    esac
    case ${1%%-*} in
        *[!0-9.]* | .* | *. | *..* | *.*.*.*) return 1 ;;
        *.*.*) ;;
        *) return 1 ;;
    esac
}

is_ipv4() {
    case $1 in
        *[!0-9.]* | .* | *. | *..* | *.*.*.*.*) return 1 ;;
        *.*.*.*) ;;
        *) return 1 ;;
    esac
    for part in $(say "$1" | tr . ' '); do
        case $part in
            0?* | ????*) return 1 ;;
        esac
        [ "$part" -le 255 ] || return 1
    done
}

is_host() {
    case $1 in
        '' | *[!0-9A-Za-z.-]* | [.-]* | *[.-] | *..*) return 1 ;;
    esac
    # Browsers and the frontend take a name that ends in a number for an IP address.
    case ${1##*.} in
        *[!0-9]*) ;;
        *) is_ipv4 "$1" ;;
    esac
}

is_port() {
    case $1 in
        '' | *[!0-9]* | 0* | ??????*) return 1 ;;
    esac
    [ "$1" -le 65535 ]
}

is_model() {
    case $1 in
        '' | *[!0-9A-Za-z._:/@+-]*) return 1 ;;
    esac
}

# Prints the host in an http(s) address, in lowercase.
url_host() {
    case $1 in
        *[!]0-9A-Za-z._~:/%[-]*) return 1 ;;
        http://* | https://*) ;;
        *) return 1 ;;
    esac
    host=${1#*://}
    host=${host%%/*}
    case $host in
        \[*\]*) host=${host%%\]*}] ;;
        *) host=${host%%:*} ;;
    esac
    [ -n "$host" ] || return 1
    say "$host" | tr '[:upper:]' '[:lower:]'
}

check_llm_url() {
    host=$(url_host "$1") || fail "--llm-url needs an address without a password, such as https://llm.example.com/v1"
    case $host in
        localhost | localhost. | 127.* | 0.0.0.0 | '[::1]' | '[0:0:0:0:0:0:0:1]')
            fail "--llm-url: in a container, $host is the container itself. For a server on this machine, use" \
                "host.docker.internal, such as http://host.docker.internal:11434/v1"
            ;;
    esac
}

read_options() {
    # Set here, because variables of the user may have the same names.
    folder='' address='' domain='' http_port=80 https_port=443 llm_url='' llm_model='' key_file=''
    while [ $# -gt 0 ]; do
        value=${2-}
        case $1 in
            --version)
                is_version "${value#v}" || fail "--version needs a version, such as 1.2.0"
                version=${value#v}
                ;;
            --address)
                is_host "$value" || fail "--address needs only a name or an IPv4 address, such as nas.local"
                address=$value
                ;;
            --domain)
                is_host "$value" || fail "--domain needs only a domain, such as lang3s.example.com"
                domain=$value
                ;;
            --http-port)
                is_port "$value" || fail "--http-port needs a number from 1 to 65535"
                http_port=$value
                ;;
            --https-port)
                is_port "$value" || fail "--https-port needs a number from 1 to 65535"
                https_port=$value
                ;;
            --llm-url)
                check_llm_url "$value"
                llm_url=$value
                ;;
            --llm-model)
                is_model "$value" || fail "--llm-model needs the name of a model, such as llama3.2:3b"
                llm_model=$value
                ;;
            --llm-key-file)
                [ -n "$value" ] || fail "--llm-key-file needs a file"
                key_file=$value
                ;;
            '' | -*) usage ;;
            *)
                [ -z "$folder" ] || usage
                folder=$1
                shift
                continue
                ;;
        esac
        shift 2
    done
    folder=${folder:-lang3s}
    secrets=$folder/secrets

    [ "$http_port" != "$https_port" ] || fail "--http-port and --https-port must differ. The defaults are 80 and 443."
    [ -n "$llm_url" ] || [ -z "$llm_model$key_file" ] || fail "--llm-model and --llm-key-file also need --llm-url"
}

# --- Checks -----------------------------------------------------------------------------------------------------------

exists() {
    [ -e "$1" ] || [ -L "$1" ]
}

has_secret() {
    [ -s "$secrets/$1" ]
}

check_folder() {
    if exists "$folder/compose.yaml" || exists "$folder/.env"; then
        fail "$folder already has a compose.yaml or .env file, and this script cannot upgrade Lang3s yet." \
            "Nothing was changed. To start what is installed there, run this in that folder: docker compose up --wait"
    fi
    has_secret DATABASE_URL && ! has_secret POSTGRES_PASSWORD &&
        fail "$secrets has a DATABASE_URL, but not its password in POSTGRES_PASSWORD. Add that file."
    if has_secret POSTGRES_PASSWORD && ! has_secret DATABASE_URL; then
        value=$(cat < "$secrets/POSTGRES_PASSWORD")
        case $value in
            '' | *[!0-9A-Za-z._~-]*)
                fail "the password in $secrets/POSTGRES_PASSWORD has characters with a meaning in addresses." \
                    "Create $secrets/DATABASE_URL yourself, with the password percent-encoded:" \
                    "postgresql://postgres:PASSWORD@database:5432/lang3s"
                ;;
        esac
    fi
}

problem() {
    problems="$problems$newline  - $*"
}

# at_least VERSION MAJOR MINOR
at_least() {
    number=${1#v}
    major=${number%%.*}
    minor=${number#*.}
    minor=${minor%%[!0-9]*}
    [ "$major" -gt "$2" ] || { [ "$major" -eq "$2" ] && [ "$minor" -ge "$3" ]; }
} 2> /dev/null # A version that is not a number is not enough.

check_docker() {
    docker_folder=
    if ! command -v docker > /dev/null; then
        problem "Docker is not installed. See https://docs.docker.com/get-started/get-docker/"
        return
    fi

    compose=$(docker compose version --short 2> /dev/null) || compose=
    if [ -z "$compose" ]; then
        problem "Docker Compose is not installed. See https://docs.docker.com/compose/install/"
    elif ! at_least "$compose" 2 24; then
        problem "Docker Compose is version $compose, but 2.24 or newer is needed"
    fi

    info=$(docker info --format '{{.ServerVersion}} {{.DockerRootDir}}' 2> /dev/null) || info=
    engine=${info%% *}
    if [ -z "$engine" ]; then
        problem "Docker is not running, or you may not use it. \"docker info\" shows the reason"
        return
    fi
    docker_folder=${info#* }
    at_least "$engine" 25 0 || problem "Docker Engine is version $engine, but 25 or newer is needed"
    if ! has_secret POSTGRES_PASSWORD && docker volume inspect "$volume" > /dev/null 2>&1; then
        problem "there is already a Lang3s database (the Docker volume $volume), but its password is not in" \
            "$secrets/POSTGRES_PASSWORD. Install into the folder that has it, or copy that secrets folder"
    fi
}

check_disk() {
    # With Docker Desktop, the folder is in a virtual machine, whose disk is a file of the user.
    disk=$docker_folder
    [ -d "$disk" ] || disk=$HOME
    free=$(df -Pk "$disk" | awk 'NR == 2 { print $4 }')
    [ "${free:-0}" -ge 15000000 ] || problem "less than 15 GB are free on the disk of $disk"
}

# check_port PORT OPTION
check_port() {
    code=0
    curl --silent --noproxy '*' --connect-timeout 2 --max-time 3 --output /dev/null "http://127.0.0.1:$1/" || code=$?
    # 7: nothing accepts connections there. Any other result, also an error, comes from a program that does.
    [ "$code" -eq 7 ] || problem "port $1 is in use. Choose another one with $2"
}

check_machine() {
    problems=
    check_docker
    check_disk
    if command -v curl > /dev/null; then
        check_port "$http_port" --http-port
        check_port "$https_port" --https-port
    else
        problem "curl is not installed"
    fi
    command -v sha256sum > /dev/null || command -v shasum > /dev/null ||
        problem "sha256sum or shasum is not installed"
    [ -z "$problems" ] || fail "Lang3s cannot be installed yet. Nothing was changed.$problems"
}

# --- Key of the LLM ---------------------------------------------------------------------------------------------------

has_terminal() {
    (: < /dev/tty > /dev/tty) 2> /dev/null
}

read_key() {
    key=
    if [ -n "$key_file" ]; then
        [ -r "$key_file" ] && [ ! -d "$key_file" ] || fail "cannot read the file in --llm-key-file"
        key=$(cat < "$key_file")
        [ -n "$key" ] || fail "the file in --llm-key-file is empty"
    elif [ -n "$llm_url" ] && ! has_secret AGENT_API_KEY && has_terminal; then
        terminal=$(stty -g < /dev/tty)
        stty -echo < /dev/tty
        printf 'Key of the LLM (hidden, only press Enter if it needs none): ' > /dev/tty
        read -r key < /dev/tty || true
        restore_terminal
        say > /dev/tty
    fi
    case $key in
        *[!!-~]*) fail "the key of the LLM has to be one line without spaces" ;;
    esac
}

restore_terminal() {
    [ -z "$terminal" ] || stty "$terminal" < /dev/tty || true # The clean-up on exit has to go on.
    terminal=
}

# --- Installation -----------------------------------------------------------------------------------------------------

download() {
    # Gives up when nothing arrives for a while. A limit on the whole time would also stop slow connections.
    curl --fail --location --proto '=https' --silent --show-error --output "$temporary/$1" \
        --connect-timeout 30 --speed-limit 1 --speed-time 60 \
        "https://github.com/$repository/releases/download/v$version/$1" ||
        fail "cannot download $1 of version $version. Nothing was installed."
}

sha256() {
    if command -v sha256sum > /dev/null; then
        sha256sum < "$1"
    else
        shasum -a 256 < "$1"
    fi | cut -d ' ' -f 1
}

download_release() {
    temporary=$(mktemp -d)
    download SHA256SUMS
    download compose.yaml
    expected=$(awk '$2 == "compose.yaml" { print $1 }' "$temporary/SHA256SUMS")
    if [ -z "$expected" ] || [ "$(sha256 "$temporary/compose.yaml")" != "$expected" ]; then
        fail "compose.yaml does not match its checksum. Nothing was installed."
    fi
}

random() {
    digits=$(od -An -N32 -tx1 /dev/urandom | tr -dc 0-9a-f)
    [ ${#digits} -eq 64 ] || fail "cannot read random data from /dev/urandom"
    say "$digits"
}

# write_secret NAME VALUE. Keeps a value that is already there.
write_secret() {
    if ! has_secret "$1"; then
        # The file gets its name only when it is complete. An interrupted run must not leave half a secret.
        printf '%s' "$2" > "$secrets/.$1.new"
        mv -f "$secrets/.$1.new" "$secrets/$1"
    fi
    # The containers read the file as users that do not exist on this machine. The folder is private.
    chmod 644 "$secrets/$1"
}

write_secrets() {
    mkdir -p "$folder"
    [ -d "$secrets" ] || mkdir -m 700 "$secrets"
    chmod 700 "$secrets"
    for name in POSTGRES_PASSWORD BETTER_AUTH_SECRET ADMIN_PASSPHRASE SYSTEM_KEY; do
        value=$(random)
        write_secret "$name" "$value$newline"
    done
    value=$(cat < "$secrets/POSTGRES_PASSWORD")
    write_secret DATABASE_URL "postgresql://postgres:$value@database:5432/lang3s"
    if [ -n "$key" ] && has_secret AGENT_API_KEY; then
        say "$secrets/AGENT_API_KEY already has a key. It was kept, and the one in --llm-key-file was not used."
    fi
    write_secret AGENT_API_KEY "$key"
}

# The address of this machine in the local network, or nothing.
detect_address() {
    if [ "$(uname)" = Darwin ]; then
        interface=$(route -n get default 2> /dev/null | awk '$1 == "interface:" { print $2 }')
        found=$(ipconfig getifaddr "$interface" 2> /dev/null) || found=
    else
        found=$(ip -4 route get 1.1.1.1 2> /dev/null | sed -n 's/.* src \([^ ]*\).*/\1/p')
    fi
    ! is_ipv4 "$found" || say "$found"
}

setting() {
    [ -z "$2" ] || say "$1=$2"
}

write_settings() {
    {
        say "# Settings of Lang3s: https://github.com/$repository/blob/v$version/README.md#settings"
        setting LANG3S_LAN_ADDRESS "$lan_address"
        setting LANG3S_EXTRA_ADDRESS "$address"
        setting LANG3S_DOMAIN "$domain"
        setting LANG3S_HTTP_PORT "$http_port"
        setting LANG3S_HTTPS_PORT "$https_port"
        setting AGENT_BASE_URL "$llm_url"
        setting AGENT_MODEL "$llm_model"
    } > "$temporary/.env"
    mv "$temporary/.env" "$folder/.env"
}

# --- Start ------------------------------------------------------------------------------------------------------------

# Compose prefers these variables to .env, so a later start without them would run something else.
forget_variables() {
    for name in $(env | sed -n 's/^\([A-Z][A-Z0-9_]*\)=.*/\1/p'); do
        case $name in
            COMPOSE_* | LANG3S_* | AGENT_BASE_URL | AGENT_MODEL | ANNOTATION_NUM_WORKERS) unset "$name" ;;
        esac
    done
}

# Prints a path so that it can be pasted into a shell.
quoted() {
    case $1 in
        *[!0-9A-Za-z._/-]*) say "'$(say "$1" | sed "s/'/'\\\\''/g")'" ;;
        *) say "$1" ;;
    esac
}

start() {
    cd "$folder"
    forget_variables
    say "Downloading and starting Lang3s $version. This can take several minutes."
    if ! docker compose pull --policy missing ||
        ! docker compose up --detach --wait --wait-timeout "$start_timeout"; then
        fail "Lang3s did not start. To see why:

  cd $(quoted "$PWD")
  docker compose ps -a
  docker compose logs

To continue after that, run this in the same folder: docker compose up --wait"
    fi
}

# The default port is left out, as in a browser.
print_addresses() {
    http_suffix=:$http_port https_suffix=:$https_port
    [ "$http_port" != 80 ] || http_suffix=
    [ "$https_port" != 443 ] || https_suffix=
    say "  http://localhost$http_suffix"
    [ -z "$lan_address" ] || say "  http://$lan_address$http_suffix"
    [ -z "$address" ] || [ "$address" = "$lan_address" ] || say "  http://$address$http_suffix"
    [ -z "$domain" ] || say "  https://$domain$https_suffix"
}

print_result() {
    say
    say "Lang3s $version is running. Open one of these addresses:"
    print_addresses
    if [ -z "$lan_address$address$domain" ]; then
        say "No address for other machines was found. To add one, set LANG3S_LAN_ADDRESS in $PWD/.env,"
        say "then run this in that folder: docker compose up --wait"
    fi
    say
    say "The first page asks for a passphrase. It is in this file:"
    say "  $PWD/secrets/ADMIN_PASSPHRASE"
    say
    say "Keep a copy of the folder $PWD/secrets. Without it, Lang3s cannot open its database."
}

main() {
    case $repository in
        @*) fail "this is the source of the script. Use the install.sh of a release on GitHub." ;;
    esac
    # A variable that the user exported would pass a secret on to other programs. CDPATH changes what cd does.
    unset key value digits CDPATH
    terminal='' temporary=''
    trap 'restore_terminal; [ -z "$temporary" ] || rm -rf "$temporary"' EXIT
    # Some shells skip the EXIT trap when a signal ends them.
    trap 'exit 1' HUP INT TERM

    read_options "$@"
    check_folder
    check_machine
    read_key
    download_release

    lan_address=$(detect_address)
    write_secrets
    write_settings
    # Last, because a folder with this file counts as an installation.
    mv "$temporary/compose.yaml" "$folder/compose.yaml"

    start
    print_result
}

# The script itself may be on the standard input. No other program may read from it.
main "$@" < /dev/null
exit
}
