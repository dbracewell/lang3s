#!/bin/sh
# Installs Lang3s with Docker, and starts it. In a folder that already has Lang3s, it upgrades it after a backup, or
# restores a backup. "Run with Docker" in the README describes the options.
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
             [--llm-url U] [--llm-model M] [--llm-key-file F]
  install.sh [FOLDER] --restore BACKUP [--yes]"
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
    restore='' confirmed='' version_option='' setting_option=''
    while [ $# -gt 0 ]; do
        value=${2-}
        case $1 in
            --address | --domain | --http-port | --https-port | --llm-*) setting_option=$1 ;;
        esac
        case $1 in
            --version)
                is_version "${value#v}" || fail "--version needs a version, such as 1.2.0"
                version=${value#v}
                version_option=$1
                ;;
            --restore)
                [ -n "$value" ] || fail "--restore needs the name of a folder in the backups folder"
                restore=$value
                ;;
            --yes)
                confirmed=yes
                shift
                continue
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
    [ -n "$restore" ] || [ -z "$confirmed" ] || fail "--yes only goes with --restore"
    [ -z "$restore" ] || [ -z "$version_option$setting_option" ] ||
        fail "--restore does not go with ${setting_option:-$version_option}. The version and settings are in the backup."
}

# --- Checks -----------------------------------------------------------------------------------------------------------

exists() {
    [ -e "$1" ] || [ -L "$1" ]
}

has_secret() {
    [ -s "$secrets/$1" ]
}

