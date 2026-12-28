#!/bin/sh
# Adds the Lang3s settings to the postgres command, then runs the entrypoint of the official image.
set -e

# Options alone are for postgres, as in the official entrypoint.
case "$1" in
    -*) set -- postgres "$@" ;;
esac

if [ "$1" = postgres ]; then
    shift
    # sysv: parallel HNSW index builds otherwise need more than the 64 MB that Docker gives /dev/shm, and fail with
    # "No space left on device".
    # "$@" comes last, so that settings given on the command line win.
    set -- postgres \
        -c dynamic_shared_memory_type=sysv \
        -c "maintenance_work_mem=${MAINTENANCE_WORK_MEM:-256MB}" \
        -c "max_parallel_maintenance_workers=${MAX_PARALLEL_MAINTENANCE_WORKERS:-2}" \
        "$@"
fi

exec docker-entrypoint.sh "$@"