check_secrets() {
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

# Prints how many kilobytes are free on the disk of a folder.
free_space() {
    df -Pk "$1" | awk 'NR == 2 { free = $4 } END { print free + 0 }'
}

check_disk() {
    # With Docker Desktop, the folder is in a virtual machine, whose disk is a file of the user.
    disk=$docker_folder
    [ -d "$disk" ] || disk=$HOME
    [ "$(free_space "$disk")" -ge 15000000 ] || problem "less than 15 GB are free on the disk of $disk"
}

# check_port PORT OPTION
check_port() {
    code=0
    curl --silent --noproxy '*' --connect-timeout 2 --max-time 3 --output /dev/null "http://127.0.0.1:$1/" || code=$?
    # 7: nothing accepts connections there. Any other result, also an error, comes from a program that does.
    [ "$code" -eq 7 ] || problem "port $1 is in use. Choose another one with $2"
}

check_ports() {
    if command -v curl > /dev/null; then
        check_port "$http_port" --http-port
        check_port "$https_port" --https-port
    fi
}

check_download_programs() {
    command -v curl > /dev/null || problem "curl is not installed"
    command -v sha256sum > /dev/null || command -v shasum > /dev/null ||
        problem "sha256sum or shasum is not installed"
}

# check_machine CHECK...
check_machine() {
    problems=
    for check in "$@"; do
        "$check"
    done
    [ -z "$problems" ] || fail "this machine is not ready. Nothing was changed.$problems"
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

# --- Files of a release -----------------------------------------------------------------------------------------------

download() {
    # Gives up when nothing arrives for a while. A limit on the whole time would also stop slow connections.
    curl --fail --location --proto '=https' --silent --show-error --output "$temporary/$1" \
        --connect-timeout 30 --speed-limit 1 --speed-time 60 \
        "https://github.com/$repository/releases/download/v$version/$1" ||
        fail "cannot download $1 of version $version. Nothing was changed."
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
        fail "compose.yaml does not match its checksum. Nothing was changed."
    fi
}

# replace_file FROM TO. An interrupted run leaves the old file or the new one, never half of it.
replace_file() {
    cp "$1" "${2%/*}/.${2##*/}.new"
    mv -f "${2%/*}/.${2##*/}.new" "$2"
}

# --- Secrets and settings ---------------------------------------------------------------------------------------------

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

# Needs check_secrets first.
write_database_url() {
    value=$(cat < "$secrets/POSTGRES_PASSWORD")
    write_secret DATABASE_URL "postgresql://postgres:$value@database:5432/lang3s"
}

write_secrets() {
    mkdir -p "$folder"
    [ -d "$secrets" ] || mkdir -m 700 "$secrets"
    chmod 700 "$secrets"
    for name in POSTGRES_PASSWORD BETTER_AUTH_SECRET ADMIN_PASSPHRASE SYSTEM_KEY; do
        value=$(random)
        write_secret "$name" "$value$newline"
    done
    write_database_url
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

# From here on, Compose finds its files in the current folder.
enter_folder() {
    cd "$folder"
    folder=$PWD
    secrets=$folder/secrets
}

# start [OPTION...] [SERVICE]
start() {
    docker compose up --detach --wait --wait-timeout "$start_timeout" "$@"
}

print_log_commands() {
    say "  cd $(quoted "$folder")
  docker compose ps -a
  docker compose logs"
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

# print_running VERSION
print_running() {
    say
    say "Lang3s $1 is running. Open one of these addresses:"
    print_addresses
}

# --- Install ----------------------------------------------------------------------------------------------------------

install() {
    ! exists "$folder/.env" ||
        fail "$folder has a .env file but no compose.yaml, so it is not an installation of Lang3s. Nothing was changed."
    check_secrets
    check_machine check_docker check_disk check_download_programs check_ports
    read_key
    download_release

    lan_address=$(detect_address)
    write_secrets
    write_settings
    # Last, because a folder with this file counts as an installation.
    mv "$temporary/compose.yaml" "$folder/compose.yaml"

    enter_folder
    say "Downloading and starting Lang3s $version. This can take several minutes."
    if ! docker compose pull --policy missing || ! start; then
        fail "Lang3s did not start. To see why:

$(print_log_commands)

To continue after that, run this in the same folder: docker compose up --wait"
    fi

    print_running "$version"
    if [ -z "$lan_address$address$domain" ]; then
        say "No address for other machines was found. To add one, set LANG3S_LAN_ADDRESS in $folder/.env,"
        say "then run this in that folder: docker compose up --wait"
    fi
    say
    say "The first page asks for a passphrase. It is in this file:"
    say "  $secrets/ADMIN_PASSPHRASE"
    say
    say "Keep a copy of the folder $secrets. Without it, Lang3s cannot open its database."
}

# --- An existing installation -----------------------------------------------------------------------------------------

# Prints the version in a compose.yaml, or fails if no release made the file.
version_in() {
    found=$(sed -n 's|^ *image: .*/lang3s-backend:\([^ ]*\)$|\1|p' "$1" | sort -u)
    is_version "$found" && say "$found"
}

read_installed_version() {
    installed=$(version_in "$folder/compose.yaml") ||
        fail "$folder has a compose.yaml that names no version of Lang3s, so no release of Lang3s made it." \
            "Nothing was changed."
}

# read_setting NAME DEFAULT
read_setting() {
    value=
    [ ! -f .env ] || value=$(sed -n "s/^$1=//p" .env | sed "s/ #.*//; s/[\"' ]//g" | tail -n 1)
    say "${value:-$2}"
}

# What print_addresses needs.
read_settings() {
    lan_address=$(read_setting LANG3S_LAN_ADDRESS '')
    address=$(read_setting LANG3S_EXTRA_ADDRESS '')
    domain=$(read_setting LANG3S_DOMAIN '')
    http_port=$(read_setting LANG3S_HTTP_PORT 80)
    https_port=$(read_setting LANG3S_HTTPS_PORT 443)
}

# compose_with FILE ARGUMENT... Uses another compose.yaml for the installation in this folder.
compose_with() {
    file=$1
    shift
    docker compose --file "$file" --project-directory "$folder" "$@"
}

sql() {
    docker compose exec -T --env PGOPTIONS=--client-min-messages=warning database \
        psql --username=postgres --dbname=postgres --no-psqlrc --quiet --tuples-only --no-align \
        --set=ON_ERROR_STOP=1 --command="$1"
}

# Prints the name of a database if it exists. Fails if Postgres does not answer.
find_database() {
    sql "SELECT datname FROM pg_database WHERE datname = '$1'"
}

# accounts FILE SCRIPT. Runs JavaScript in the image of the frontend in a compose.yaml. It has the volume with the auth
# database, and a library for it.
accounts() {
    compose_with "$1" run --rm --no-deps -T frontend node -e "
        const fs = require('fs'), Database = require('better-sqlite3');
        const file = process.env.AUTH_DATABASE_URL, restored = file + '.restored';
        $2"
}

start_database() {
    was_running=$(docker compose ps --quiet)
    [ -n "$was_running" ] || on_failure=start_again
    start --no-recreate database || fail "the database does not start."
}

# By name, because a stop of everything would include the database, and another version can have other services.
stop_services() {
    services=$(docker compose ps --all --orphans=false --services)
    set --
    for service in $services; do
        [ "$service" = database ] || set -- "$@" "$service"
    done
    [ $# -eq 0 ] || docker compose stop "$@"
}

# --- Failures and signals ---------------------------------------------------------------------------------------------

catch_signals() {
    # Some shells skip the EXIT trap when a signal ends them. PIPE: the program that shows the output has ended.
    trap 'exit 1' HUP INT TERM PIPE
}

ignore_signals() {
    trap '' HUP INT TERM PIPE
}

clean_up() {
    ignore_signals
    restore_terminal
    [ -z "$temporary" ] || rm -rf "$temporary"
    [ -z "$partial_backup" ] || rm -rf "$partial_backup"
    [ -z "$on_failure" ] || "$on_failure" >&2 || true
}

# These are the values of on_failure: what to do if the script ends now.

# Nothing has changed for the installed version.
start_again() {
    say
    if [ -z "$was_running" ]; then
        docker compose stop
        say "Lang3s $installed was not running before, so it was stopped again. Its data did not change."
        return
    fi
    say "Starting Lang3s $installed again."
    # Docker goes on stopping a container after an interrupted stop, and until then the container counts as running.
    stop_services
    if start; then
        say "Lang3s $installed is running again. Its data did not change."
    else
        say "Lang3s $installed did not start again. Its data did not change. To see why:

$(print_log_commands)

To start it, run this in the same folder: docker compose up --wait"
    fi
}

# print_restore_command NAME. Works without a local copy of the script.
print_restore_command() {
    say "  curl -fsSL https://github.com/$repository/releases/download/v$version/install.sh |" \
        "sh -s -- $(quoted "$folder") --restore $(quoted "$1")"
}

explain_new_version() {
    say "
Lang3s $version did not start. To see why:

$(print_log_commands)

To go back to Lang3s $installed, with the data from before the upgrade:

$(print_restore_command "$backup_name")"
}

# Only this run has changed nothing. An earlier one may have stopped in the middle of swap_databases, and then the
# current version must not start with what it left.
undo_restore() {
    if [ "$half_restored" = unknown ] && ! { start database && check_half_restored; }; then
        explain_no_database
    elif [ "$half_restored" = yes ]; then
        explain_half_restored
    else
        sql 'DROP DATABASE IF EXISTS lang3s_restored WITH (FORCE)'
        start_again
    fi
}

explain_no_database() {
    say "
The database does not start, so Lang3s was not started either. This run did not change its data. To see why:

$(print_log_commands)

To restore the backup after that, run this:

$(print_restore_command "$backup")"
}

# Both names change in one transaction, so if the restored database still has its first name, nothing has changed.
check_swap() {
    if [ "$(find_database lang3s_restored)" = lang3s_restored ]; then
        undo_restore
    else
        explain_half_restored
    fi
}

explain_half_restored() {
    say "
Only a part of the backup is restored, so Lang3s was not started. Do not start it like this. The backup is complete.
Run this to restore all of it:

$(print_restore_command "$backup")"
}

explain_restored_version() {
    say "
The backup is restored, but Lang3s $backup_version did not start. To see why:

$(print_log_commands)

To start it, run this in the same folder: docker compose up --wait"
}

# --- Upgrade ----------------------------------------------------------------------------------------------------------

# Prints whether version $1 is older or newer than version $2, or the same, as semver.org defines it.
compare_versions() {
    say "$1 $2" | awk '
        function compare(a, b,    x, y, i, n, m, numbers) {
            n = split(a, x, ".")
            m = split(b, y, ".")
            for (i = 1; i <= n || i <= m; i++) {
                if (i > n) return "older"
                if (i > m) return "newer"
                numbers = (x[i] !~ /[^0-9]/) + (y[i] !~ /[^0-9]/)
                if (numbers == 1) return x[i] !~ /[^0-9]/ ? "older" : "newer"
                if (numbers == 2 && x[i] + 0 != y[i] + 0) return x[i] + 0 < y[i] + 0 ? "older" : "newer"
                if (numbers == 0 && x[i] "" != y[i] "") return x[i] "" < y[i] "" ? "older" : "newer"
            }
            return "same"
        }
        {
            for (i = 1; i <= 2; i++) {
                final[i] = pre_release[i] = $i
                sub(/-.*/, "", final[i])
                if (!sub(/^[^-]*-/, "", pre_release[i])) pre_release[i] = ""
            }
            result = compare(final[1], final[2])
            if (result == "same" && pre_release[1] != pre_release[2]) {
                if (pre_release[1] == "") result = "newer"
                else if (pre_release[2] == "") result = "older"
                else result = compare(pre_release[1], pre_release[2])
            }
            print result
        }'
}

check_backup_space() {
    database_size=$(sql "SELECT pg_database_size('lang3s')") || database_size=
    case $database_size in
        '' | *[!0-9]*) fail "cannot read the size of the database, so it is unknown whether a backup fits." ;;
    esac
    # Without this size, the backup itself finds out what is wrong.
    accounts_size=$(accounts "$folder/compose.yaml" '
        const size = (name) => fs.statSync(name, { throwIfNoEntry: false })?.size ?? 0;
        console.log(size(file) + size(file + "-wal"));') || accounts_size=0
    # In kilobytes, with 100 MB to spare.
    needed=$(((database_size + accounts_size) / 1024 + 100000))
    [ "$(free_space "$folder")" -ge "$needed" ] ||
        fail "the backup can need $((needed / 1000)) MB, but less is free on the disk of $folder."
}

is_dump() {
    [ "$(head -c 5 "$1" 2> /dev/null)" = PGDMP ]
}

is_sqlite() {
    [ "$(head -c 15 "$1" 2> /dev/null)" = "SQLite format 3" ]
}

# Creates backups/DATE-TIME-VERSION. It has another name until it is complete.
back_up() {
    [ -d backups ] || mkdir -m 700 backups
    chmod 700 backups
    first_name=$(date +%Y-%m-%d-%H%M%S)-$installed
    backup_name=$first_name number=1
    while exists "backups/$backup_name" || exists "backups/.$backup_name.partial"; do
        number=$((number + 1))
        backup_name=${first_name}_$number
    done
    partial=$folder/backups/.$backup_name.partial
    mkdir -m 700 "$partial"
    partial_backup=$partial # Only now, because clean_up removes it.

    docker compose exec -T database pg_dump --username=postgres --format=custom lang3s > "$partial/database.dump" ||
        fail "the backup of the database failed."
    is_dump "$partial/database.dump" || fail "the backup of the database is not complete."
    # VACUUM INTO also copies what is only in the -wal file. The copy goes through /tmp of the container, because the
    # user of the container cannot write to the folder of the backup.
    accounts "$folder/compose.yaml" '
        if (fs.existsSync(file)) {
            new Database(file).exec("VACUUM INTO '\''/tmp/copy.db'\''");
            fs.createReadStream("/tmp/copy.db").pipe(process.stdout);
        } else {
            console.log("none");
        }' > "$partial/accounts.db" || fail "the backup of the accounts failed."
    if ! is_sqlite "$partial/accounts.db"; then
        # Without the database, Lang3s never ran. Anything else than "none" is a copy that went wrong.
        [ "$(head -c 5 "$partial/accounts.db")" = none ] || fail "the backup of the accounts is not complete."
        rm "$partial/accounts.db"
    fi
    cp -RL secrets compose.yaml "$partial"
    if [ -f .env ]; then cp .env "$partial"; else : > "$partial/.env"; fi

    mv "$partial" "backups/$backup_name"
    partial_backup=
    backup=$folder/backups/$backup_name
}

print_size() {
    find "$1" -type f -exec wc -c {} \; | awk '
        { size += $1 }
        END {
            if (size >= 1e9) printf "%.1f GB\n", size / 1e9
            else if (size >= 1e6) printf "%.1f MB\n", size / 1e6
            else printf "%d KB\n", size / 1e3 + 1
        }'
}

upgrade() {
    read_installed_version
    [ -z "$setting_option" ] ||
        fail "$folder already has Lang3s, so $setting_option does not work there. Change $folder/.env instead, then" \
            "run this in that folder: docker compose up --wait"
    case $(compare_versions "$version" "$installed") in
        same)
            say "Lang3s $installed is already installed in $folder. Nothing was changed. To start it, or to see its logs:

  cd $(quoted "$(cd "$folder" && pwd)")
  docker compose up --wait
  docker compose logs"
            return
            ;;
        older)
            fail "version $version is older than the installed version $installed, which may have changed the database." \
                "Nothing was changed. To go back, restore a backup from $folder/backups with --restore BACKUP."
            ;;
    esac
    say "Lang3s $installed is installed in $folder. Upgrading it to $version."
    check_secrets
    check_machine check_docker check_disk check_download_programs
    download_release
    enter_folder

    say "Downloading Lang3s $version. Lang3s $installed goes on running."
    compose_with "$temporary/compose.yaml" pull --policy missing ||
        fail "cannot download the images of version $version. Nothing was changed."
    start_database
    check_backup_space

    say "Stopping Lang3s $installed for the backup."
    on_failure=start_again
    stop_services
    back_up
    key=
    write_secrets

    ignore_signals
    replace_file "$temporary/compose.yaml" "$folder/compose.yaml"
    on_failure=explain_new_version
    catch_signals

    say "The backup is complete. Starting Lang3s $version. This can take several minutes."
    start --remove-orphans
    on_failure=

    read_settings
    print_running "$version"
    say
    say "The backup of Lang3s $installed is in this folder ($(print_size "$backup")):"
    say "  $backup"
    say "It includes the secrets, so keep it private. This script never deletes a backup."
}

# --- Restore ----------------------------------------------------------------------------------------------------------

# Accepts the name of a folder in backups, or a path.
find_backup() {
    case $restore in
        */*) backup=$restore ;;
        *) backup=$folder/backups/$restore ;;
    esac
    backup=$(cd "$backup" 2> /dev/null && pwd) || fail "there is no backup $restore. Nothing was changed."
    case ${backup##*/} in
        .*) fail "$backup is not a complete backup. Nothing was changed." ;;
    esac
    if ! is_dump "$backup/database.dump" || ! [ -f "$backup/.env" ] || ! [ -s "$backup/secrets/POSTGRES_PASSWORD" ] ||
        ! backup_version=$(version_in "$backup/compose.yaml" 2> /dev/null); then
        fail "$backup is not a complete backup. Nothing was changed."
    fi
    ! exists "$backup/accounts.db" || is_sqlite "$backup/accounts.db" ||
        fail "accounts.db in $backup is damaged. Nothing was changed."
}

confirm() {
    say "This replaces Lang3s $installed in $folder with Lang3s $backup_version from this backup:"
    say "  $backup"
    say "Everything that was added or changed after the backup will be lost."
    [ -z "$confirmed" ] || return 0
    has_terminal || fail "there is no terminal to ask for a confirmation. Add --yes to restore. Nothing was changed."
    printf 'Type "yes" to go on: ' > /dev/tty
    read -r answer < /dev/tty || answer=
    [ "$answer" = yes ] || fail "not confirmed. Nothing was changed."
}

# Only swap_databases creates this database, and a complete restore deletes it.
check_half_restored() {
    replaced=$(find_database lang3s_replaced) || return 1
    if [ -n "$replaced" ]; then half_restored=yes; else half_restored=no; fi
}

# Puts everything next to the current data, which stays as it is.
prepare_databases() {
    sql 'DROP DATABASE IF EXISTS lang3s_restored WITH (FORCE)'
    sql 'CREATE DATABASE lang3s_restored TEMPLATE template0'
    docker compose exec -T database pg_restore --username=postgres --dbname=lang3s_restored --exit-on-error \
        --single-transaction < "$backup/database.dump" || fail "the database in the backup cannot be restored."

    if [ -f "$backup/accounts.db" ]; then
        accounts "$backup/compose.yaml" '
            require("stream/promises")
                .pipeline(process.stdin, fs.createWriteStream(restored, { flush: true }))
                .then(() => {
                    const copy = new Database(restored);
                    const result = copy.pragma("integrity_check", { simple: true });
                    if (result !== "ok") throw new Error(result);
                    // An empty file is also "ok".
                    if (copy.pragma("page_count", { simple: true }) === 0) throw new Error("the copy is empty");
                });' < "$backup/accounts.db" || fail "the accounts in the backup cannot be restored."
    else
        say "The backup has no accounts, because there were none yet. The current accounts are kept."
    fi
}

# The first step is one transaction, and the second ends with one rename. So at any moment, both databases are complete:
# each is the current or the restored one. Between the steps they do not match, and only running this again helps.
swap_databases() {
    sql 'DROP DATABASE IF EXISTS lang3s_replaced WITH (FORCE)' # From a run that was interrupted.
    sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'lang3s'" > /dev/null
    ignore_signals
    on_failure=check_swap
    sql 'ALTER DATABASE lang3s RENAME TO lang3s_replaced; ALTER DATABASE lang3s_restored RENAME TO lang3s'
    on_failure=explain_half_restored
    # Another journal mode moves everything from the -wal file into the database. With the wrong database, SQLite would
    # apply that file to it. A database that is too damaged for this is replaced too.
    [ ! -f "$backup/accounts.db" ] || accounts "$backup/compose.yaml" '
        try {
            const current = new Database(file);
            current.pragma("journal_mode = DELETE");
            current.close();
        } catch {}
        for (const end of ["-wal", "-shm", "-journal"]) fs.rmSync(file + end, { force: true });
        fs.renameSync(restored, file);'
}

restore_files() {
    # Postgres keeps the password it was created with. On another machine, that is not the one in the backup.
    password_kept=
    ! has_secret POSTGRES_PASSWORD || password_kept=yes
    for file in "$backup/secrets"/*; do
        name=${file##*/}
        case $name in
            POSTGRES_PASSWORD | DATABASE_URL) [ -z "$password_kept" ] || continue ;;
        esac
        replace_file "$file" "$secrets/$name"
        chmod 644 "$secrets/$name" # As in write_secret.
    done
    write_database_url
    replace_file "$backup/.env" "$folder/.env"
    replace_file "$backup/compose.yaml" "$folder/compose.yaml"
}

restore() {
    exists "$folder/compose.yaml" || fail "$folder has no Lang3s. Nothing was changed."
    read_installed_version
    find_backup
    check_secrets
    check_machine check_docker
    confirm
    enter_folder

    compose_with "$backup/compose.yaml" pull --policy missing ||
        fail "cannot download the images of version $backup_version. Nothing was changed."

    say "Stopping Lang3s $installed, and restoring the backup."
    was_running=$(docker compose ps --quiet)
    half_restored=unknown
    on_failure=undo_restore
    stop_services
    # From here to the swap, nothing uses the images of the current version, which may be what does not work. Also, the
    # extensions in the restored database have to be those of the version that will use it.
    compose_with "$backup/compose.yaml" up --detach --wait --wait-timeout "$start_timeout" database ||
        fail "the database of Lang3s $backup_version does not start."
    check_half_restored
    prepare_databases
    swap_databases
    restore_files
    on_failure=explain_restored_version
    catch_signals
    sql 'DROP DATABASE lang3s_replaced WITH (FORCE)' || say "The replaced database is deleted at the next restore."

    say "The backup is restored. Starting Lang3s $backup_version. This can take several minutes."
    start --remove-orphans
    on_failure=

    read_settings
    print_running "$backup_version"
}

# --- Main -------------------------------------------------------------------------------------------------------------

main() {
    case $repository in
        @*) fail "this is the source of the script. Use the install.sh of a release on GitHub." ;;
    esac
    # A variable that the user exported would pass a secret on to other programs. CDPATH changes what cd does.
    unset key value digits CDPATH
    forget_variables
    terminal='' temporary='' partial_backup='' on_failure=''
    trap clean_up EXIT
    catch_signals

    read_options "$@"
    if [ -n "$restore" ]; then
        restore
    elif exists "$folder/compose.yaml"; then
        upgrade
    else
        install
    fi
}

# The script itself may be on the standard input. No other program may read from it.
main "$@" < /dev/null
exit
}
